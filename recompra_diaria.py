"""Execução DIÁRIA da recompra das empresas da cobertura (pedido de 30/11/2026: trazer ao celular o gráfico de atividade de
recompra do dossiê CVM, rlavourinha.github.io/dossie-cvm).

Fonte: formulário mensal "Posição Individual - Cia, Controladas e Coligadas" (VLMO, art. 11 da Res. CVM 44), indexado no IPE
do dados abertos e entregue até o dia 10 do mês seguinte. O PDF traz a "Negociação pela própria companhia" dia a dia; a
extração é a mesma do dossiê (`cvm-insider-monitor/extract_tesouraria.buybacks_from_text`): só "Compra à vista" a preço
de mercado, sem exercício de opção, com dedup por (mês, dia, qtd, preço) e só a versão mais recente de cada mês (as
reapresentações contavam em dobro na Vale).

Saída: data/recompra_diaria.json (versionado; o site lê) = {ticker: [[data, qtd, preço], ...]}. Cache por documento em
data/recompra_diaria_cache.json (não versionado): só PDF novo é lido. Roda 1x/dia com a rodada completa de documentos (07:05).
    python recompra_diaria.py
"""
from __future__ import annotations

import io
import json
import re
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime

import config
import recompra_cobertura as RC

SAIDA = config.DATA / "recompra_diaria.json"
CACHE = config.DATA / "recompra_diaria_cache.json"
ANOS = RC.ANOS                                   # 3 anos: cobre o programa vigente e o anterior
RAD_DIAS = 45                                    # janela no RAD: o mês de referência mais recente e reapresentações


def _modulos():
    cim_config, fetch, parse_ipe, parse_vlmo, recompra = RC._cim()
    local = sys.modules.get("config")
    sys.modules["config"] = cim_config           # extract_tesouraria/resolver fazem `import config` (o do cvm-insider-monitor)
    try:
        import extract_tesouraria as ET
    finally:
        sys.modules["config"] = local
    return cim_config, recompra, ET


def _docs_rad(cd2tk: dict, tks: set | None, dias: int = RAD_DIAS) -> list[dict]:
    """09/12/2026: o ZIP do IPE no dados abertos fica dias sem ser regenerado (em 09/12 ainda era o de 06/12) e o formulário do
    Itaú saiu no RAD às 08:39 sem chegar aqui. Consulta o RAD por empresa (cvm-insider-monitor/rad.py, link de download
    direto do PDF) nos últimos `dias`; tks=None = todas as da cobertura."""
    import importlib.util
    from datetime import timedelta
    spec = importlib.util.spec_from_file_location("cim_rad", RC.CIM / "rad.py")
    rad = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rad)
    hoje = date.today()
    de, ate = (hoje - timedelta(days=dias)).strftime("%d/%m/%Y"), hoje.strftime("%d/%m/%Y")
    out = []
    for cd, tk in cd2tk.items():
        if tks is not None and tk not in tks:
            continue
        try:
            df = rad.vlmo(cd, de, ate)
        except Exception as e:
            print(f"  RAD {tk}: {type(e).__name__} {str(e)[:80]}", file=sys.stderr)
            continue
        if df.empty:
            continue
        df = df[df["tipo"].str.contains("Individual", na=False) & (df["link"] != "") & (df["data_ref"] != "")]
        for _, r in df.iterrows():
            out.append({"tk": tk, "ym": r["data_ref"][:7], "v": int(re.sub(r"\D", "", str(r["versao"])) or 0),
                        "link": r["link"]})
    return out


def _docs(cim_config, cd2tk: dict, rad_tks: set | None = None, cache: dict | None = None) -> list[dict]:
    import pandas as pd
    linhas = []
    for ano in ANOS:
        z = cim_config.DATA_DIR / f"ipe_{ano}.zip"
        if not z.exists():
            continue
        with zipfile.ZipFile(z) as zf:
            df = pd.read_csv(io.BytesIO(zf.read(f"ipe_cia_aberta_{ano}.csv")), sep=";", encoding=cim_config.ENCODING, dtype=str)
        cd = pd.to_numeric(df["Codigo_CVM"], errors="coerce")
        df = df[cd.isin(list(cd2tk)) & df["Categoria"].str.contains("art. 11|negociados e detidos", case=False, na=False)
                & df["Tipo"].str.contains("Individual", na=False)]
        for _, r in df.iterrows():
            linhas.append({"tk": cd2tk[int(r["Codigo_CVM"])], "ym": str(r["Data_Referencia"])[:7],
                           "v": int(pd.to_numeric(r.get("Versao"), errors="coerce") or 0), "link": r.get("Link_Download") or ""})
    linhas += _docs_rad(cd2tk, rad_tks)
    # 09/12/2026: formulário que só existe no RAD (o ZIP do IPE ainda não o tem) fica no cache com "rad": a rodada de 10 min
    # consulta o RAD só da empresa nova e, sem isto, apagava o nov/26 da Localiza e do Itaú ao recalcular por causa do Bradesco.
    vistos = {d["link"] for d in linhas}
    for link, c in (cache or {}).items():
        if c.get("rad") and link not in vistos and c.get("tk") in cd2tk.values():
            linhas.append({"tk": c["tk"], "ym": c["ym"], "v": c.get("v", 0), "link": link})
    ult = {}
    for d in sorted(linhas, key=lambda x: x["v"]):      # reapresentação: fica só a maior versão do mês
        ult[(d["tk"], d["ym"])] = d
    return sorted(ult.values(), key=lambda x: (x["tk"], x["ym"]))


def atualiza(rad_tks: set | None = None) -> str:
    """rad_tks: só estas empresas no RAD (rodada de 10 min, quando entra formulário novo); None = todas (rodada das 07:05)."""
    cim_config, recompra, ET = _modulos()
    import pdfplumber
    emp = RC._empresas()
    cd2tk = {int(r["cod_cvm"]): tk for tk, r in emp.items()}
    cache = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}
    docs = _docs(cim_config, cd2tk, rad_tks, cache)
    novos = [d for d in docs if d["link"] and d["link"] not in cache]

    def le(d):
        pdf = recompra._fetch_pdf(d["link"])
        if pdf is None:
            return d, None
        try:
            with pdfplumber.open(str(pdf)) as doc:
                return d, "\n".join((p.extract_text() or "") for p in doc.pages)
        except Exception:
            return d, None

    falhas = 0
    with ThreadPoolExecutor(max_workers=6) as ex:
        for d, txt in ex.map(le, novos):
            if txt is None:
                falhas += 1                      # não grava no cache: tenta de novo na próxima rodada
                continue
            rows = ET.buybacks_from_text(txt, d["ym"], d["tk"], set())
            cache[d["link"]] = {"tk": d["tk"], "ym": d["ym"], "v": d["v"], "rad": "/ENET/frmDownloadDocumento" in d["link"] and "descTipo=IPE&CodigoInstituicao" in d["link"], "c": [[r["data"], r["quantidade"], r["preco"]] for r in rows]}
    CACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")

    out: dict = {}
    meses: dict = {}
    for d in docs:
        c = cache.get(d["link"])
        if not c:
            continue
        meses[d["tk"]] = max(meses.get(d["tk"], ""), d["ym"])
        seen = out.setdefault(d["tk"], {})
        for dt, q, p in c["c"]:
            seen[(dt, q, round(p, 4))] = [dt, q, p]       # dedup também entre documentos
    compras = {tk: sorted(v.values()) for tk, v in out.items()}
    doc = {"_doc": "Recompra diária (compra à vista da própria companhia) dos formulários VLMO individuais da CVM. "
                   "recompra_diaria.py, extração do cvm-insider-monitor/extract_tesouraria.",
           "atualizado": datetime.now().isoformat(timespec="minutes"), "anos": ANOS,
           "ultimo_mes": meses, "compras": compras}
    ant = json.loads(SAIDA.read_text(encoding="utf-8")) if SAIDA.exists() else {}
    if ant.get("compras") == compras and ant.get("ultimo_mes") == meses:
        return f"sem mudança ({len(novos)} formulários novos lidos, {falhas} falhas)"
    SAIDA.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    n = sum(len(v) for v in compras.values())
    return f"{len(docs)} formulários ({len(novos) - falhas} lidos agora, {falhas} falhas); {n} pregões de compra em {len(compras)} empresas"


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(atualiza())
