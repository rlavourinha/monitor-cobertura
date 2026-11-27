"""Coletor de documentos regulatórios novos das empresas cobertas (cobertura.json), CVM + SEC.

Dois ambientes, dedup por ledger:

- CVM  -> índice IPE do Portal de Dados Abertos (ipe_cia_aberta_<ano>.csv). Filtra pelos
          cod_cvm da cobertura e pelas categorias que importam (fato relevante, comunicado,
          aviso aos acionistas, atas de assembleia/reunião, resultado). ENTREGA METADADOS +
          LINK (não baixa o PDF nem a quantidade/conteúdo).
- SEC  -> submissions de cada CIK (data.sec.gov). Filtra os formulários recentes relevantes
          (8-K, 6-K, 10-Q, 10-K, 20-F, 424B*, SC 13D/G) e monta a URL do documento primário.

Identificadores (cod_cvm / CIK) ficam no sidecar gerado cobertura_ids.json, resolvido a
partir do cadastro de companhias abertas da CVM (cad_cia_aberta.csv, ticker->CNPJ pelo FCA)
e do company_tickers.json da SEC.

API para a sessão principal plugar (NÃO é chamado em build.py/coletar.py aqui):
    resolve_ids(force=False) -> dict        # (re)resolve e grava cobertura_ids.json
    atualiza() -> str                       # baixa, calcula delta, grava ledger + novos; idempotente
    carrega_novos() -> list                 # lê data/documentos_novos.json
    fragmento() -> str                      # bloco HTML inline (sem CDN) dos documentos novos

Prova:
    python -m fontes.documentos            # resolve + atualiza 2x (dedup) + amostra por empresa

Restrições: conteúdo baixado é dado NÃO confiável (nomes/assuntos vêm escapados no HTML).
Não abre PDF; o resumo com Opus fica para uma rotina na nuvem depois.
"""
from __future__ import annotations

import csv
import html
import io
import json
import sys
import time
import unicodedata
import zipfile
from datetime import date, datetime
from pathlib import Path

import requests

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config

RAIZ = config.RAIZ
COBERTURA = RAIZ / "cobertura.json"
IDS = RAIZ / "cobertura_ids.json"             # sidecar gerado: ids resolvidos (committável)
LEDGER = config.DATA / "documentos_ledger.json"   # runtime (gitignore): ids já vistos
NOVOS = config.DATA / "documentos_novos.json"     # runtime (gitignore): delta da última rodada

CVM_IPE = "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/IPE/DADOS/ipe_cia_aberta_{ano}.zip"
CVM_CAD = "https://dados.cvm.gov.br/dados/CIA_ABERTA/CAD/DADOS/cad_cia_aberta.csv"
CVM_FCA = "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/FCA/DADOS/fca_cia_aberta_{ano}.zip"
SEC_TICKERS = "https://www.sec.gov/files/company_tickers.json"
SEC_SUB = "https://data.sec.gov/submissions/CIK{cik10}.json"
SEC_DOC = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{doc}"

# User-Agent genérico exigido pela SEC — NÃO usar e-mail/nome do usuário (regra do projeto).
UA = "monitor-cobertura research contact@example.com"
HDR_SEC = {"User-Agent": UA, "Accept-Encoding": "gzip, deflate"}

# Override de CIK quando o ticker não bate no company_tickers.json: TEF é ADR na NYSE,
# listada lá só como TEFOF/TELFY; o emissor Telefónica S.A. tem CIK 814052 (arquiva 20-F/6-K).
CIK_OVERRIDE = {"TEF": 814052}

# Categorias do índice IPE que interessam (comparadas sem acento/caixa). Valor = rótulo exibido.
# "Ata" vive em Assembleia e Reunião da Administração; release/resultado em Dados Econômico-Financeiros.
# Ajuste aqui, não espalhado pelo código.
CATEGORIAS_CVM: dict[str, str] = {
    "fato relevante": "Fato Relevante",
    "comunicado ao mercado": "Comunicado ao Mercado",
    "aviso aos acionistas": "Aviso aos Acionistas",
    "assembleia": "Assembleia (ata/edital)",
    "reuniao da administracao": "Reunião da Administração (ata)",
    "dados economico-financeiros": "Resultado / Dados Econ.-Financeiros",
}

# Formulários da SEC relevantes. 424B* e SC 13D/G casam por prefixo (startswith).
FORMS_SEC = ("8-K", "6-K", "10-Q", "10-K", "20-F", "424B", "SC 13D", "SC 13G")

TIMEOUT = 180


# ------------------------------------------------------------------ utilidades
def _norm(s: str | None) -> str:
    """minúsculas sem acento, para comparar categorias/razões sociais."""
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower().strip()


def _cod(x) -> str:
    """Codigo_CVM/CD_CVM como string sem zeros à esquerda (compara IPE com cadastro)."""
    s = str(x or "").strip().lstrip("0")
    return s


def _zip_csv(url: str, sufixo: str) -> list[dict]:
    """Baixa um zip da CVM e lê o csv latin-1 cujo nome termina em `sufixo`."""
    r = requests.get(url, timeout=TIMEOUT)
    if r.status_code != 200:
        return []
    z = zipfile.ZipFile(io.BytesIO(r.content))
    nome = next((n for n in z.namelist() if n.endswith(sufixo)), None)
    if not nome:
        return []
    return list(csv.DictReader(io.TextIOWrapper(z.open(nome), encoding="latin-1"), delimiter=";"))


def carrega_cobertura() -> dict:
    return json.loads(COBERTURA.read_text(encoding="utf-8")).get("empresas", {})


# ------------------------------------------------------ resolução de ids (passo 1)
def _fca_ticker_cnpj(ano: int) -> dict[str, str]:
    """Codigo_Negociacao -> CNPJ pelo FCA valor mobiliário (cai para o ano anterior se vazio)."""
    for a in (ano, ano - 1):
        rows = _zip_csv(CVM_FCA.format(ano=a), f"valor_mobiliario_{a}.csv")
        out = {}
        for r in rows:
            cod = (r.get("Codigo_Negociacao") or "").strip().upper()
            if cod:
                out[cod] = (r.get("CNPJ_Companhia") or "").strip()
        if out:
            return out
    return {}


def _cad_por_cnpj() -> dict[str, dict]:
    """CNPJ -> {cod_cvm, denom} do cadastro de companhias abertas (ativas e canceladas)."""
    r = requests.get(CVM_CAD, timeout=TIMEOUT)
    r.raise_for_status()
    rows = list(csv.DictReader(io.TextIOWrapper(io.BytesIO(r.content), encoding="latin-1"), delimiter=";"))
    out: dict[str, dict] = {}
    for x in rows:
        cnpj = (x.get("CNPJ_CIA") or "").strip()
        if cnpj:
            out[cnpj] = {"cod_cvm": _cod(x.get("CD_CVM")), "denom": (x.get("DENOM_SOCIAL") or "").strip()}
    return out


def _sec_ticker_cik() -> dict[str, int]:
    """TICKER -> CIK pelo company_tickers.json da SEC."""
    r = requests.get(SEC_TICKERS, headers=HDR_SEC, timeout=TIMEOUT)
    r.raise_for_status()
    out: dict[str, int] = {}
    for v in r.json().values():
        t = (v.get("ticker") or "").upper()
        if t and t not in out:
            out[t] = int(v.get("cik_str"))
    return out


def resolve_ids(force: bool = False) -> dict:
    """(Re)resolve cod_cvm (ambiente CVM) e CIK (ambiente SEC) e grava cobertura_ids.json.
    Grava o que resolveu e marca o que não resolveu (campo `pendente`)."""
    if IDS.exists() and not force:
        return json.loads(IDS.read_text(encoding="utf-8"))

    cob = carrega_cobertura()
    ano = date.today().year
    precisa_cvm = any("CVM" in e.get("ambiente", []) for e in cob.values())
    precisa_sec = any("SEC" in e.get("ambiente", []) for e in cob.values())
    fca = _fca_ticker_cnpj(ano) if precisa_cvm else {}
    cad = _cad_por_cnpj() if precisa_cvm else {}
    sec = _sec_ticker_cik() if precisa_sec else {}

    out: dict[str, dict] = {}
    for tk, e in cob.items():
        amb = e.get("ambiente", [])
        rec: dict = {"nome": e.get("nome"), "setor": e.get("setor"), "ambiente": amb,
                     "cod_cvm": None, "cik": None, "cnpj": e.get("cnpj"), "pendente": []}

        if "CVM" in amb:
            cod = _cod(e.get("cod_cvm")) if e.get("cod_cvm") else ""
            fonte = "cobertura.json" if cod else ""
            if not cod:
                # ticker (ou BDR tambem_b3) -> CNPJ -> cod_cvm; usa o CNPJ da cobertura quando houver
                cnpj = e.get("cnpj") or fca.get(tk) or fca.get((e.get("tambem_b3") or "").upper())
                if cnpj and cnpj in cad:
                    cod, rec["cnpj"], fonte = cad[cnpj]["cod_cvm"], cnpj, "cad_cia_aberta"
            if cod:
                rec["cod_cvm"], rec["cod_cvm_fonte"] = cod, fonte
            else:
                rec["pendente"].append("cod_cvm")

        if "SEC" in amb:
            cik = CIK_OVERRIDE.get(tk) or sec.get(tk.upper())
            if cik:
                rec["cik"] = int(cik)
                rec["cik_fonte"] = "override" if tk in CIK_OVERRIDE else "company_tickers"
            else:
                rec["pendente"].append("cik")

        if e.get("sem_acao"):
            rec["sem_acao"] = True
        out[tk] = rec

    doc = {"_doc": "Sidecar gerado por fontes.documentos.resolve_ids. cod_cvm (CVM) e cik (SEC) "
                    "resolvidos do cadastro CVM e do company_tickers.json da SEC. `pendente` lista o que não resolveu.",
           "resolvido_em": datetime.now().isoformat(timespec="seconds"),
           "ids": out}
    IDS.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    return doc


# ------------------------------------------------------------- coletor CVM (passo 2)
def _anos_ipe() -> list[int]:
    """Ano corrente; inclui o anterior perto da virada (jan/fev), quando o novo arquivo ainda está raso."""
    hoje = date.today()
    return [hoje.year - 1, hoje.year] if hoje.month <= 2 else [hoje.year]


def _coleta_cvm(ids: dict) -> list[dict]:
    """Documentos IPE das empresas cobertas, nas categorias de interesse. Metadados + link (não baixa PDF)."""
    # cod_cvm -> ticker/nome dos que têm ambiente CVM e cod_cvm resolvido
    por_cod: dict[str, tuple[str, str]] = {}
    for tk, r in ids.get("ids", {}).items():
        if "CVM" in r.get("ambiente", []) and r.get("cod_cvm"):
            por_cod[_cod(r["cod_cvm"])] = (tk, r.get("nome") or tk)
    if not por_cod:
        return []

    docs: list[dict] = []
    for ano in _anos_ipe():
        for x in _zip_csv(CVM_IPE.format(ano=ano), f"ipe_cia_aberta_{ano}.csv"):
            cod = _cod(x.get("Codigo_CVM"))
            if cod not in por_cod:
                continue
            rotulo = CATEGORIAS_CVM.get(_norm(x.get("Categoria")))
            if not rotulo:
                continue
            link = (x.get("Link_Download") or "").strip()
            if not link:
                continue
            tk, nome = por_cod[cod]
            tipo = (x.get("Tipo") or "").strip()
            assunto = (x.get("Assunto") or "").strip()
            titulo = assunto or (f"{rotulo} · {tipo}" if tipo else rotulo)
            prot = (x.get("Protocolo_Entrega") or "").strip()
            docs.append({
                "id": "CVM:" + (prot or f"{cod}:{link}"),
                "ticker": tk, "nome": nome, "ambiente": "CVM",
                "data": (x.get("Data_Entrega") or x.get("Data_Referencia") or "")[:10],
                "categoria": rotulo, "form": None, "titulo": titulo, "link": link,
            })
    return docs


# ------------------------------------------------------------- coletor SEC (passo 3)
def _form_ok(form: str) -> bool:
    f = (form or "").strip().upper()
    return any(f == p or f.startswith(p) for p in FORMS_SEC)


def _coleta_sec(ids: dict, limite: int = 40) -> list[dict]:
    """Filings recentes relevantes de cada CIK. Monta a URL do documento primário. Respeita rate limit."""
    docs: list[dict] = []
    alvos = [(tk, r) for tk, r in ids.get("ids", {}).items() if "SEC" in r.get("ambiente", []) and r.get("cik")]
    for tk, r in alvos:
        cik = int(r["cik"])
        try:
            resp = requests.get(SEC_SUB.format(cik10=f"{cik:010d}"), headers=HDR_SEC, timeout=TIMEOUT)
            if resp.status_code != 200:
                continue
            rec = resp.json().get("filings", {}).get("recent", {})
        except (requests.RequestException, ValueError):
            continue
        forms = rec.get("form", [])
        nome = r.get("nome") or tk
        vistos = 0
        for i, form in enumerate(forms):
            if vistos >= limite:
                break
            if not _form_ok(form):
                continue
            acc = (rec.get("accessionNumber", [None] * len(forms))[i] or "").strip()
            doc = (rec.get("primaryDocument", [""] * len(forms))[i] or "").strip()
            if not acc:
                continue
            link = SEC_DOC.format(cik=cik, acc=acc.replace("-", ""), doc=doc) if doc else \
                f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type={form}"
            desc = (rec.get("primaryDocDescription", [""] * len(forms))[i] or "").strip()
            rep = (rec.get("reportDate", [""] * len(forms))[i] or "").strip()
            titulo = desc or (f"{form} · {rep}" if rep else form)
            docs.append({
                "id": "SEC:" + acc,
                "ticker": tk, "nome": nome, "ambiente": "SEC",
                "data": (rec.get("filingDate", [""] * len(forms))[i] or "")[:10],
                "categoria": None, "form": form.strip().upper(), "titulo": titulo, "link": link,
            })
            vistos += 1
        time.sleep(0.15)   # ~8 req/s de folga no limite da SEC
    return docs


# --------------------------------------------------- coleta + ledger de delta (passo 4)
def coleta_atual(ids: dict | None = None) -> list[dict]:
    """Todos os documentos atuais (CVM + SEC) das empresas cobertas, mais recentes primeiro."""
    ids = ids or resolve_ids()
    docs = _coleta_cvm(ids) + _coleta_sec(ids)
    docs.sort(key=lambda d: (d.get("data") or ""), reverse=True)
    return docs


def _carrega_ledger() -> dict:
    try:
        return json.loads(LEDGER.read_text(encoding="utf-8")) if LEDGER.exists() else {}
    except (OSError, ValueError):
        return {}


def atualiza() -> str:
    """Baixa os documentos atuais, compara com o ledger, grava os novos em documentos_novos.json e
    atualiza o ledger. Idempotente: rodar duas vezes seguidas não gera novos na segunda."""
    ids = resolve_ids()
    docs = coleta_atual(ids)
    ledger = _carrega_ledger()
    hoje = date.today().isoformat()

    novos = []
    for d in docs:
        if d["id"] in ledger:
            continue
        novos.append({**d, "novo": True})
        ledger[d["id"]] = {"visto_em": hoje, "ticker": d["ticker"], "ambiente": d["ambiente"],
                           "data": d.get("data"), "form": d.get("form"), "categoria": d.get("categoria")}

    LEDGER.write_text(json.dumps(ledger, ensure_ascii=False, indent=0), encoding="utf-8")
    NOVOS.write_text(json.dumps({"atualizado": datetime.now().isoformat(timespec="seconds"),
                                 "documentos": novos}, ensure_ascii=False, indent=1), encoding="utf-8")

    n_cvm = sum(1 for d in novos if d["ambiente"] == "CVM")
    n_sec = sum(1 for d in novos if d["ambiente"] == "SEC")
    pend = [tk for tk, r in ids.get("ids", {}).items() if r.get("pendente")]
    return (f"{len(docs)} documentos coletados · {len(novos)} novos (CVM {n_cvm}, SEC {n_sec}) · "
            f"ledger {len(ledger)} ids · pendentes de id: {', '.join(pend) or 'nenhum'}")


def carrega_novos() -> list[dict]:
    """Lista dos documentos novos da última rodada (data/documentos_novos.json)."""
    try:
        return json.loads(NOVOS.read_text(encoding="utf-8")).get("documentos", []) if NOVOS.exists() else []
    except (OSError, ValueError):
        return []


# --------------------------------------------------------- fragmento HTML (passo 5)
def _link_ok(url: str) -> bool:
    """Só rende links das origens oficiais (CVM/SEC); descarta qualquer outra coisa."""
    u = (url or "").lower()
    return u.startswith("https://www.rad.cvm.gov.br/") or u.startswith("https://www.sec.gov/") \
        or u.startswith("https://data.sec.gov/")


def fragmento(novos: list[dict] | None = None) -> str:
    """Bloco HTML inline (sem CDN, sem dependência externa) listando os documentos novos por empresa,
    com link. Conteúdo vindo das fontes é escapado. Estado vazio discreto quando não há novidade."""
    novos = carrega_novos() if novos is None else novos
    cor_cvm, cor_sec = "#0B6E4F", "#1F4E79"
    css = (
        ".doc-wrap{font-family:" + config.FONTE_CORPO + ";color:#1a1a1a;"
        + ("font-style:italic;" if config.ESTILO_ITALICO else "") + "line-height:1.45;}"
        ".doc-wrap h3{font-family:" + config.FONTE_TITULO + ";font-size:1.15rem;margin:0 0 .3rem;}"
        ".doc-emp{font-family:" + config.FONTE_TITULO + ";font-size:1rem;margin:1rem 0 .35rem;"
        "border-bottom:1px solid #e3e3e3;padding-bottom:.2rem;}"
        ".doc-li{display:flex;gap:.55rem;align-items:baseline;padding:.2rem 0;font-size:.9rem;}"
        ".doc-tag{font-size:.66rem;font-weight:600;letter-spacing:.03em;color:#fff;border-radius:3px;"
        "padding:.08rem .34rem;white-space:nowrap;flex:0 0 auto;}"
        ".doc-dt{color:#6b6b6b;font-variant-numeric:tabular-nums;flex:0 0 auto;min-width:5.2rem;}"
        ".doc-tt{flex:1 1 auto;}"
        ".doc-tt a{color:#1a1a1a;text-decoration:none;border-bottom:1px solid #c9c9c9;}"
        ".doc-tt a:hover{border-bottom-color:#1a1a1a;}"
        ".doc-cat{color:#6b6b6b;font-size:.78rem;}"
        ".doc-empty{color:#8a8a8a;font-size:.88rem;padding:.6rem 0;}"
    )
    if not novos:
        corpo = '<p class="doc-empty">Sem documentos novos desde a última verificação.</p>'
    else:
        # agrupa por empresa, preservando ordem de recência
        ordem: list[str] = []
        grupos: dict[str, list[dict]] = {}
        for d in novos:
            tk = d.get("ticker") or "?"
            if tk not in grupos:
                grupos[tk] = []
                ordem.append(tk)
            grupos[tk].append(d)
        blocos = []
        for tk in ordem:
            ds = grupos[tk]
            nome = html.escape(ds[0].get("nome") or tk)
            blocos.append(f'<div class="doc-emp">{html.escape(tk)} · {nome}</div>')
            for d in ds:
                amb = d.get("ambiente")
                cor = cor_cvm if amb == "CVM" else cor_sec
                tag = html.escape(d.get("form") or amb or "")
                dt = html.escape(d.get("data") or "")
                titulo = html.escape(d.get("titulo") or "(sem título)")
                cat = html.escape(d.get("categoria") or "")
                link = d.get("link") or ""
                if _link_ok(link):
                    alvo = html.escape(link, quote=True)
                    tt = f'<a href="{alvo}" target="_blank" rel="noopener noreferrer nofollow">{titulo}</a>'
                else:
                    tt = titulo
                cat_html = f' <span class="doc-cat">· {cat}</span>' if cat else ""
                blocos.append(
                    f'<div class="doc-li"><span class="doc-tag" style="background:{cor}">{tag}</span>'
                    f'<span class="doc-dt">{dt}</span><span class="doc-tt">{tt}{cat_html}</span></div>')
        corpo = "\n".join(blocos)
    return f'<section class="doc-wrap"><style>{css}</style><h3>Documentos novos</h3>\n{corpo}\n</section>'


# --------------------------------------------------------------------- prova (passo 6)
def _amostra(docs: list[dict], tk: str, n: int = 4) -> None:
    ds = [d for d in docs if d["ticker"] == tk][:n]
    nome = ds[0]["nome"] if ds else ""
    print(f"\n  {tk} ({nome}) — {len([d for d in docs if d['ticker']==tk])} doc(s):")
    for d in ds:
        marca = d.get("form") or d.get("categoria") or d["ambiente"]
        print(f"    {d['data']}  [{d['ambiente']}/{marca}]  {(d['titulo'] or '')[:70]}")
        print(f"        {d['link']}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print("== resolve_ids ==")
    doc_ids = resolve_ids(force="--force" in sys.argv[1:])
    res = {tk: (r.get("cod_cvm"), r.get("cik"), r.get("pendente")) for tk, r in doc_ids["ids"].items()}
    ok = [tk for tk, (c, k, p) in res.items() if not p]
    pend = {tk: p for tk, (c, k, p) in res.items() if p}
    print(f"  resolvidos: {len(ok)}/{len(res)}  |  pendentes: {pend or 'nenhum'}")

    print("\n== atualiza (1ª vez) ==")
    print(" ", atualiza())
    print("\n== atualiza (2ª vez — prova de dedup) ==")
    print(" ", atualiza())
    print(f"  novos na 2ª rodada: {len(carrega_novos())} (esperado 0)")

    print("\n== amostra: últimos documentos por empresa ==")
    atual = coleta_atual(doc_ids)
    for tk in ("RDOR3", "VIVT3", "BBAS3", "NU", "V"):
        _amostra(atual, tk)
