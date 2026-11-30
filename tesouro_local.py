"""NTN-B do Tesouro Direto calculada NO LAPTOP (30/11/2026).

O Tesouro Transparente derruba a conexão vinda do runner do GitHub ("connection reset by peer"), então a janela diária do
runner não consegue baixar o PrecoTaxaTesouroDireto.csv (15 MB). Antes, o CSV ia no git para contornar isso, e o checkout
o carimbava como "de hoje": a NTN-B ficou parada em 30/10 sem ninguém ver. Agora o laptop baixa, calcula as três séries que
o painel usa e publica um JSON pequeno (data/tesouro_ntnb.json); build._ntnb_laptop prefere a versão com o pregão mais
recente. Também regrava data/curva_tesouro.json (curva pré/real de vencimento constante), que depende do mesmo CSV.

Roda na rodada completa de documentos (07:05, documentos_alerta --ipe) e na noite (vigia/documentos 10 em 10 min não).
    python tesouro_local.py
"""
from __future__ import annotations

import json
import sys
from datetime import datetime

import config
from fontes import curva, tesouro

SAIDA = config.DATA / "tesouro_ntnb.json"


def atualiza() -> str:
    if not tesouro._baixa():
        return "Tesouro: download falhou (mantém o anterior)"
    c = tesouro.ntnb()
    d10 = tesouro.ntnb_duration(10)
    n35 = tesouro.ntnb_historico("2035")
    if not c.get("curva") or not d10:
        return "Tesouro: CSV sem NTN-B (mantém o anterior)"
    doc = {"_doc": "NTN-B do Tesouro Direto calculada no laptop (tesouro_local.py); o runner do GitHub não consegue baixar o CSV.",
           "gerado": datetime.now().isoformat(timespec="minutes"), "ntnb": c, "ntnb_2035": n35, "ntnb_d10": d10}
    ant = json.loads(SAIDA.read_text(encoding="utf-8")) if SAIDA.exists() else {}
    msg_curva = ""
    try:
        cv = curva.constroi()
        msg_curva = f"; curva {len(cv.get('pre', []))} dias"
    except Exception as e:
        msg_curva = f"; curva falhou: {type(e).__name__}"
    if ant.get("ntnb_d10") == d10 and ant.get("ntnb") == c:
        return f"Tesouro sem mudança (último {d10[-1][0]}){msg_curva}"
    SAIDA.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return f"Tesouro: NTN-B até {d10[-1][0]} (duration 10a {d10[-1][1]}%, 2035 {n35[-1][1] if n35 else '—'}%){msg_curva}"


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(atualiza())
