"""
parsers/banks/bb_fundo.py
Leitor do Extrato Mensal de Fundos de Investimento do Banco do Brasil.
"""

import re
from decimal import Decimal

from core.account_key import normalize_account_keys
from core.models import RegistroBanco
from parsers.banks.base import BaseBankParser, extract_money_tokens, normalize_pdf_text


def _extrair_cabecalho_bb_fundo(text: str) -> tuple[str, str]:
    """Extrai Agência e Conta do cabeçalho do extrato de fundos do BB."""
    ag_match = re.search(r"Ag[êe]ncia\s*[:\|\s]*([\d\-]+)", text, re.IGNORECASE)
    cc_match = re.search(r"Conta\s*[:\|\s]*([\d\.\-X]+)", text, re.IGNORECASE)

    agencia = ag_match.group(1).strip() if ag_match else ""
    conta_orig = cc_match.group(1).strip() if cc_match else ""
    return agencia, conta_orig


def _extrair_valores_bloco_resumo(bloco: str) -> tuple[Decimal, Decimal]:
    """Extrai o Saldo Atual e o Rendimento de um único bloco 'Resumo do mês'."""
    saldo_match = re.search(r"Saldo\s+Atual\s*=.*", bloco, re.IGNORECASE)
    if not saldo_match:
        saldo_match = re.search(r"Saldo\s+Atual.*", bloco, re.IGNORECASE)

    rend_match = re.search(r"Rendimento\s+L[íi]quido.*", bloco, re.IGNORECASE)
    if not rend_match:
        rend_match = re.search(r"Rendimento\s+Bruto.*", bloco, re.IGNORECASE)

    tokens_saldo = extract_money_tokens(saldo_match.group(0)) if saldo_match else []
    tokens_rend = extract_money_tokens(rend_match.group(0)) if rend_match else []

    saldo_fundo = tokens_saldo[-1] if tokens_saldo else Decimal("0.00")
    rend_fundo = tokens_rend[-1] if tokens_rend else Decimal("0.00")
    return saldo_fundo, rend_fundo


class BBFundoParser(BaseBankParser):
    def can_parse(self, text: str) -> bool:
        norm = normalize_pdf_text(text)
        eh_bb = (
            "BANCO DO BRASIL" in norm
            or "AUTOATENDIMENTO.BB.COM.BR" in norm
            or "BB MILENIO" in norm
            or "BB RF" in norm
        )
        eh_fundo = (
            "INVESTIMENTOS FUNDOS" in norm
            or "FUNDOS - MENSAL" in norm
            or "RESUMO DO MES" in norm
            or "SALDO ATUAL =" in norm
        )
        return eh_bb and eh_fundo

    def parse(self, text: str, filename: str) -> list[RegistroBanco]:
        agencia, conta_orig = _extrair_cabecalho_bb_fundo(text)
        chave_7d, chave_7d_sem_dv = normalize_account_keys(conta_orig)

        # Divide o PDF pelos blocos 'Resumo do mês' (cada fundo costuma ter o seu)
        partes = re.split(r"(Resumo\s+do\s+m[êe]s)", text, flags=re.IGNORECASE)
        blocos_resumo: list[str] = []

        for i in range(1, len(partes), 2):
            trecho = partes[i] + (partes[i + 1] if i + 1 < len(partes) else "")
            blocos_resumo.append(trecho)

        if not blocos_resumo:
            blocos_resumo = [text]

        saldo_aplic_total = Decimal("0.00")
        rendimento_total = Decimal("0.00")

        for bloco in blocos_resumo:
            saldo_fundo, rend_fundo = _extrair_valores_bloco_resumo(bloco)
            saldo_aplic_total += saldo_fundo
            rendimento_total += rend_fundo

        observacoes: list[str] = []
        if len(blocos_resumo) > 1:
            observacoes.append(
                f"Somados {len(blocos_resumo)} fundos ('Resumo do mês') encontrados no extrato."
            )

        return [
            RegistroBanco(
                fonte_arquivo=filename,
                banco="BB",
                tipo_conta="APLICACAO",
                agencia=agencia,
                conta_original=conta_orig,
                chave_7d=chave_7d,
                chave_7d_sem_dv=chave_7d_sem_dv,
                saldo_aplic=saldo_aplic_total,
                rendimento=rendimento_total,
                observacoes_auditoria=observacoes,
            )
        ]
