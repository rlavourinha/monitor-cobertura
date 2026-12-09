"""Recompra das GLOBAIS da cobertura (empresas na SEC: NU, XP, INTR, V, MA, VZ, TEF). Pedido de 09/12/2026: o screening
não tinha recompra do Nubank nem das globais; controlar quando há recompra e plotar no gráfico (aba Recompra do celular).

A CVM (recompra_cobertura/programas/diaria) não cobre quem arquiva na SEC. Fonte aqui, tudo primário na SEC (EDGAR):
  10-Q / 10-K   tabela mensal "Issuer Purchases of Equity Securities" (ações, preço médio, programa e saldo autorizado)
  20-F          Item 16E (mesma tabela, mensal, do ano fiscal)
  6-K           press releases e demonstrações trimestrais de quem é emissor estrangeiro (anúncio de programa, executado
                no trimestre, nota de patrimônio/fluxo de caixa)
O texto de cada arquivamento é baixado uma vez (cache por accession) e só o trecho sobre recompra vai ao material; o Opus
lê o material e escreve data/recompra_globais.json. Só chama o modelo quando o material muda (hash), como
recompra_programas.py. User-Agent genérico do projeto (fontes.documentos.UA): NUNCA e-mail/nome do usuário.

    python recompra_globais.py            # atualiza (Opus só se houver arquivamento novo)
    python recompra_globais.py --forcar
    python recompra_globais.py --material # só monta o material (sem modelo)
"""
from __future__ import annotations

import gzip
import hashlib
import html
import json
import re
import sys
import time
import urllib.request
from datetime import date

import config
from fontes import documentos as DOC

SAIDA = config.DATA / "recompra_globais.json"            # versionado: o site lê
CACHE = config.DATA / "recompra_globais_cache.json"      # runtime (gitignore): trechos por accession
MATERIAL = config.OUTPUT / "recompra_globais_material.md"
DESDE = "2024-01-01"
GLOBAIS = {"NU": "Nu Holdings", "XP": "XP Inc.", "INTR": "Inter & Co", "V": "Visa", "MA": "Mastercard", "VZ": "Verizon",
           "TEF": "Telefónica S.A."}
PERIODICOS = ("10-Q", "10-K", "20-F", "10-K/A", "20-F/A")
SEIS_K_MAX = {"TEF": 0}            # Telefónica arquiva centenas de 6-K (CNMV é o regulador primário): só o 20-F
RX_SEC = re.compile(r"(?i)issuer\s+purchases\s+of\s+equity\s+securities|purchases\s+of\s+equity\s+securities\s+by\s+the\s+issuer")
RX_6K = re.compile(r"(?i)(?:share|stock)s?\s+repurchase|repurchase\s+program|buy-?back|treasury\s+shares|"
                   r"repurchased\s+[\w\s,.$]{0,60}?shares|acquisition\s+of\s+(?:own|treasury)\s+shares|recompra")
HDR = DOC.HDR_SEC

PROMPT = """Você extrai a RECOMPRA DE AÇÕES de empresas que arquivam na SEC (10-Q, 10-K, 20-F, 6-K). Leia o material em
{MATERIAL} (Read, em partes, até o fim) e escreva {SAIDA} (Write) com este JSON exato:

{{"gerado": "{HOJE}", "empresas": {{"TICKER": {{
  "moeda": "USD"|"EUR"|"BRL",          // moeda em que a ação é negociada e o preço médio é informado
  "programas": [ {{                    // TODOS os programas citados de 2023 em diante, do mais antigo ao mais novo
     "anuncio": "AAAA-MM-DD"|null, "inicio": "AAAA-MM-DD"|null, "fim": "AAAA-MM-DD"|null,
     "valor_max": número|null, "qtd_max": número|null,      // na moeda do programa; ações em unidades
     "moeda_valor": "USD"|"EUR"|"BRL"|null,
     "status": "vigente"|"encerrado"|"esgotado"|"substituído",
     "executado_valor": número|null, "executado_acoes": número|null, "executado_ate": "AAAA-MM-DD"|null,
     "saldo_valor": número|null, "saldo_em": "AAAA-MM-DD"|null,
     "fonte": "link do arquivamento", "nota": "texto curto"|null }} ],
  "execucao": [ {{                     // uma linha por PERÍODO com recompra informada (inclui zero se o documento diz zero)
     "ini": "AAAA-MM-DD", "fim": "AAAA-MM-DD", "granularidade": "mes"|"trimestre"|"semestre"|"ano",
     "acoes": número|null, "preco_medio": número|null, "valor": número|null,   // valor na moeda de "moeda" (ou moeda_valor)
     "moeda_valor": "USD"|"EUR"|"BRL"|null,
     "so_programa": true|false,        // true = só compras do programa (tabela mostra "as part of publicly announced plans")
     "fonte": "link do arquivamento" }} ],
  "nota": "lacunas e ambiguidades (ex.: só anual; período sem documento)"|null }}}}}}

Regras:
- Números SEM separador de milhar, ponto decimal, em unidades (não em milhões): 1.5 billion = 1500000000.
- Prefira a granularidade mais fina: tabela mensal do 10-Q/10-K/20-F. Se houver mensal e trimestral do mesmo período,
  fique com a mensal. Não duplique o mesmo mês vindo de dois documentos (o 10-K repete o último trimestre).
- Na tabela mensal, "total number of shares purchased" pode incluir ações retidas para imposto de planos de remuneração:
  use a coluna das compras do programa ("purchased as part of publicly announced plans") quando existir e marque so_programa.
- 6-K de emissor estrangeiro: execução trimestral vem da nota de patrimônio ou do fluxo de caixa (ex.: "repurchase of
  shares", "acquisition of treasury shares"); use o trimestre isolado, não o acumulado do ano (subtraia se preciso).
- "Repurchase agreements" (compromissadas) NÃO é recompra de ações: ignore.
- Não invente: campo que o documento não traz fica null. Inclua todas as empresas: {TICKERS}.
- Responda só "ok" ao terminar."""


def _get(url: str, tent: int = 3) -> bytes:
    err = None
    for i in range(tent):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=HDR), timeout=90) as r:
                b = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    b = gzip.decompress(b)
            time.sleep(0.15)                       # SEC: até 10 req/s
            return b
        except Exception as e:                     # noqa: BLE001
            err = e
            time.sleep(2 * (i + 1))
    raise err


def _texto(b: bytes) -> str:
    s = b.decode("utf-8", errors="replace")
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s)
    s = re.sub(r"(?i)</t[dh]>", " | ", s)
    s = re.sub(r"(?i)</tr>|<br\s*/?>|</p>|</div>", "\n", s)
    s = html.unescape(re.sub(r"<[^>]+>", " ", s))
    s = re.sub(r"[ \t\xa0]+", " ", s)
    return re.sub(r"\n\s*\n+", "\n", s)


def _trechos(txt: str, periodico: bool) -> str:
    if periodico:
        ms = list(RX_SEC.finditer(txt))
        if not ms:
            return ""
        m = ms[-1] if len(ms) > 1 and len(txt) - ms[-1].start() > 2000 else ms[0]   # o 1º costuma ser o sumário
        for x in ms:                                   # a seção de verdade tem tabela logo depois
            if "|" in txt[x.start(): x.start() + 1500]:
                m = x
                break
        return txt[max(0, m.start() - 300): m.start() + 7000]
    jan = []
    for m in RX_6K.finditer(txt):
        a, b = max(0, m.start() - 1200), m.end() + 1800
        if jan and a <= jan[-1][1]:
            jan[-1][1] = b
        else:
            jan.append([a, b])
    return "\n[...]\n".join(txt[a:b] for a, b in jan[:4])[:9000]


def _ciks() -> dict[str, int]:
    tk = DOC._sec_ticker_cik()
    out = {}
    for t in GLOBAIS:
        c = DOC.CIK_OVERRIDE.get(t) or tk.get(t)
        if c:
            out[t] = int(c)
    return out


def coleta() -> dict:
    cache = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}
    for tk, cik in _ciks().items():
        sub = json.loads(_get(DOC.SEC_SUB.format(cik10=f"{cik:010d}")))
        r = sub["filings"]["recent"]
        n6k = 0
        for i in range(len(r["form"])):
            form, dt, acc, prim = r["form"][i], r["filingDate"][i], r["accessionNumber"][i], r["primaryDocument"][i]
            if dt < DESDE or form not in PERIODICOS + ("6-K", "6-K/A"):
                continue
            if form.startswith("6-K"):
                n6k += 1
                if n6k > SEIS_K_MAX.get(tk, 400):
                    continue
            if acc in cache:
                continue
            base = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/"
            docs = [prim]
            if form.startswith("6-K"):
                try:
                    idx = json.loads(_get(base + "index.json"))["directory"]["item"]
                    docs = [x["name"] for x in idx if x["name"].lower().endswith((".htm", ".html"))
                            and "index" not in x["name"].lower() and int(x.get("size") or 0) < 6_000_000]
                except Exception:                  # noqa: BLE001
                    pass
            partes = []
            for d in docs[:6]:
                try:
                    t = _trechos(_texto(_get(base + d)), form in PERIODICOS)
                except Exception as e:             # noqa: BLE001
                    t = ""
                    print(f"  {tk} {acc} {d}: {e}", file=sys.stderr)
                if t:
                    partes.append({"doc": d, "link": base + d, "trecho": t})
            cache[acc] = {"tk": tk, "form": form, "data": dt, "partes": partes}
            print(f"{tk} {dt} {form} {acc}: {len(partes)} trecho(s)", flush=True)
            CACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    CACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    return cache


def material(cache: dict) -> tuple[str, str]:
    linhas = [f"# Recompra das globais (SEC), arquivamentos desde {DESDE}, montado em {date.today():%d/%m/%Y}", ""]
    for tk, nome in GLOBAIS.items():
        regs = sorted((v for v in cache.values() if v["tk"] == tk and v["partes"]), key=lambda v: v["data"], reverse=True)
        linhas += [f"## {tk} — {nome}", ""]
        if not regs:
            linhas += ["(nenhum trecho sobre recompra nos arquivamentos desde " + DESDE + ")", ""]
        for v in regs[:40]:
            for p in v["partes"]:
                linhas += [f"### {v['data']} · {v['form']} · {p['doc']}", f"link: {p['link']}", "", p["trecho"], ""]
    md = "\n".join(linhas)
    return md, hashlib.sha256(md.encode("utf-8")).hexdigest()


def atualiza(forcar: bool = False, so_material: bool = False) -> str:
    try:
        cache = coleta()
    except Exception as e:                         # noqa: BLE001
        return f"coleta SEC falhou: {e}"
    md, h = material(cache)
    config.OUTPUT.mkdir(parents=True, exist_ok=True)
    MATERIAL.write_text(md, encoding="utf-8")
    if so_material:
        return f"material: {len(md)} caracteres em {MATERIAL}"
    ant = json.loads(SAIDA.read_text(encoding="utf-8")) if SAIDA.exists() else {}
    if not forcar and ant.get("_hash") == h:
        return "sem arquivamento novo"
    import leitura_headless as H
    t0 = time.time()
    if H._chama_claude(PROMPT.format(MATERIAL=MATERIAL, SAIDA=SAIDA, HOJE=date.today().isoformat(),
                                     TICKERS=", ".join(GLOBAIS)), "recompra/globais") is None:
        return "modelo falhou"
    if not SAIDA.exists() or SAIDA.stat().st_mtime < t0:
        return "modelo não escreveu o JSON"
    d = json.loads(SAIDA.read_text(encoding="utf-8"))
    d["_hash"] = h
    d["_doc"] = ("Recompra das globais (SEC: 10-Q/10-K mensal, 20-F Item 16E, 6-K), lida pelo Opus em recompra_globais.py. "
                 "Programas e execução por período, com o link do arquivamento.")
    SAIDA.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    E = d.get("empresas") or {}
    return f"{len(E)} globais, {sum(len(e.get('execucao') or []) for e in E.values())} períodos de execução"


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(atualiza("--forcar" in sys.argv, "--material" in sys.argv))
