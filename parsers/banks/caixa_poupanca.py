"""
parsers/banks/caixa_poupanca.py
Leitor do Extrato de Poupança da Caixa Econômica Federal (vai em Aplicação).
"""

import re
from decimal import Decimal

from core.account_key import normalize_account_keys
from core.models import RegistroBanco
from core.money import parse_brl_decimal
from parsers.banks.base import BaseBankParser, extract_money_tokens, normalize_pdf_text

_RE_SALDO_DIA = re.compile(r"\bSALDO\s+DIA\b", re.IGNORECASE)
_RE_REM_BASICA = re.compile(r"\bREM\s+BASICA\b", re.IGNORECASE)
_RE_CRED_JUROS = re.compile(r"\bCRED\s+JUROS\b", re.IGNORECASE)
# Captura valores com 2 ou 3 casas decimais (ex.: 6.952,450 | 26.754,390 | 17.523.227,77C)
_RE_VALOR_3DEC = re.compile(
    r"\b\d{1,3}(?:\.\d{3})*,\d{2,3}\s*[CD]?\b|\b\d+,\d{2,3}\s*[CD]?\b",
    re.IGNORECASE,
)


def _normalizar_3_decimais_para_brl(token: str) -> Decimal:
    """
    Converte tokens como '6.952,450' ou '26.754,390C' em Decimal com 2 casas (6952.45).
    """
    limpo = token.strip()
    # Se terminar com vírgula + 3 dígitos (ex: ,450), remove o zero extra à direita
    limpo = re.sub(r"(,\d{2})\d(\s*[CD]?)$", r"\1\2", limpo, flags=re.IGNORECASE)
    return abs(parse_brl_decimal(limpo))


def _extrair_agencia_conta_caixa_poupanca(text: str) -> tuple[str, str]:
    """Extrai Agência e Conta do cabeçalho da Poupança Caixa."""
    ag_match = re.search(r"\bAG\s*[:\-]?\s*(\d{3,5})\b", text, re.IGNORECASE)
    cc_match = re.search(
        r"\bCONTA\s*[:\-]?\s*(\d[\d\s\-]{4,18}\d)\b", text, re.IGNORECASE
    )

    agencia = ag_match.group(1).strip() if ag_match else ""
    conta_bruta = cc_match.group(1).strip() if cc_match else ""

    conta_orig = re.sub(r"\s+(\d)$", r"-\1", re.sub(r"\s+", " ", conta_bruta))
    return agencia, conta_orig


def _extrair_saldo_dia_final(lines: list[str], filename: str) -> Decimal:
    """Retorna o valor da coluna SALDO na última linha contendo 'SALDO DIA'."""
    linhas_saldo_dia = [line for line in lines if _RE_SALDO_DIA.search(line)]
    if not linhas_saldo_dia:
        raise ValueError(
            f"Nenhuma linha 'SALDO DIA' encontrada na poupança da Caixa em '{filename}'."
        )

    ultima_linha = linhas_saldo_dia[-1]
    tokens_3dec = _RE_VALOR_3DEC.findall(ultima_linha)
    if tokens_3dec:
        return _normalizar_3_decimais_para_brl(tokens_3dec[-1])

    valores = extract_money_tokens(ultima_linha)
    if not valores:
        raise ValueError(
            f"Valor de saldo não encontrado na última linha 'SALDO DIA' em '{filename}'."
        )

    return valores[-1]


def _somar_rendimentos_poupanca_caixa(lines: list[str]) -> tuple[Decimal, int]:
    """
    Soma linha a linha os créditos de 'REM BASICA' e 'CRED JUROS'.
    Na linha de lançamento, após a taxa (5 casas decimais), o primeiro valor
    com 2/3 casas decimais é o VALOR do rendimento e o seguinte é o SALDO.
    """
    total_rendimento = Decimal("0.00")
    qtd_linhas = 0

    for idx, line in enumerate(lines):
        if _RE_REM_BASICA.search(line) or _RE_CRED_JUROS.search(line):
            # Junta com a próxima linha caso o valor tenha ficado quebrado na linha de baixo
            bloco = line
            if not _RE_VALOR_3DEC.search(line) and idx + 1 < len(lines):
                bloco = f"{line} {lines[idx + 1]}"

            tokens_3dec = _RE_VALOR_3DEC.findall(bloco)
            if tokens_3dec:
                total_rendimento += _normalizar_3_decimais_para_brl(tokens_3dec[0])
                qtd_linhas += 1
            else:
                valores = extract_money_tokens(bloco)
                if valores:
                    total_rendimento += abs(valores[0])
                    qtd_linhas += 1

    return total_rendimento, qtd_linhas


class CaixaPoupancaParser(BaseBankParser):
    def can_parse(self, text: str) -> bool:
        norm = normalize_pdf_text(text)
        eh_caixa = "CAIXA" in norm or "PRODUTO: 0145" in norm or "PRODUTO 0145" in norm
        eh_poupanca_caixa = (
            "SALDO DIA" in norm
            or "REM BASICA" in norm
            or "CRED JUROS" in norm
        )
        return eh_caixa and eh_poupanca_caixa

    def parse(self, text: str, filename: str) -> list[RegistroBanco]:
        agencia, conta_orig = _extrair_agencia_conta_caixa_poupanca(text)
        chave_7d, chave_7d_sem_dv = normalize_account_keys(conta_orig)

        lines = text.splitlines()
        saldo_aplic = _extrair_saldo_dia_final(lines, filename)
        rendimento_total, qtd_linhas_rend = _somar_rendimentos_poupanca_caixa(lines)

        observacoes = [
            f"Poupança Caixa classificada em Aplicação; {qtd_linhas_rend} linha(s) de rendimento (créditos) somadas."
        ]

        return [
            RegistroBanco(
                fonte_arquivo=filename,
                banco="CAIXA",
                tipo_conta="APLICACAO",
                agencia=agencia,
                conta_original=conta_orig,
                chave_7d=chave_7d,
                chave_7d_sem_dv=chave_7d_sem_dv,
                saldo_aplic=saldo_aplic,
                rendimento=rendimento_total,
                observacoes_auditoria=observacoes,
            )
        ]
