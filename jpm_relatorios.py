"""Coletor de research do J.P. Morgan Markets (casa global), sem janela, com a sessão salva por `probe_gringas.py --login jpm`.

Para cada empresa do cobertura.json: lista os relatórios recentes do JPM (API GraphQL do próprio portal), baixa o PDF
COMPLETO e grava o texto onde a leitura.py já lê as globais:

    btg-research/globais/txt/<id>.txt     "FONTE: PDF completo" + texto (pypdf, até 80 páginas)
    btg-research/globais/indice.json      {id: {casa: "JPMorgan", titulo, empresa, analista, rating, data, ...}}
    Claude/research-pdfs/jpm/<id>.pdf     o PDF (fora de repositório git)

    python jpm_relatorios.py               # relatórios dos últimos 3 dias das empresas cobertas
    python jpm_relatorios.py --dias 10     # janela maior (1ª carga)
    python jpm_relatorios.py --resolver    # (re)descobre o código JPM de cada ticker (cache em globais/jpm_ids.json)
    python jpm_relatorios.py --estimativas # força a foto de valuation agora (normalmente sai 1x por semana sozinha)

Foto semanal de valuation (pedido de 26/11/2026, para ter histórico): na 1ª execução de cada semana ISO grava a tabela
de estimativas do JPM de cada empresa (receita, EBIT, margens, EPS, dividend yield, P/E, P/BV de FY-2 a FY+2) com
rating, preço-alvo e preço implícito, em btg-research/globais/jpm_estimativas/AAAA-MM-DD.json e, em formato longo para
o Excel (ponto decimal, valor como veio), em jpm_estimativas.csv. Fica no repositório PRIVADO: é research do JPM.
ATENÇÃO: o "Dividend yield" do JPM é só provento; recompra não aparece na tabela.

Sessão vencida (o portal devolve login em vez de JSON): avisa no Telegram uma vez por dia e sai com código 3.
Para renovar: `python probe_gringas.py --login jpm` (abre a janela; entre e feche).
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import sys
import traceback
from datetime import date, datetime, timedelta
from pathlib import Path

import config
from fontes import escopo, gringas

ESPELHO = config.RAIZ.parent / "btg-research" / "globais"
TXT, INDICE, IDS, ESTADO = ESPELHO / "txt", ESPELHO / "indice.json", ESPELHO / "jpm_ids.json", ESPELHO / "jpm_estado.json"
PDFS = config.RAIZ.parent / "research-pdfs" / "jpm"
BASE = "https://markets.jpmorgan.com"
GQL = BASE + "/research/controller/graphql/query-v2"
PDF_URL = BASE + "/contentviewer/api/articles/{id}/pdf"
AQUECE = BASE + "/jpmm/research.browse.company?companyId=MA.N"
QUERY = json.loads((Path(__file__).resolve().parent / "fontes" / "jpm_query_artigos.json").read_text(encoding="utf-8"))
MAX_PAGINAS = 1000   # sem corte por página: a leitura corta nos avisos legais (fontes/recorte.py)
RATING = re.compile(r"\b(Overweight|Underweight|Neutral|Not Rated|Restricted)\b")
MESES = {m: i for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}
FIXOS = {"TEF": ["TEF.MC"], "TIT": ["TLIT.MI", "TIT.MI"], "CEF": []}     # sem listagem / listagem fora dos EUA
QUERY_EMPRESA = json.loads((Path(__file__).resolve().parent / "fontes" / "jpm_query_empresa.json").read_text(encoding="utf-8"))
ESTIM_DIR, ESTIM_CSV = ESPELHO / "jpm_estimativas", ESPELHO / "jpm_estimativas.csv"


class SessaoVencida(RuntimeError):
    pass


# 12/12/2026 (pedido dele: "comece por JPMorgan e Morgan Stanley"): a busca era só por empresa, então macro Brasil e
# estratégia Brasil/LatAm só entravam quando marcavam um papel da cobertura. Duas buscas a mais, fora da empresa:
#   macro      = país Brasil + disciplina Economia (Data Watch - Brazil semanal, comentários de dado, COPOM, EMOS, Latin
#                America Data Watch); sai o calendário semanal da região (série 9000731), que é só agenda
#   estrategia = séries de estratégia de ações Brasil/LatAm + tudo que a estrategista-chefe assina
# Volume medido em 12/11-12/12/2026: 22 de macro e 5 de estratégia em 30 dias. Ficaram de fora, de propósito: LatAm First
# to Market (diário, 22/mês, resumo dos próprios relatórios), EM Money Trail e EM Equity Strategy (emergentes em geral).
QUERY_TEMA = ("query($n: [ResearchQueryNode], $s: Int) { researchService { research(q: {queryNode: {operator: AND, children: $n}, "
              "options: {count: 20, start: $s, sortOrder: PUBLICATION_DATE, sortDirection: DESCENDING}}) { count results { "
              "id publicationDate pageCount title subtitle synopsis documentType publications { results { id } } "
              "analysts { results { displayName primary } } } } } }")
QUERY_SERIES = ("query($v: [String]) { referenceDataService { publications(q: {queryNode: {operator: EQUALS, item: ID, values: $v}, "
                "options: {count: 50}}) { results { id displayName } } } }")
SERIES_ESTRATEGIA = ["9000968",    # Brazil Equity Strategy
                     "9000967",    # LatAm Portfolio Managers' Review (LatAm Monthly Wrap, mensal)
                     "9000555",    # LatAm Equity Year Ahead (carteira do ano)
                     "9001139",    # LatAm 2H Outlook
                     "9001810",    # LatAm Equity Strategy
                     "9000225",    # LatAm Strategy Dashboards
                     "9000973"]    # LatAm Equity Question Book
ESTRATEGISTAS = ["O089612"]        # Emy Shayo Cherman (Head of LatAm and Brazil Strategy): pega as notas fora de série
# Bloco EUA (12/12/2026, pedido dele: "ligue o núcleo no bloco EUA"): macro e estratégia dos EUA/global, só as peças
# semanais. Volume medido em 12/11-12/12/2026: 15 em 30 dias. De fora, de propósito: Global Data Watch (90 p por semana;
# ele ficou de decidir), Daily Economic Briefing (16/mês), Federal Reserve NLP Report e os pacotes diários de juros.
SERIES_EUA = ["33",          # US Weekly Prospects (Michael Feroli, economista-chefe EUA; semanal, ~19 p)
              "155504",      # The J.P. Morgan View (multi-ativos; semanal, ~16 p)
              "9002091",     # Global Equity Strategy (Dubravko Lakos-Bujas; ~2 por mês, ~96 p)
              "470966"]      # Flows & Liquidity (Nikolaos Panigirtzoglou; semanal, ~34 p)
TIPO_EUA = "EUA: macro e estratégia"
_FILTRO_BASE = QUERY["variables"]["researchQueryNodeChildren"]      # mesmas exclusões da busca por empresa (e-mail de vendas, modelo...)
TEMAS = {
    "macro": _FILTRO_BASE + [{"item": "COUNTRY", "operator": "EQUALS", "values": "BR"},
                             {"item": "DISCIPLINE", "operator": "EQUALS", "values": "Economics"},
                             {"item": "PUBLICATION_ID", "operator": "NOT_EQUALS", "values": ["9000731"]}],
    "estrategia": _FILTRO_BASE + [{"operator": "OR", "children": [
        {"item": "PUBLICATION_ID", "operator": "EQUALS", "values": SERIES_ESTRATEGIA},
        {"item": "PRIMARY_ANALYST", "operator": "EQUALS", "values": ESTRATEGISTAS}]}],
    # a leitura guarda estes para o bloco EUA das edições da manhã (leitura.EUA_LIDOS); não passam pelo escopo do Brasil
    "eua": _FILTRO_BASE + [{"item": "PUBLICATION_ID", "operator": "EQUALS", "values": SERIES_EUA}],
}
SETOR_NOS = _FILTRO_BASE + [{"item": "COUNTRY", "operator": "EQUALS", "values": "BR"}]      # tudo do Brasil; filtro em setorial()


def _gql(p: gringas.Portal, query: str, variaveis: dict) -> dict:
    r = p.ctx.request.post(GQL, data=json.dumps({"query": query, "variables": variaveis}),
                           headers={"content-type": "application/json"}, timeout=90000)
    try:
        j = r.json()
    except Exception:
        raise SessaoVencida(f"GraphQL devolveu {r.status} não-JSON")
    if r.status in (401, 403) or not j.get("data"):
        raise SessaoVencida(f"GraphQL {r.status}: {str(j)[:160]}")
    return j["data"]


def _tema(p: gringas.Portal, nos: list, start: int = 1) -> list[dict]:
    """Página (20) da busca fora da empresa, mais recente primeiro."""
    return ((_gql(p, QUERY_TEMA, {"n": nos, "s": start}).get("researchService") or {}).get("research") or {}).get("results") or []


def _series(p: gringas.Portal, ids: list[str]) -> dict:
    """{id da série: nome} — o título de vários relatórios de macro é só "Brazil"; o nome da série diz o que é."""
    if not ids:
        return {}
    rs = ((_gql(p, QUERY_SERIES, {"v": ids}).get("referenceDataService") or {}).get("publications") or {}).get("results") or []
    return {x["id"]: x.get("displayName") or "" for x in rs}


def _tipo(tema: str, titulo: str) -> str:
    """Rótulo que a leitura usa para o escopo (fontes/escopo.MACRO_BR e GERAL): macro/estratégia Brasil entra sempre;
    o que é da região (sem Brasil no título) entra como semanal/estratégia, lido inteiro e aproveitado só o que é Brasil."""
    if tema == "eua":
        return TIPO_EUA
    if tema == "setor":        # setorial sem empresa da cobertura marcada: o escopo sai do título (ver setorial())
        return "Sector"
    brasil = bool(re.search(r"Bra[sz]il|COPOM", titulo, re.I))
    if tema == "macro":
        return "Macroeconomic Research - Brazil" + ("" if brasil else " · LatAm Weekly")
    return "Brazil Equity Strategy" if brasil else "LatAm Equity Strategy"


def _carrega(arq, padrao):
    return json.loads(arq.read_text(encoding="utf-8")) if arq.exists() else padrao


def _grava(arq, obj):
    arq.parent.mkdir(parents=True, exist_ok=True)
    arq.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def _data(s: str) -> str:
    """'Sun Nov 15 21:57:41 UTC 2026' -> '2026-11-15'."""
    m = re.match(r"\w{3} (\w{3}) (\d{1,2}) .* (\d{4})$", s or "")
    return f"{m.group(3)}-{MESES[m.group(1)]:02d}-{int(m.group(2)):02d}" if m else ""


def _quando(s: str) -> tuple[str, str]:
    """'Sun Nov 15 21:57:41 UTC 2026' -> ('2026-11-15', '18:57'): data e hora de publicação em Brasília (12/12/2026)."""
    m = re.match(r"\w{3} (\w{3}) (\d{1,2}) (\d{2}):(\d{2}):(\d{2}) UTC (\d{4})$", s or "")
    if not m:
        return _data(s), ""
    return gringas.brt(datetime(int(m.group(6)), MESES[m.group(1)], int(m.group(2)), int(m.group(3)), int(m.group(4)), int(m.group(5))))


def _artigos(p: gringas.Portal, cid: str, start: int = 1) -> tuple[int, list[dict]] | None:
    """(total, relatórios da página) da empresa `cid` no JPM; None se o código não existe lá."""
    b = dict(QUERY)
    b["variables"] = dict(QUERY["variables"], companyId=[cid], start=start)
    r = p.ctx.request.post(GQL, data=json.dumps(b), headers={"content-type": "application/json"}, timeout=90000)
    try:
        j = r.json()
    except Exception:
        raise SessaoVencida(f"GraphQL devolveu {r.status} não-JSON")
    if r.status in (401, 403) or "data" not in j:
        raise SessaoVencida(f"GraphQL {r.status}: {str(j)[:120]}")
    cs = ((j["data"].get("companyService") or {}).get("companies") or {}).get("results") or []
    if not cs:
        return None
    res = cs[0]["research"]
    return res["count"], res["results"]


def resolver(p: gringas.Portal, forcar: bool = False) -> dict:
    """{ticker da cobertura: código JPM (RIC)} — testa candidatos na API e guarda em jpm_ids.json."""
    ids = {} if forcar else _carrega(IDS, {})
    emp = json.loads((config.RAIZ / "cobertura.json").read_text(encoding="utf-8"))["empresas"]
    for tk, v in emp.items():
        if tk in ids:
            continue
        amb = v.get("ambiente") or []
        if tk in FIXOS:
            cands = FIXOS[tk]
        elif "SEC" in amb:
            cands = [f"{tk}.N", f"{tk}.O", f"{tk}.OQ"]
        else:
            cands = [f"{tk}.SA"]
        ids[tk] = None
        for c in cands:
            if _artigos(p, c):
                ids[tk] = c
                break
        print(f"  {tk:7s} -> {ids[tk] or 'não achado no JPM'}")
    _grava(IDS, ids)
    return ids


def _texto_pdf(dados: bytes) -> tuple[str, int]:
    from pypdf import PdfReader
    rd = PdfReader(io.BytesIO(dados))
    partes = []
    for i, pg in enumerate(rd.pages[:MAX_PAGINAS]):
        try:
            t = pg.extract_text() or ""
        except Exception:
            t = ""
        partes.append(f"[página {i + 1}]\n{t.strip()}")
    texto, n = re.sub(r"\n{3,}", "\n\n", "\n\n".join(partes)), len(rd.pages)
    # 15/12/2026: o pypdf não lê os "packets" do Santander (2027 Outlook de varejo: 119 páginas, 19 mil caracteres;
    # "Impossible to decode XFormObject") e o texto saía marcado como completo com 2% do conteúdo. Texto ralo demais
    # para o número de páginas -> pdftotext (poppler, vem com o Git), que lê esses arquivos inteiros.
    if n >= 3 and len(texto) / min(n, MAX_PAGINAS) < 900:
        alt = _texto_pdftotext(dados)
        if len(alt) > 2 * len(texto):
            texto = alt
    return texto, n


def _texto_pdftotext(dados: bytes) -> str:
    import shutil
    import subprocess
    import tempfile
    from pathlib import Path as _P
    exe = shutil.which("pdftotext") or next((c for c in (r"C:\Program Files\Git\mingw64\bin\pdftotext.exe",
                                                         r"C:\Program Files\Git\usr\bin\pdftotext.exe") if _P(c).exists()), None)
    if not exe:
        return ""
    with tempfile.TemporaryDirectory() as tmp:
        arq = _P(tmp) / "r.pdf"
        arq.write_bytes(dados)
        try:
            r = subprocess.run([exe, "-enc", "UTF-8", "-layout", "-l", str(MAX_PAGINAS), str(arq), "-"],
                               capture_output=True, timeout=240)
        except (OSError, subprocess.SubprocessError):
            return ""
    pags = r.stdout.decode("utf-8", "replace").split("\f")
    partes = [f"[página {i + 1}]\n" + re.sub(r"[ \t]{3,}", "  ", t).strip() for i, t in enumerate(pags) if t.strip()]
    return re.sub(r"\n{3,}", "\n\n", "\n\n".join(partes))


# ---- Rodada de downloads, igual para todas as casas globais (15/12/2026, a partir do que o Santander mostrou) ----
# O Santander parou de responder ao nosso IP depois de 39 PDFs em ~3 min sem pausa, e a exceção de rede do Playwright
# ("socket hang up") matou a coleta e imprimiu os cabeçalhos da requisição (cookie de sessão) no log. Daí, para todas:
# pausa entre documentos, teto por rodada (mais novos primeiro; o resto fica para a seguinte), 3 tentativas por
# download, documento que não baixa é pulado sem derrubar a rodada, e erro sai curto, sem os cabeçalhos.
PAUSA_MS = 2000
TETO_DOCS = 40
PENDENTES: list[str] = []     # ficaram para a próxima rodada (teto ou falha): a rodada não conta como completa (marca_ok)
RETRO: list[str] = []         # [AAAA-MM-DD] quando o coletor roda com --retro-antes (carga do acervo)
SETOR_RX = re.compile("|".join(f"(?:{p})" for p in escopo.SETORES_COB.values()), re.I)
EXCLUI_RX = re.compile(escopo.FORA + "|" + escopo.RENDA_FIXA, re.I)


def _curto(e: BaseException) -> str:
    """Tipo e 1ª linha do erro. A mensagem inteira do Playwright traz o "Call log" com os cabeçalhos (cookie, token)."""
    linhas = str(e).splitlines()
    return f"{type(e).__name__}: {(linhas[0] if linhas else '')[:160]}"


def _rastro(e: BaseException) -> str:
    """Onde o erro aconteceu (arquivo, linha, código), sem a mensagem."""
    return "".join(traceback.format_tb(e.__traceback__)[-4:]).rstrip()


def _pega(p, url: str, **kw):
    """GET com 3 tentativas (espera 4 s e 8 s). O erro final sai curto, sem o log de cabeçalhos."""
    for i in range(3):
        try:
            return p.ctx.request.get(url, **kw)
        except Exception as e:
            if i == 2:
                raise RuntimeError(_curto(e)) from None
            p.page.wait_for_timeout(4000 * (i + 1))


def _fila(docs: dict, indice: dict, quando) -> list[tuple]:
    """Documentos que ainda não estão no índice, do mais novo para o mais antigo (com o teto, sobra o mais velho)."""
    return [(k, d) for k, d in sorted(docs.items(), key=lambda x: quando(x[1]), reverse=True) if k not in indice]


def _teto(n: int, fila: list, novos: list) -> bool:
    """True quando a rodada chegou ao teto: o resto da fila fica para a próxima (o índice deduplica)."""
    if len(novos) + len(PENDENTES) < TETO_DOCS:
        return False
    PENDENTES.extend(str(k) for k, _ in fila[n:])
    print(f"  teto de {TETO_DOCS} documentos por rodada: {len(fila) - n} ficam para a próxima")
    return True


def _falhou(doc_id, e: Exception) -> None:
    PENDENTES.append(str(doc_id))
    print(f"  {doc_id}: não baixou ({e}) — fica para a próxima rodada", file=sys.stderr)


def _retro(reg: dict) -> dict:
    """Carga do acervo (--retro-antes): publicado antes da data entra com retro=true e a leitura pula (leitura.montar)."""
    if RETRO and (reg.get("data") or "") < RETRO[0]:
        reg["retro"] = True
    return reg


def setorial(titulo: str) -> bool:
    """Relatório sem empresa da cobertura marcada pelo portal que mesmo assim é do escopo pelo título: cita empresa coberta
    ou é de setor dela (fontes/escopo.SETORES_COB), e não é de outro país nem de renda fixa."""
    if escopo.cita_cobertura(titulo):
        return True
    return bool(SETOR_RX.search(titulo)) and not EXCLUI_RX.search(titulo)


def _fecha(casa: str, chave: str, marcar: bool = True) -> None:
    """Fim da rodada: só conta como coleta boa (gringas.marca_ok) se nada ficou pendente; senão a próxima rodada abre a
    janela de novo desde a última boa e pega o que faltou."""
    if PENDENTES:
        print(f"{casa}: {len(PENDENTES)} documento(s) ficaram para a próxima rodada")
    elif marcar:
        gringas.marca_ok(chave)


def _erro(casa: str, e: Exception) -> int:
    """Erro inesperado (rede, formato): sai curto, com o lugar do erro e sem os cabeçalhos da requisição."""
    print(f"{casa}: falhou — {_curto(e)}\n{_rastro(e)}", file=sys.stderr)
    return 1


def aviso_sessao(motivo: str) -> None:
    try:                                   # 01/12/2026: registro central de quedas (saúde repete com som às 06:35)
        from fontes import quedas
        quedas.registra("jpm", "JPMorgan", "python probe_gringas.py --login jpm")
    except Exception:
        pass
    est = _carrega(ESTADO, {})
    hoje = date.today().isoformat()
    print(f"sessão do JPM vencida ({motivo}): rode `python probe_gringas.py --login jpm`", file=sys.stderr)
    try:
        from fontes import telegram
        if est.get("aviso_sessao") != hoje and telegram.disponivel():
            telegram.enviar(urgente=True, texto="<b>JPMorgan Research</b> · a sessão do portal venceu. No laptop: "
                            "<code>python probe_gringas.py --login jpm</code> (entre e feche a janela)")
            est["aviso_sessao"] = hoje
            _grava(ESTADO, est)
    except Exception as e:
        print(f"  telegram: {e}", file=sys.stderr)


def coletar(dias: int, forcar_ids: bool = False) -> list[dict]:
    TXT.mkdir(parents=True, exist_ok=True)
    PDFS.mkdir(parents=True, exist_ok=True)
    indice = _carrega(INDICE, {})
    corte = (date.today() - timedelta(days=dias)).isoformat()
    novos = []
    with gringas.Portal("jpm", headless=True) as p:
        p.abre(AQUECE, timeout=60000)
        p.page.wait_for_timeout(4000)
        ids = resolver(p, forcar_ids)
        vistos = {}                                   # id do documento -> tickers da cobertura que o trazem
        docs = {}
        for tk, cid in ids.items():
            if not cid:
                continue
            r = _artigos(p, cid)
            pag, ini = (r[1] if r else []), 1
            while pag:
                for d in pag:
                    dt = _data(d.get("publicationDate", ""))
                    if not dt or dt < corte or d.get("documentType") not in (None, "Document"):
                        continue
                    if tk not in vistos.setdefault(d["id"], []):
                        vistos[d["id"]].append(tk)
                    docs[d["id"]] = d
                # 12/12/2026: só a 1ª página (20) era lida; numa janela larga (casa fora do ar por dias) o resto se perdia.
                # Segue enquanto a página veio cheia e o mais antigo dela ainda está na janela (teto de 5 páginas).
                datas = [x for x in (_data(d.get("publicationDate", "")) for d in pag) if x]
                if len(pag) < 20 or not datas or min(datas) < corte or ini > 80:
                    break
                ini += len(pag)
                r = _artigos(p, cid, ini)
                pag = r[1] if r else []
        # macro Brasil e estratégia Brasil/LatAm, fora da busca por empresa (12/12/2026)
        temas = {}
        for tema, nos in TEMAS.items():
            ini = 1
            while True:
                pag = _tema(p, nos, ini)
                for d in pag:
                    dt = _data(d.get("publicationDate", ""))
                    if not dt or dt < corte or d.get("documentType") not in (None, "Document"):
                        continue
                    docs.setdefault(d["id"], d)
                    temas[d["id"]] = tema
                datas = [x for x in (_data(d.get("publicationDate", "")) for d in pag) if x]
                if len(pag) < 20 or not datas or min(datas) < corte or ini > 80:
                    break
                ini += len(pag)
        # setoriais do Brasil sem empresa da cobertura marcada (15/12/2026): a busca por empresa só traz o que o portal
        # liga ao papel. Medido em 01-15/12/2026 (país = Brasil, 91 relatórios): ficavam de fora, entre outros, o início de
        # cobertura de Movida. Entra o que passa em setorial() pelo título; empresa e setor fora da cobertura continuam fora.
        ini = 1
        while True:
            pag = _tema(p, SETOR_NOS, ini)
            for d in pag:
                dt = _data(d.get("publicationDate", ""))
                if not dt or dt < corte or d.get("documentType") not in (None, "Document") or d["id"] in docs:
                    continue
                if setorial(" - ".join(x for x in (d.get("title"), d.get("subtitle")) if x)):
                    docs[d["id"]] = d
                    temas[d["id"]] = "setor"
            datas = [x for x in (_data(d.get("publicationDate", "")) for d in pag) if x]
            if len(pag) < 20 or not datas or min(datas) < corte or ini > 200:
                break
            ini += len(pag)
        _serie_de = lambda d: next((x["id"] for x in ((d.get("publications") or {}).get("results") or [])), "")
        nomes = _series(p, sorted({_serie_de(docs[i]) for i in temas if i not in indice} - {""}))
        fila = _fila(docs, indice, lambda d: _data(d.get("publicationDate", "")))
        for n, (did, d) in enumerate(fila):
            if _teto(n, fila, novos):
                break
            p.page.wait_for_timeout(PAUSA_MS)
            try:
                r = _pega(p, PDF_URL.format(id=did), timeout=120000)
                dados = r.body()
            except RuntimeError as e:
                _falhou(did, e)
                continue
            if dados[:4] != b"%PDF":
                if r.status in (401, 403) or b"login" in dados[:3000].lower():
                    raise SessaoVencida(f"PDF {did}: {r.status}")
                print(f"  {did}: sem PDF ({r.status}, {len(dados)} bytes) — pulado", file=sys.stderr)
                continue
            texto, npag = _texto_pdf(dados)
            (PDFS / f"{did}.pdf").write_bytes(dados)
            (TXT / f"{did}.txt").write_text("FONTE: PDF completo\n\n" + texto, encoding="utf-8")
            an = ((d.get("analysts") or {}).get("results") or [])
            prim = next((a for a in an if a.get("primary")), an[0] if an else {})
            mr = RATING.search(texto[:2500])
            titulo = " - ".join(x for x in (d.get("title"), d.get("subtitle")) if x)
            tema, serie = temas.get(did), nomes.get(_serie_de(d), "")
            if tema and serie and not d.get("subtitle"):           # "Brazil" sozinho -> "Data Watch - Brazil"
                titulo = serie if (d.get("title") or "").lower() in serie.lower() else f"{serie} - {titulo}"
            data_pub, hora_pub = _quando(d.get("publicationDate", ""))
            reg = {"id": did, "casa": "JPMorgan", "titulo": titulo[:200], "empresa": d.get("title") or "",
                   "analista": prim.get("displayName", ""), "rating": mr.group(1) if mr else "",
                   "data": data_pub, "hora": hora_pub, "paginas": npag, "chars": len(texto),
                   "coletado": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "arquivo": f"{did}.pdf",
                   "sha1": hashlib.sha1(dados).hexdigest()[:16], "cobertura_jpm": vistos.get(did, []),
                   "sinopse": (d.get("synopsis") or "")[:400], "fonte_url": PDF_URL.format(id=did)}
            if tema:
                reg.update({"tema": tema, "tipo": _tipo(tema, titulo), "serie": serie})
            indice[did] = _retro(reg)
            _grava(INDICE, indice)                     # grava a cada um: se cair no meio, não perde o que já veio
            novos.append(reg)
            print(f"  + {reg['data']} [{', '.join(reg['cobertura_jpm']) or tema or ''}] {titulo[:80]} · {npag}p")
    return novos


def _numero(txt: str | None) -> float | None:
    """'55,845' -> 55845.0; '16.4%' -> 16.4; '1.80' -> 1.8; '(3.2)' -> -3.2; '-', 'NA', 'NM' -> None."""
    if txt is None:
        return None
    s = str(txt).strip().replace(",", "").replace("%", "").replace("x", "")
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    try:
        v = float(s)
    except ValueError:
        return None
    return -v if neg else v


def foto_estimativas(p: gringas.Portal, ids: dict) -> dict:
    """{ticker: {...}} com a tabela de estimativas + rating/alvo do JPM de cada empresa da cobertura."""
    out = {}
    for tk, cid in ids.items():
        if not cid:
            continue
        reg = {"jpm_id": cid}
        r = p.ctx.request.get(f"{BASE}/research/company/{cid}/equity-estimates", timeout=60000)
        try:
            e = r.json()["data"]
        except Exception:
            if r.status in (401, 403):
                raise SessaoVencida(f"estimativas {cid}: {r.status}")
            e = {}
        reg["nome"] = e.get("name")
        reg["linhas"] = {row["displayName"].strip(): {k: v.get("displayValue") for k, v in (row.get("dataItems") or {}).items()}
                         for row in (e.get("equityEstimates") or [])}
        b = dict(QUERY_EMPRESA)
        b["variables"] = dict(QUERY_EMPRESA["variables"], ticker=cid)
        try:
            co = p.ctx.request.post(GQL, data=json.dumps(b), headers={"content-type": "application/json"}, timeout=90000).json()
            co = (co["data"]["companyService"]["companies"]["results"] or [{}])[0]
        except Exception:
            co = {}
        alvo = co.get("targetPrice") or {}
        cov = ((co.get("coverage") or {}).get("results") or [{}])[0]
        up = cov.get("priceTargetUpside") if alvo.get("value") else None    # sem alvo (ex.: NOT_RATED) o JPM manda −100%
        reg.update({"rating": co.get("equityRating"), "preco_alvo": alvo.get("value"), "preco_alvo_texto": alvo.get("formattedValue"),
                    "preco_alvo_data": (alvo.get("formattedDate") or "")[:10], "preco_alvo_prazo": (cov.get("priceTargetEndDate") or "")[:10],
                    "upside": up, "preco_implicito": (alvo["value"] / (1 + up)) if alvo.get("value") and up not in (None, -1) else None,
                    "analistas": [a.get("displayName") for a in (co.get("coveringAnalysts") or [])]})
        out[tk] = reg
        print(f"  {tk:7s} {reg['rating'] or '-':11s} alvo {reg['preco_alvo_texto'] or '-':>10s}  {len(reg['linhas'])} linhas", flush=True)
    return out


def grava_estimativas(foto: dict) -> Path:
    import csv
    hoje = date.today().isoformat()
    ESTIM_DIR.mkdir(parents=True, exist_ok=True)
    arq = ESTIM_DIR / f"{hoje}.json"
    _grava(arq, {"data": hoje, "fonte": "J.P. Morgan Markets (equity-estimates + fullCompanyDetailsQuery)", "empresas": foto})
    novo = not ESTIM_CSV.exists()
    with ESTIM_CSV.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if novo:
            w.writerow(["data_coleta", "ticker", "jpm_id", "linha", "ano_fiscal", "valor", "texto"])
        for tk, reg in foto.items():
            for campo in ("rating", "preco_alvo", "upside", "preco_implicito", "preco_alvo_prazo"):
                v = reg.get(campo)
                w.writerow([hoje, tk, reg["jpm_id"], campo, "", v if isinstance(v, (int, float)) else "", "" if isinstance(v, (int, float)) else (v or "")])
            for linha, anos in reg["linhas"].items():
                for ano, txt in anos.items():
                    v = _numero(txt)
                    w.writerow([hoje, tk, reg["jpm_id"], linha, ano, "" if v is None else repr(v), txt or ""])
    return arq


def precisa_foto() -> bool:
    """Sem foto na semana ISO corrente?"""
    if not ESTIM_DIR.exists():
        return True
    semana = date.today().isocalendar()[:2]
    return not any(date.fromisoformat(a.stem).isocalendar()[:2] == semana for a in ESTIM_DIR.glob("*.json"))


def estimativas(forcar: bool = False) -> Path | None:
    if not (forcar or precisa_foto()):
        return None
    with gringas.Portal("jpm", headless=True) as p:
        p.abre(AQUECE, timeout=60000)
        p.page.wait_for_timeout(3000)
        foto = foto_estimativas(p, resolver(p))
    return grava_estimativas(foto)


def inscrever() -> dict:
    """Inscreve o usuário (alerta de research do JPM) em cada empresa da cobertura: abre a página da empresa e aciona o
    1º botão SUBSCRIBE (o da empresa). Já inscrita: não mexe. Pedido dele em 26/11/2026. O coletor não depende disso."""
    out = {}
    JS = r"els=>els.filter(e=>/subscri/i.test(e.innerText)).map(e=>e.innerText.trim().replace(/\s+/g,' '))"
    with gringas.Portal("jpm", headless=True) as p:
        p.abre(AQUECE, timeout=60000)
        p.page.wait_for_timeout(3000)
        ids = resolver(p)
        for tk, cid in ids.items():
            if not cid:
                out[tk] = "sem código no JPM"
                continue
            try:
                p.page.goto(f"{BASE}/jpmm/research.browse.company?companyId={cid}", timeout=60000, wait_until="domcontentloaded")
                fr = None
                for _ in range(20):
                    p.page.wait_for_timeout(1000)
                    fr = next((f for f in p.page.frames if "company-page.html" in f.url), None)
                    if fr and fr.eval_on_selector_all("button", JS):
                        break
                bts = fr.eval_on_selector_all("button", JS) if fr else []
                if not bts:
                    out[tk] = "página sem botão de inscrição"
                elif "SUBSCRIBED" in bts[0].upper():
                    out[tk] = "já inscrito"
                else:
                    fr.locator("button:has-text('SUBSCRIBE')").first.dispatch_event("click")
                    p.page.wait_for_timeout(4000)
                    depois = fr.eval_on_selector_all("button", JS)
                    out[tk] = "inscrito" if depois and "SUBSCRIBED" in depois[0].upper() else f"não confirmou ({depois[:1]})"
            except Exception as e:
                out[tk] = f"erro: {str(e)[:80]}"
            print(f"  {tk:7s} {cid or '':10s} {out[tk]}", flush=True)
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Coletor de research do J.P. Morgan Markets (headless).")
    ap.add_argument("--dias", type=int, default=3, help="janela de publicação (padrão 3 dias)")
    ap.add_argument("--resolver", action="store_true", help="refaz o mapa ticker -> código JPM")
    ap.add_argument("--inscrever", action="store_true", help="inscreve nos alertas do JPM todas as empresas da cobertura")
    ap.add_argument("--estimativas", action="store_true", help="grava a foto de valuation agora (sem coletar relatórios)")
    ap.add_argument("--retro-antes", default="", metavar="AAAA-MM-DD",
                    help="carga do acervo: relatório publicado antes desta data entra com retro=true (não vai para a leitura)")
    a = ap.parse_args()
    if a.retro_antes:
        RETRO.append(a.retro_antes)
    if a.inscrever:
        r = inscrever()
        print(f"JPMorgan: {sum(v == 'inscrito' for v in r.values())} inscritas agora, "
              f"{sum(v == 'já inscrito' for v in r.values())} já estavam, {len(r)} na cobertura")
        return 0
    try:
        if not a.estimativas:
            dias = a.dias if a.retro_antes else gringas.janela("jpm", a.dias)   # mais dias após casa fora do ar (12/12/2026)
            novos = coletar(dias, a.resolver)
            _fecha("JPMorgan", "jpm", marcar=not a.retro_antes)
            print(f"JPMorgan: {len(novos)} relatório(s) novo(s) em {dias} dia(s)")
        arq = estimativas(forcar=a.estimativas)
        if arq:
            print(f"JPMorgan: foto de valuation gravada em {arq}")
    except SessaoVencida as e:
        aviso_sessao(str(e))
        return 3
    except Exception as e:
        return _erro("JPMorgan", e)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
