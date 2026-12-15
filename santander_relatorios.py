"""Coletor de research do Santander (Santander Insights, plataforma BlueMatrix). Sessão: `python probe_gringas.py
--login santander` (entre em santandercibinsights.com, abra um relatório e feche).

O portal barra navegador automatizado sem janela ("automated browser access is not permitted"): roda com o Chrome
FORA DA TELA. Toda chamada à API exige o cabeçalho x-xsrf-token, capturado do 1º pedido da própria página.

Duas passadas, PDF COMPLETO de tudo (pdfLink dos metadados do documento), gravado em btg-research/globais (casa
"Santander"). Sem modelos: os relatórios de empresa não trazem planilha anexada (checado em 26/11/2026).
 1. Por empresa do cobertura.json: busca global por ticker (devolve só os relatórios com a empresa como papel PRINCIPAL e
    o símbolo, ex. "RDOR3 BZ").
 2. Feed geral (15/12/2026): a busca por ticker não devolve relatório sem papel principal, e por isso ficaram de fora os
    setoriais (LatAm TMT 2027 Outlook de 14/12, LatAm Banks, Insurance), a estratégia, o Brazil Financials Daily, as notas
    de ANS/ANAHP e a macro do Brasil. O feed (POST /api/document/v1/query, o mesmo da página inicial) traz tudo em ordem
    de publicação com os metadados; entra o que tem empresa da cobertura entre os papéis, setor da cobertura ou macro
    Brasil (ver _escolhe). Relatório de empresa de fora da cobertura não entra.

    python santander_relatorios.py            # últimos 3 dias
    python santander_relatorios.py --dias 10
    python santander_relatorios.py --dias 45 --retro-antes 2026-12-08   # carga do acervo: o que saiu antes da data
                                                                        # entra com retro=true (a leitura pula)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import uuid
from datetime import date, datetime, timedelta

import config
from fontes import escopo, gringas
from jpm_relatorios import ESPELHO, INDICE, TXT, SessaoVencida, _carrega, _grava, _texto_pdf

S = "https://santandercibinsights.com"
HOME = S + "/?contentType=FEEDS"
IDS, ESTADO = ESPELHO / "santander_ids.json", ESPELHO / "santander_estado.json"
PDFS = config.RAIZ.parent / "research-pdfs" / "santander"
RATING = re.compile(r"\b(Outperform|Underperform|Hold|Buy|Sell|Neutral)\b")
# Corpo do feed geral, igual ao da página inicial. Armadilhas (15/12/2026): "sort" tem de ser null (PUBLISHED devolve 400
# "Invalid Sort Field"; a ordem já vem decrescente por publicação), "searchSession" tem de ser um uuid, e da 2ª página em
# diante é preciso devolver shardDeepOffsets e shardSearcherTokens da resposta anterior (sem eles a 4ª página vem vazia).
FEED_BASE = {"name": None, "language": None, "searchTerms": {}, "firmIds": [], "useRecommendationEngine": False,
             "includeUserFollows": False, "videoOnly": False, "securityFilterType": "PRIMARY", "securityFilterSymbols": [],
             "changeActions": [], "divisions": [], "analysts": [], "analystRank": None, "industryTopicRelevancy": None,
             "sectors": [], "securities": [], "companies": [], "analystTags": [], "sectorTags": [], "securityTags": [],
             "documentTypes": [], "regions": [], "countries": [], "brokerSpecificTags": [], "brokerCustomFields": [],
             "gicsId": None, "mainSubjects": [], "assetClassIds": [], "globalSecurityIds": [], "smartTags": [],
             "useStaticDocumentList": False, "staticDocumentEncrypts": None, "staticDocumentListIgnoreRestrictionList": False,
             "filterIgnoreEntitlements": False, "filterIgnoreRestrictionList": False, "searchSession": None, "sort": None,
             "similarDocumentUuid": None, "paging": {"page": 1, "pageSize": 50}, "weaviateOffset": 0, "weaviateLimit": 50}
SETOR_RX = re.compile("|".join(f"(?:{p})" for p in escopo.SETORES_COB.values()), re.I)
EXCLUI = re.compile(escopo.FORA + "|" + escopo.RENDA_FIXA, re.I)
BRASIL = re.compile(r"Bra[sz]il|\bCopom\b|\bSelic\b|\bIPCA\b|\bBCB\b|\bBRL|IBC-?Br|\bPNAD\b|\bCAGED\b|\bCMN\b|\bIBGE\b", re.I)
FALHA_FEED: list[str] = []        # preenchido por coletar(); main() devolve 4 quando o feed falha (a rotina fica marcada)
FALHA_DOC: list[str] = []         # documentos que não baixaram depois de 3 tentativas (ficam para a próxima rodada)
SOBRA: list[int] = []             # rodada que bateu no teto: quantos ficaram para a próxima
# 15/12/2026: a 1ª carga de 45 dias (13 páginas do feed + 39 PDFs em ~3 min, sem pausa) terminou com "socket hang up" e o
# portal parou de responder ao nosso IP por um tempo. Pausa entre documentos e teto por rodada: a carga grande se faz em
# várias rodadas (o que sobra fica para a seguinte, o índice deduplica).
PAUSA_MS = 6000
TETO_DOCS = 40


def _abre(p) -> dict:
    tok = {}
    p.page.on("request", lambda req: tok.setdefault("t", req.headers.get("x-xsrf-token")) if req.headers.get("x-xsrf-token") else None)
    # 30/11/2026: sob carga o token x-xsrf passava de 10 s e o coletor declarava sessão vencida à toa (a sessão estava
    # boa). Espera até ~60 s, com uma recarga no meio, antes de desistir.
    p.abre(HOME)
    for i in range(30):
        p.page.wait_for_timeout(2000)
        if tok.get("t") and "login" not in p.page.url and "bluematrix" not in p.page.url:
            break
        if i == 14:
            p.abre(HOME)
    if "login" in p.page.url or "bluematrix" in p.page.url or not tok.get("t"):
        raise SessaoVencida(f"sem sessão ({p.page.url[:60]})")
    return {"content-type": "application/json", "accept": "application/json, text/plain, */*", "x-xsrf-token": tok["t"]}


def _busca(p, H, termo: str) -> tuple[str | None, list[dict]]:
    corpo = {"searchString": termo, "overrideTickerMatch": False, "useSemanticSearch": False, "micrositeId": None,
             "firmId": None, "sort": {"sortField": "PUBLISHED", "sortOrder": "DESC"}}
    r = p.ctx.request.post(S + "/api/global-search/v1", data=json.dumps(corpo), headers=H, timeout=90000)
    try:
        j = r.json()
    except Exception:
        raise SessaoVencida(f"global-search {r.status}")
    lst = ((j.get("documents") or {}).get("results") or {}).get("list") or []
    return j.get("documentFilterSymbol"), lst


def _pega(p, url: str, **kw):
    """GET com 3 tentativas: numa carga de 45 dias o portal derrubou a conexão ("socket hang up") no 40º documento e a
    exceção matou a coleta inteira (15/12/2026)."""
    for i in range(3):
        try:
            return p.ctx.request.get(url, **kw)
        except Exception as e:
            if i == 2:
                raise RuntimeError(f"{type(e).__name__}: {str(e).splitlines()[0][:120]}") from None   # sem o log de cabeçalhos
            p.page.wait_for_timeout(4000 * (i + 1))


def _feed(p, H, corte: str) -> list[dict]:
    """Feed geral do portal até a data de corte (50 por página, ~3,5 dias por página em dez/2026)."""
    sess, ant, out = str(uuid.uuid4()), None, []
    for pg in range(1, 61):
        corpo = dict(FEED_BASE, searchSession=sess, paging={"page": pg, "pageSize": 50})
        if ant:
            corpo["shardDeepOffsets"], corpo["shardSearcherTokens"] = ant.get("shardDeepOffsets"), ant.get("shardSearcherTokens")
        r = p.ctx.request.post(S + "/api/document/v1/query", data=json.dumps(corpo), headers=H, timeout=90000)
        if r.status != 200:
            raise RuntimeError(f"feed geral: HTTP {r.status} na página {pg} ({r.text()[:160]})")
        ant = r.json()
        docs = ant.get("documents") or []
        if pg == 1 and not docs:
            raise RuntimeError("feed geral: 1ª página vazia")
        out += [d for d in docs if (d.get("published") or "")[:10] >= corte]
        if not docs or (docs[-1].get("published") or "")[:10] < corte:
            break
        p.page.wait_for_timeout(1500)       # sem rajada: ver PAUSA_MS
    return out


def _escolhe(d: dict, simb: dict) -> list[str] | None:
    """Documento do feed: None = fora do escopo; lista = tickers da cobertura ligados a ele (vazia em setorial ou macro
    sem papel coberto). Regras: papel principal coberto entra; papel principal de fora não entra (relatório de empresa
    que ele não cobre); sem papel principal (setorial, estratégia, diário, macro) entra se tiver empresa da cobertura
    entre os papéis relacionados ou no título, se for nota LatAm de setor da cobertura, ou macro que trate do Brasil.
    Outro país ou renda fixa no título fica fora, salvo empresa da cobertura no título."""
    def tks(chave: str) -> list[str]:
        return [simb[x["symbol"]] for x in (d.get(chave) or []) if isinstance(x, dict) and x.get("symbol") in simb]
    prim, rel = tks("securities"), tks("relatedSecurities")
    if prim:
        return prim + [t for t in rel if t not in prim]
    if d.get("securities"):
        return None
    titulo = d.get("title") or ""
    if EXCLUI.search(titulo) and not escopo.cita_cobertura(titulo):
        return None
    if rel:
        return rel
    if escopo.cita_cobertura(titulo):
        return []
    tipo = (d.get("documentType") or {}).get("name") or ""
    if not re.search("LatAm", tipo, re.I):
        return None                                         # crédito europeu, juros G-10, renda fixa dos EUA...
    setores = " ".join((x.get("name") or "") for x in (d.get("sectors") or []) if isinstance(x, dict))
    if SETOR_RX.search(setores + " " + titulo):
        return []
    # macro: o portal não marca o país; o título raramente diz ("Primary Surplus Meets Expectations"), a sinopse diz
    if re.search("Macro", tipo, re.I) and BRASIL.search(titulo + " " + (d.get("synopsis") or "")[:600]):
        return []
    return None


def coletar(dias: int, retro_antes: str = "") -> list[dict]:
    TXT.mkdir(parents=True, exist_ok=True)
    PDFS.mkdir(parents=True, exist_ok=True)
    indice, ids = _carrega(INDICE, {}), _carrega(IDS, {})
    emp = json.loads((config.RAIZ / "cobertura.json").read_text(encoding="utf-8"))["empresas"]
    corte = (date.today() - timedelta(days=dias)).isoformat()
    novos = []
    with gringas.Portal("santander", headless="fora") as p:
        H = _abre(p)
        docs, quem = {}, {}
        for tk in emp:
            if tk in ids and not ids[tk]:
                continue                                    # já sabemos que o Santander não cobre
            simbolo, lst = _busca(p, H, tk)
            if tk not in ids:
                ids[tk] = simbolo if simbolo and simbolo.split()[0] in (tk, tk.split(".")[0]) else None
                print(f"  {tk:7s} -> {ids[tk] or 'sem cobertura Santander'}")
            if not ids[tk]:
                continue
            for d in lst:
                if (d.get("published") or "")[:10] >= corte:
                    docs[d["encrypt"]] = d
                    quem.setdefault(d["encrypt"], []).append(tk)
        _grava(IDS, ids)
        # 2ª passada (15/12/2026): feed geral, para o que não tem a empresa como papel principal
        simb, via = {v: k for k, v in ids.items() if v}, {}
        FALHA_FEED.clear()
        FALHA_DOC.clear()
        try:
            feed = _feed(p, H, corte)
        except Exception as e:
            feed = []
            FALHA_FEED.append(str(e)[:200])
            print(f"  {e}", file=sys.stderr)
        for d in feed:
            tks = _escolhe(d, simb)
            if tks is None or not d.get("encrypt"):
                continue
            enc = d["encrypt"]
            if enc not in docs:
                docs[enc], via[enc] = d, "feed"
            for t in tks:
                if t not in quem.setdefault(enc, []):
                    quem[enc].append(t)
        print(f"  feed geral: {len(feed)} documento(s) desde {corte}, {len(via)} no escopo além da busca por ticker")
        # do mais novo para o mais antigo: com o teto por rodada, o que fica para depois é o mais velho
        for enc, d in sorted(docs.items(), key=lambda x: x[1].get("published") or "", reverse=True):
            if enc in indice:
                continue
            if len(novos) + len(FALHA_DOC) >= TETO_DOCS:
                resta = sum(1 for e in docs if e not in indice)
                print(f"  teto de {TETO_DOCS} documentos por rodada: {resta} ficam para a próxima")
                SOBRA.append(resta)
                break
            p.page.wait_for_timeout(PAUSA_MS)
            try:
                det = _pega(p, f"{S}/api/document/v1/document/{enc}", headers=H, timeout=60000).json()
                link = det.get("pdfLink")
                dados = _pega(p, S + link, timeout=180000).body() if link else b""
            except Exception as e:         # fica fora do índice e a próxima rodada tenta de novo
                FALHA_DOC.append(enc)
                print(f"  {enc}: {e} — {(d.get('title') or '')[:60]}", file=sys.stderr)
                continue
            if dados[:4] != b"%PDF":
                print(f"  {enc}: sem PDF — {(d.get('title') or '')[:60]}", file=sys.stderr)
                continue
            texto, npag = _texto_pdf(dados)
            (PDFS / f"{enc}.pdf").write_bytes(dados)
            (TXT / f"{enc}.txt").write_text("FONTE: PDF completo\n\n" + texto, encoding="utf-8")
            # 12/12/2026: o portal manda fullName / firstName + lastName (com * no fim); as chaves antigas (name,
            # displayName) não existem e o analista ficou vazio em todos os relatórios do Santander.
            an = [(a.get("fullName") or " ".join(x for x in (a.get("firstName"), a.get("lastName")) if x) or a.get("name")
                   or a.get("displayName") or "").strip(" *") for a in (det.get("analysts") or d.get("analysts") or []) if isinstance(a, dict)]
            data_pub, hora_pub = gringas.brt(d.get("published"))          # Brasília (12/12/2026)
            mr = RATING.search(texto[:2500])
            # tipo = tipo de documento + setores do portal: é por aí que a leitura reconhece setorial, diário e macro
            # quando o título não diz (ex.: "A Quick Price Analysis of Our Sector", setor Telecommunications)
            tp = re.sub(r"^\s*\d+\.\s*", "", ((det.get("documentType") or d.get("documentType") or {}).get("name") or "")).strip()
            st = [x.get("name") for x in (det.get("sectors") or d.get("sectors") or []) if isinstance(x, dict) and x.get("name")]
            if re.search("Macro", tp, re.I) and not st:
                st = ["Brazil Macro"]       # macro só entra quando trata do Brasil (_escolhe); o título quase nunca diz o país
            reg = {"id": enc, "casa": "Santander", "titulo": (d.get("title") or "")[:200], "empresa": ", ".join(quem.get(enc, [])),
                   "tipo": " · ".join(x for x in (tp, ", ".join(st)) if x)[:120], "via": via.get(enc, "ticker"),
                   "analista": ", ".join(x for x in an if x)[:80], "rating": mr.group(1) if mr else "",
                   "data": data_pub or (d.get("published") or "")[:10], "hora": hora_pub, "paginas": npag, "chars": len(texto),
                   "coletado": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "arquivo": f"{enc}.pdf",
                   "sha1": hashlib.sha1(dados).hexdigest()[:16], "cobertura_santander": quem.get(enc, []),
                   "sinopse": re.sub(r"\s+", " ", d.get("synopsis") or "")[:400], "fonte_url": f"{S}/report/{enc}"}
            if retro_antes and reg["data"] < retro_antes:
                reg["retro"] = True                         # carga do acervo: a leitura pula (ver leitura.montar)
            indice[enc] = reg
            _grava(INDICE, indice)
            novos.append(reg)
            print(f"  + {reg['data']} {reg['hora']} [{', '.join(reg['cobertura_santander'])}] {reg['titulo'][:80]} · {npag}p"
                  f" · {reg['via']}{' · retro' if reg.get('retro') else ''}")
    return novos


def aviso_sessao(motivo: str) -> None:
    try:                                   # 01/12/2026: registro central de quedas (saúde repete com som às 06:35)
        from fontes import quedas
        quedas.registra("santander", "Santander", "python probe_gringas.py --login santander")
    except Exception:
        pass
    est = _carrega(ESTADO, {})
    hoje = date.today().isoformat()
    print(f"sessão do Santander vencida ({motivo}): rode `python probe_gringas.py --login santander`", file=sys.stderr)
    try:
        from fontes import telegram
        if est.get("aviso_sessao") != hoje and telegram.disponivel():
            telegram.enviar(urgente=True, texto="<b>Santander Research</b> · a sessão do Santander Insights venceu. No laptop: "
                            "<code>python probe_gringas.py --login santander</code> (entre em santandercibinsights.com e feche)")
            est["aviso_sessao"] = hoje
            _grava(ESTADO, est)
    except Exception as e:
        print(f"  telegram: {e}", file=sys.stderr)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Coletor de research do Santander Insights.")
    ap.add_argument("--dias", type=int, default=3)
    ap.add_argument("--retro-antes", default="", metavar="AAAA-MM-DD",
                    help="carga do acervo: relatório publicado antes desta data entra com retro=true (não vai para a leitura)")
    a = ap.parse_args()
    try:
        if not a.retro_antes:
            a.dias = gringas.janela("santander", a.dias)   # mais dias se a última coleta boa foi há mais de 3 (12/12/2026)
        novos = coletar(a.dias, a.retro_antes)
        # só conta como coleta boa se nada ficou para trás (teto ou download que falhou): senão a próxima rodada abre a
        # janela de novo desde a última boa (gringas.janela) e pega o que faltou
        if not FALHA_FEED and not FALHA_DOC and not SOBRA and not a.retro_antes:
            gringas.marca_ok("santander")
    except SessaoVencida as e:
        aviso_sessao(str(e))
        return 3
    except Exception as e:             # erro de rede do Playwright traz os cabeçalhos da requisição: sai curto
        linhas = str(e).splitlines()
        print(f"Santander: falhou — {type(e).__name__}: {(linhas[0] if linhas else '')[:160]}", file=sys.stderr)
        return 1
    print(f"Santander: {len(novos)} relatório(s) novo(s) em {a.dias} dia(s)"
          + (f"; {len(FALHA_DOC)} não baixaram (ficam para a próxima rodada)" if FALHA_DOC else ""))
    if FALHA_FEED:        # a busca por ticker rodou, mas setoriais/estratégia/macro ficaram de fora: a rotina sai com erro
        print(f"Santander: feed geral falhou ({FALHA_FEED[0]})", file=sys.stderr)
        return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
