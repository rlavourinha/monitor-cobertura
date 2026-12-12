"""Recompra das empresas da cobertura (aba "Recompra" do celular, pedido de 30/11/2026). Dado público da CVM: fica aberto.

Duas fontes públicas da CVM:
  PROGRAMA    índice IPE do dados abertos -> PDF (fato relevante/comunicado/ata/Anexo G) -> lista de documentos aqui; o
              programa vigente é lido pelo Opus em recompra_programas.py (regex do cvm-insider-monitor erra demais)
  TESOURARIA  composição do capital do ITR/DFP: ações em tesouraria por trimestre (sobe com recompra; cai com cancelamento
              e entrega a planos de remuneração — é posição, não execução bruta). O VLMO estruturado NÃO traz a tesouraria
              (só controlador, diretoria e conselhos; a da companhia fica no PDF).

Saída: data/recompra_cobertura.json (versionado; o site lê). Roda 1x/dia junto da rodada completa de documentos (07:05).
    python recompra_cobertura.py            # atualiza
"""
from __future__ import annotations

import json
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import config

CIM = config.RAIZ.parent / "cvm-insider-monitor"
SAIDA = config.DATA / "recompra_cobertura.json"
ANOS = [date.today().year - 2, date.today().year - 1, date.today().year]


_CIM_MODS: tuple | None = None


def _cim():
    """Importa os módulos do cvm-insider-monitor (config dele tem os caminhos de data/)."""
    # 07/12/2026: dentro do documentos_alerta (rodada das 07:05) o `import config` achava o config DESTE projeto, porque
    # fontes/*.py põem a raiz do monitor na frente do sys.path; a segunda chamada (recompra_diaria) quebrava com "config has
    # no attribute DATA_DIR" e a recompra diária ficou parada de 30/11 a 07/12. Agora o config do cvm-insider-monitor é
    # carregado pelo caminho do arquivo e o CIM vai para a frente do sys.path enquanto os módulos dele são importados.
    global _CIM_MODS
    if _CIM_MODS:
        return _CIM_MODS
    import importlib, importlib.util
    if str(CIM) in sys.path:
        sys.path.remove(str(CIM))
    sys.path.insert(0, str(CIM))
    cfg_local = sys.modules.pop("config", None)                 # o config deste projeto tem o mesmo nome
    try:
        spec = importlib.util.spec_from_file_location("config", CIM / "config.py")
        cim_config = importlib.util.module_from_spec(spec)
        sys.modules["config"] = cim_config
        spec.loader.exec_module(cim_config)
        mods = [importlib.import_module(m) for m in ("fetch", "parse_ipe", "parse_vlmo", "recompra")]
        _CIM_MODS = (cim_config, *mods)
        return _CIM_MODS
    finally:
        sys.modules["config_cim"] = sys.modules.get("config")
        if cfg_local is not None:
            sys.modules["config"] = cfg_local                   # CIM fica no sys.path: extract_tesouraria vem de lá


def _empresas() -> dict:
    ids = json.loads((config.RAIZ / "cobertura_ids.json").read_text(encoding="utf-8"))["ids"]
    # 12/12/2026: a Inter & Co passou a ter cod_cvm (documentos); a recompra dela segue pela SEC (recompra_globais)
    return {tk: r for tk, r in ids.items() if "CVM" in r.get("ambiente", []) and r.get("cod_cvm") and not r.get("cik")}


def _cnpj_to_cd(cim_config, cods: set[int]) -> dict[str, int]:
    import csv, io
    p = cim_config.DATA_DIR / "cad_cia_aberta.csv"
    out = {}
    with open(p, encoding="latin-1") as fh:
        for r in csv.DictReader(fh, delimiter=";"):
            try:
                cd = int(r.get("CD_CVM") or 0)
            except ValueError:
                continue
            if cd in cods:
                out[re.sub(r"\D", "", r.get("CNPJ_CIA") or "")] = cd
    return out


def atualiza() -> str:
    cim_config, fetch, parse_ipe, parse_vlmo, recompra = _cim()
    emp = _empresas()
    cd2tk = {int(r["cod_cvm"]): tk for tk, r in emp.items()}
    cods = set(cd2tk)
    # baixa o ano corrente de novo (o histórico fica em cache) — download condicional
    for nome, url in (("ipe", cim_config.IPE_URL),):
        for ano in ANOS:
            z = cim_config.DATA_DIR / f"{nome}_{ano}.zip"
            if ano == date.today().year or not z.exists():
                try:
                    fetch.download(url.format(ano=ano), z, timeout=120, retries=3)
                except Exception as e:
                    print(f"  {nome} {ano}: {type(e).__name__} {str(e)[:80]}", file=sys.stderr)
    # ---- programas (IPE -> PDF)
    progs = []
    for ano in ANOS:
        z = cim_config.DATA_DIR / f"ipe_{ano}.zip"
        if not z.exists():
            continue
        df = parse_ipe.parse(z, cods)
        for _, r in df.iterrows():
            link = r.get("link") or ""
            txt = recompra._text_of(link) if link else ""
            tipo = recompra._classify(r.get("assunto", ""), txt)
            if tipo in ("debenture", "opa"):
                continue
            f = recompra._extract_fields(txt) if txt else {}
            ex = recompra._extract_executed(txt) if txt else {}
            def num(x):
                try:
                    return None if x is None or (isinstance(x, float) and x != x) else float(x)
                except (TypeError, ValueError):
                    return None
            progs.append({"tk": cd2tk.get(int(r["cd_cvm"])), "data": str(r.get("data_entrega"))[:10], "tipo": tipo,
                          "assunto": str(r.get("assunto") or "")[:160], "categoria": str(r.get("categoria") or ""), "link": link,
                          "qtd_autorizada": num(f.get("qtd_autorizada")), "pct_float": num(f.get("pct_float")),
                          "prazo_meses": num(f.get("prazo_meses")), "data_aprovacao": f.get("data_aprovacao"),
                          "acoes_circulacao": num(f.get("acoes_circulacao")), "acoes_tesouraria": num(f.get("acoes_tesouraria")),
                          "valor_autorizado": num(f.get("valor_autorizado")), "qtd_executada": num(ex.get("qtd_executada")),
                          "valor_executado": num(ex.get("valor_executado")), "texto_ok": bool(txt)})
    progs.sort(key=lambda x: (x["tk"] or "", x["data"]))
    c2cd = _cnpj_to_cd(cim_config, cods)
    # O VLMO dos dados abertos só traz os grupos de insiders (controlador, diretoria, conselhos): a tesouraria da própria
    # companhia fica só no PDF. A execução sai da COMPOSIÇÃO DO CAPITAL do ITR/DFP: ações em tesouraria por trimestre.
    tes = _tesouraria(cim_config, c2cd, cd2tk)
    doc = {"_doc": "Recompra da cobertura: documentos de programa (IPE/PDF) e ações em tesouraria por trimestre (ITR/DFP, "
                   "composição do capital). recompra_cobertura.py; programa vigente lido pelo Opus em recompra_programas.py.",
           "atualizado": datetime.now().isoformat(timespec="minutes"), "anos": ANOS,
           "empresas": {tk: r.get("nome") for tk, r in emp.items()}, "programas": progs, "tesouraria": tes}
    novo = json.dumps(doc, ensure_ascii=False, indent=0)
    ant = json.loads(SAIDA.read_text(encoding="utf-8")) if SAIDA.exists() else {}
    if ant.get("programas") == progs and ant.get("tesouraria") == tes:
        return f"sem mudança ({len(progs)} documentos)"
    SAIDA.write_text(novo, encoding="utf-8")
    return f"{len(progs)} documentos de programa ({sum(1 for p in progs if p['texto_ok'])} PDFs lidos), tesouraria de {len(tes)} empresas"


def _tesouraria(cim_config, c2cd: dict, cd2tk: dict) -> dict:
    """{ticker: [[data_ref, total_tesouraria, on, pn, capital_total, doc], ...]} do ITR e da DFP, versão mais recente."""
    import io, zipfile
    import pandas as pd
    linhas = []
    for doc in ("ITR", "DFP"):
        for ano in ANOS:
            z = cim_config.DATA_DIR / f"{doc.lower()}_{ano}.zip"
            url = f"https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/{doc}/DADOS/{doc.lower()}_cia_aberta_{ano}.zip"
            if ano == date.today().year or not z.exists():
                try:
                    import fetch
                    fetch.download(url, z, timeout=180, retries=3)
                except Exception as e:
                    print(f"  {doc} {ano}: {type(e).__name__}", file=sys.stderr)
            if not z.exists():
                continue
            try:
                zf = zipfile.ZipFile(z)
                nome = next(n for n in zf.namelist() if "composicao_capital" in n)
                df = pd.read_csv(zf.open(nome), sep=";", encoding="latin-1", dtype=str)
            except Exception:
                continue
            df["cd"] = df["CNPJ_CIA"].map(lambda x: c2cd.get(re.sub(r"\D", "", str(x))))
            df = df[df["cd"].notna()]
            for _, r in df.iterrows():
                n = lambda c: float(r[c]) if r.get(c) not in (None, "") and r.get(c) == r.get(c) else 0.0
                linhas.append((cd2tk[int(r["cd"])], r["DT_REFER"], int(r["VERSAO"]), n("QT_ACAO_TOTAL_TESOURO"),
                               n("QT_ACAO_ORDIN_TESOURO"), n("QT_ACAO_PREF_TESOURO"), n("QT_ACAO_TOTAL_CAP_INTEGR"), doc))
    ult: dict = {}
    for tk, dt, v, tot, on, pn, cap, doc in sorted(linhas, key=lambda x: x[2]):
        ult[(tk, dt)] = [dt, tot, on, pn, cap, doc]                # fica a versão mais alta
    out: dict = {}
    for (tk, dt), lin in sorted(ult.items()):
        out.setdefault(tk, []).append(lin)
    return out


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(atualiza())
