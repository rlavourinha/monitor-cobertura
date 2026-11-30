"""Programa de recompra VIGENTE de cada empresa da cobertura, lido pelo Opus nos documentos da CVM (30/11/2026).

A extração por regex do cvm-insider-monitor erra demais nesta finalidade (classificou financiamento e aprovação de DFs como
"aprovação de recompra"; pegou o ano como quantidade). Aqui: para cada empresa, os documentos de recompra dos últimos 30
meses (data/recompra_cobertura.json), o trecho do PDF em volta de "recompra/aquisição de ações" -> material -> Opus escreve
data/recompra_programas.json com os campos e o link do documento de origem. Só roda de novo quando aparece documento novo.

    python recompra_programas.py            # (re)extrai se houver documento novo
    python recompra_programas.py --forcar
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import date, timedelta

import config

ENTRADA = config.DATA / "recompra_cobertura.json"
SAIDA = config.DATA / "recompra_programas.json"
MATERIAL = config.OUTPUT / "recompra_material.md"
RX = re.compile(r"(?i)recompra|aquisi[çc][ãa]o de a[çc][õo]es de (?:sua )?(?:pr[óo]pria )?emiss|a[çc][õo]es em tesouraria|programa de aquisi")

PROMPT = """Você extrai o PROGRAMA DE RECOMPRA de ações de cada empresa a partir de documentos da CVM (fatos relevantes,
comunicados, atas de conselho, Anexo G da Res. CVM 80). Leia o material em {MATERIAL} (Read) e escreva {SAIDA} (Write) com
este JSON exato, uma entrada por ticker que aparece no material:

{{"gerado": "AAAA-MM-DD", "empresas": {{"TICKER": {{
  "vigente": true/false,              // há programa aprovado e ainda no prazo hoje ({HOJE})?
  "data_aprovacao": "AAAA-MM-DD"|null, "orgao": "Conselho de Administração"|...|null,
  "inicio": "AAAA-MM-DD"|null, "fim": "AAAA-MM-DD"|null,   // prazo do programa (calcule pelo prazo em meses se preciso)
  "qtd_max": número|null, "especie": "ON"|"PN"|"units"|"ON e PN"|null,
  "pct_free_float": número|null,       // % das ações em circulação que a quantidade máxima representa, se o documento disser
  "acoes_circulacao": número|null, "acoes_tesouraria_na_aprovacao": número|null,
  "objetivo": "texto curto"|null,      // ex.: manter em tesouraria, cancelar, plano de remuneração
  "executado": número|null, "executado_ate": "AAAA-MM-DD"|null,   // só se algum documento informar o executado deste programa
  "anterior": "1 linha sobre o programa anterior (aprovação, quantidade, quanto foi executado, encerramento)"|null,
  "fonte": "link do documento que embasa o programa vigente", "nota": "dúvida/ambiguidade, se houver"|null }}}}}}

Regras: números SEM separador de milhar (ponto decimal). Não invente: campo que o documento não traz fica null. Documento de
aprovação de demonstrações, financiamento, JCP etc. que não trate de recompra: ignore. Se houver aditamento/renovação, o
vigente é o resultado final. Bancos podem ter programa aprovado em reunião do conselho que também trata de outros temas:
leia o trecho. Responda só "ok" ao terminar."""


def _trecho(txt: str, n: int = 6000) -> str:
    m = RX.search(txt or "")
    if not m:
        return (txt or "")[:1500]
    ini = max(0, m.start() - 1500)
    return txt[ini: ini + n]


def material() -> tuple[str, str]:
    D = json.loads(ENTRADA.read_text(encoding="utf-8"))
    sys.path.insert(0, str(config.RAIZ.parent / "cvm-insider-monitor"))
    import recompra_cobertura as RC
    _, _, _, _, recompra = RC._cim()
    corte = (date.today() - timedelta(days=30 * 30)).isoformat()
    por: dict[str, list] = {}
    for p in D["programas"]:
        if p["data"] < corte or not p.get("link"):
            continue
        txt = recompra._text_of(p["link"])
        if not RX.search((p.get("assunto") or "") + " " + (txt or "")[:20000]):
            continue
        por.setdefault(p["tk"], []).append((p, txt))
    partes = [f"# Documentos de recompra da cobertura (CVM), até {date.today():%d/%m/%Y}", ""]
    for tk in sorted(por):
        partes += [f"## {tk} — {D['empresas'].get(tk) or ''}", ""]
        for p, txt in sorted(por[tk], key=lambda x: x[0]["data"], reverse=True)[:6]:
            partes += [f"### {p['data']} · {p['categoria']} · {p['assunto'][:120]}", f"link: {p['link']}", "", _trecho(txt), ""]
    for tk in D["empresas"]:
        if tk not in por:
            partes += [f"## {tk} — {D['empresas'][tk]}", "", "(nenhum documento de recompra nos últimos 30 meses)", ""]
    md = "\n".join(partes)
    return md, hashlib.sha256(md.encode("utf-8")).hexdigest()


def atualiza(forcar: bool = False) -> str:
    md, h = material()
    ant = json.loads(SAIDA.read_text(encoding="utf-8")) if SAIDA.exists() else {}
    if not forcar and ant.get("_hash") == h:
        return "sem documento novo"
    config.OUTPUT.mkdir(parents=True, exist_ok=True)
    MATERIAL.write_text(md, encoding="utf-8")
    import leitura_headless as H
    import time
    t0 = time.time()
    if H._chama_claude(PROMPT.format(MATERIAL=MATERIAL, SAIDA=SAIDA, HOJE=date.today().isoformat()), "recompra/programas") is None:
        return "modelo falhou"
    if not SAIDA.exists() or SAIDA.stat().st_mtime < t0:
        return "modelo não escreveu o JSON"
    d = json.loads(SAIDA.read_text(encoding="utf-8"))
    d["_hash"] = h
    SAIDA.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    return f"{len(d.get('empresas', {}))} empresas, {sum(1 for e in d['empresas'].values() if e.get('vigente'))} com programa vigente"


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(atualiza("--forcar" in sys.argv))
