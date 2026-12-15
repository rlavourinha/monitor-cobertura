"""Coletor de research do Goldman Sachs (Marquee). Sessão: `python probe_gringas.py --login goldman` (entre, abra uma
empresa e feche a janela). O portal informa ~90 dias de validade (v1/token/status: expiresOn).

O Marquee derruba o Chrome headless (ERR_HTTP2_PROTOCOL_ERROR): o coletor abre o Chrome com janela FORA DA TELA.

Para cada empresa do cobertura.json (código de research = GUID, em btg-research/globais/gs_ids.json):
  - relatórios recentes (advanced-search com o token de /research/session-exchange) -> PDF COMPLETO (downloadPath)
    -> texto em btg-research/globais/txt + indice.json (casa "Goldman Sachs");  PDF em Claude/research-pdfs/gs/
  - modelos (/research/services/equity/models): cada versão nova em Claude/research-pdfs/gs/modelos/ (histórico)

    python gs_relatorios.py                # últimos 3 dias
    python gs_relatorios.py --dias 10
    python gs_relatorios.py --modelos-base # último modelo de cada empresa (carga inicial)
    python gs_relatorios.py --resolver     # refaz o mapa ticker -> GUID varrendo 12 meses de relatórios (lento)
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import sys
import urllib.parse
from datetime import date, datetime, timedelta, timezone

import config
from fontes import gringas
from jpm_relatorios import (ESPELHO, INDICE, PAUSA_MS, RETRO, TXT, SessaoVencida, _carrega, _erro, _falhou, _fecha, _fila,
                            _grava, _pega, _retro, _teto, _texto_pdf, _tipo, setorial)

M = "https://marquee.gs.com"
AQUECE = M + "/content/companies/7e32f54e-de00-11d5-9be0-f05e055bbe70.html"     # página da Verizon
IDS, ESTADO = ESPELHO / "gs_ids.json", ESPELHO / "gs_estado.json"
PDFS = config.RAIZ.parent / "research-pdfs" / "gs"
MODELOS = PDFS / "modelos"
ALIAS = {"ITUB4": ["ITUB"], "BBDC4": ["BBD"], "VIVT3": ["VIV"], "TIMS3": ["TIMB"], "SANB11": ["BSBR"],
         "TIT": ["TLIT.MI", "TIT.MI"], "TEF": ["TEF.MC", "TEF"]}
RATING = re.compile(r"\b(Buy|Neutral|Sell|Not Rated)\b")
# 15/12/2026: a busca era só pelo papel PRINCIPAL (id_companies_primary). Medido em 01-15/12/2026 no feed do portal: ficavam
# de fora os setoriais que só citam a cobertura (Brazil Healthcare: ANS Chartbook, ocupação hospitalar) e todo o macro
# Brasil (15 relatórios em 14 dias: Copom, IPCA, PIB, expectativas). Agora: por empresa com id_companies (principal ou
# citada) e uma passada pelo país (id_countries = Brasil) de onde entram macro (disciplina Economics Research com Brasil
# como país principal) e setorial dentro do escopo pelo título (jpm_relatorios.setorial).
BRASIL = "366074f8-c18b-11d5-8ba1-d5767450fa6b"      # GUID do país no Marquee


def _token(p) -> dict:
    r = p.ctx.request.get(M + "/research/session-exchange", timeout=60000)
    try:
        return {"authorization": "Bearer " + r.json()["access_token"], "accept": "application/json, text/plain, */*"}
    except Exception:
        raise SessaoVencida(f"session-exchange {r.status}")


def _busca(p, H, inicio: date, fim: date, guid: str | None = None, page: int = 1, size: int = 50,
           faceta: str = "id_companies_primary") -> list[dict]:
    q = {"language": '["en"]', "filter": f"(publicationDateTime IN [{inicio:%Y-%m-%d}T00:00:00,{fim:%Y-%m-%d}T00:00:00])",
         "page": str(page), "size": str(size), "sort": "time"}
    if guid:
        q["facetIds"] = f'({faceta} CTS_ALL ["{guid}"])'
    r = p.ctx.request.get(M + "/research/search/reports/advanced-search?" + urllib.parse.urlencode(q), headers=H, timeout=120000)
    try:
        return r.json().get("documents") or []
    except Exception:
        raise SessaoVencida(f"advanced-search {r.status}")


def _abre(p):
    # 30/11/2026: com a máquina carregada o redirecionamento do login (que entra sozinho) passava de 5 s e o coletor
    # declarava sessão vencida à toa. Espera até ~60 s, com uma recarga no meio, antes de desistir.
    p.abre(AQUECE)
    for i in range(30):
        p.page.wait_for_timeout(2000)
        if "login" not in p.page.url and "idfs" not in p.page.url:
            return
        if i == 14:
            p.abre(AQUECE)
    raise SessaoVencida("Marquee redirecionou para o login")


def resolver(p, H) -> dict:
    """ticker -> GUID: varre 12 meses de relatórios e casa primaryCompanies com primaryCompanyTickers."""
    emp = json.loads((config.RAIZ / "cobertura.json").read_text(encoding="utf-8"))["empresas"]
    mapa = collections.defaultdict(collections.Counter)
    hoje = date.today() + timedelta(days=1)
    for k in range(3):
        a, b = hoje - timedelta(days=122 * (k + 1)), hoje - timedelta(days=122 * k)
        for pg in range(1, 10):
            docs = _busca(p, H, a, b, page=pg, size=999)
            for d in docs:
                pc, pt = d.get("primaryCompanies") or [], d.get("primaryCompanyTickers") or []
                pares = zip(pc, pt) if len(pc) == len(pt) else ([(pc[0], t) for t in pt] if len(pc) == 1 else [])
                for g, t in pares:
                    mapa[t][g] += 1
            if len(docs) < 999:
                break
    ids = {}
    for tk in emp:
        cands = [tk, tk + ".SA"] + ALIAS.get(tk, [])
        ids[tk] = next((mapa[c].most_common(1)[0][0] for c in cands if c in mapa), None)
        print(f"  {tk:7s} -> {ids[tk] or 'não achado no GS'}")
    _grava(IDS, ids)
    return ids


def _baixa_modelo(p, link: str) -> tuple[bytes, str] | None:
    r = p.ctx.request.get(M + link + "?ar=true", timeout=180000)
    b = r.body()
    if b[:2] == b"PK" or b[:4] == b"\xd0\xcf\x11\xe0":
        nome = re.search(r'filename="?([^";]+)', r.headers.get("content-disposition", ""))
        return b, (nome.group(1) if nome else "model.xlsx")
    try:                                               # o portal às vezes só entrega pelo fluxo de download do navegador
        with p.page.expect_download(timeout=120000) as dl:
            try:
                p.page.goto(M + link)
            except Exception:
                pass
        d = dl.value
        return open(d.path(), "rb").read(), d.suggested_filename
    except Exception:
        return None


def _modelos(p, tk: str, guid: str, vistos: set, so_ultimo: bool, desde: date | None = None) -> list[str]:
    out = []
    try:
        ms = p.ctx.request.get(f"{M}/research/services/equity/models?companyguid={guid}", timeout=60000).json().get("models") or []
    except Exception:
        return out
    for m in (ms[:1] if so_ultimo else ms):
        if m["id"] in vistos:
            continue
        dm = re.search(r"/models/(\d{4})/(\d{2})/(\d{2})/", m["link"])
        if desde and dm and date(*map(int, dm.groups())) < desde:      # coleta diária: só modelo novo, não o histórico
            continue
        res = _baixa_modelo(p, m["link"])
        if not res:
            print(f"  modelo {tk} {m.get('formattedDate')}: sem arquivo", file=sys.stderr)
            continue
        b, nome = res
        data = re.search(r"/models/(\d{4})/(\d{2})/(\d{2})/", m["link"])
        dt = "-".join(data.groups()) if data else date.today().isoformat()
        arq = MODELOS / f"{tk}_{dt}_{m['id'][:8]}_{nome}"
        arq.write_bytes(b)
        vistos.add(m["id"])
        out.append(arq.name)
        print(f"  modelo {dt} {arq.name} ({len(b) // 1024} KB)")
    return out


def coletar(dias: int, so_modelos_base: bool = False, refazer_ids: bool = False) -> tuple[list[dict], list[str]]:
    for d in (TXT, PDFS, MODELOS):
        d.mkdir(parents=True, exist_ok=True)
    indice, est = _carrega(INDICE, {}), _carrega(ESTADO, {})
    vistos = set(est.get("modelos", []))
    novos, mods = [], []
    with gringas.Portal("goldman", headless="fora") as p:
        _abre(p)
        H = _token(p)
        ids = {} if refazer_ids else _carrega(IDS, {})
        # 12/12/2026: papel novo no cobertura.json nunca entrava na lista (RADL3 ficou fora desde a inclusão): a lista só
        # era montada quando o arquivo não existia. Refaz sempre que faltar algum papel da cobertura.
        cobertura = json.loads((config.RAIZ / "cobertura.json").read_text(encoding="utf-8"))["empresas"]
        if not ids or any(tk not in ids for tk in cobertura):
            ids = resolver(p, H)
        if so_modelos_base:
            for tk, g in ids.items():
                if g:
                    mods += _modelos(p, tk, g, vistos, so_ultimo=True)
        else:
            fim, ini = date.today() + timedelta(days=1), date.today() - timedelta(days=dias)
            docs, quem = {}, {}
            for tk, g in ids.items():
                if not g:
                    continue
                for d in _busca(p, H, ini, fim, g, faceta="id_companies"):       # papel principal ou citado
                    docs[d["id"]] = d
                    quem.setdefault(d["id"], []).append(tk)
                mods += _modelos(p, tk, g, vistos, so_ultimo=False, desde=ini)
            # macro Brasil e setoriais do Brasil sem empresa da cobertura marcada (15/12/2026)
            temas = {}
            for pg in range(1, 16):
                pag = _busca(p, H, ini, fim, BRASIL, page=pg, size=200, faceta="id_countries")
                for d in pag:
                    if d["id"] in docs:
                        continue
                    titulo = d.get("distributionHeadline") or d.get("title") or ""
                    tags = d.get("aemTags") or []
                    if ("Economics Research" in (d.get("disciplines") or [])
                            and any(t.startswith(f"research:countries/{BRASIL}/") for t in tags)):
                        docs[d["id"]], temas[d["id"]] = d, "macro"
                    elif setorial(titulo):
                        docs[d["id"]], temas[d["id"]] = d, "setor"
                if len(pag) < 200:
                    break
                p.page.wait_for_timeout(1500)
            docs = {k: d for k, d in docs.items() if str(d.get("downloadPath", "")).endswith(".pdf")}
            fila = _fila(docs, indice, lambda d: d.get("publicationDateTime") or 0)
            for n, (did, d) in enumerate(fila):
                if _teto(n, fila, novos):
                    break
                p.page.wait_for_timeout(PAUSA_MS)
                try:
                    r = _pega(p, M + d["downloadPath"], timeout=180000)
                    dados = r.body()
                except RuntimeError as e:
                    _falhou(did, e)
                    continue
                if dados[:4] != b"%PDF":
                    if r.status in (401, 403):             # como no JPM: sem isto, sessão caída no meio passava por "sem PDF"
                        raise SessaoVencida(f"PDF {did}: {r.status}")
                    print(f"  {did}: sem PDF ({r.status}) — {(d.get('distributionHeadline') or '')[:60]}", file=sys.stderr)
                    continue
                texto, npag = _texto_pdf(dados)
                (PDFS / f"{did}.pdf").write_bytes(dados)
                (TXT / f"{did}.txt").write_text("FONTE: PDF completo\n\n" + texto, encoding="utf-8")
                ts = d.get("publicationDateTime")
                data_pub, hora_pub = gringas.brt(ts) if ts else ("", "")      # Brasília, não UTC (12/12/2026)
                mr = RATING.search(texto[:2500])
                reg = {"id": did, "casa": "Goldman Sachs", "titulo": (d.get("distributionHeadline") or d.get("title") or "")[:200],
                       "empresa": ", ".join(d.get("primaryCompanyTickers") or [])[:80],
                       "analista": ", ".join((d.get("authors") or [])[:2]), "rating": mr.group(1) if mr else "",
                       "data": data_pub, "hora": hora_pub, "paginas": npag, "chars": len(texto),
                       "coletado": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "arquivo": f"{did}.pdf",
                       "sha1": hashlib.sha1(dados).hexdigest()[:16], "cobertura_gs": quem.get(did, []),
                       "sinopse": re.sub(r"<[^>]+>|\s+", " ", d.get("synopsis") or "")[:400], "fonte_url": M + (d.get("path") or "")}
                if did in temas:
                    reg.update({"tema": temas[did], "tipo": _tipo(temas[did], reg["titulo"])})
                indice[did] = _retro(reg)
                _grava(INDICE, indice)
                novos.append(reg)
                print(f"  + {data_pub} {hora_pub} [{', '.join(reg['cobertura_gs']) or temas.get(did, '')}] {reg['titulo'][:80]} · {npag}p"
                      f"{' · retro' if reg.get('retro') else ''}")
    est["modelos"] = sorted(vistos)
    _grava(ESTADO, est)
    return novos, mods


def aviso_sessao(motivo: str) -> None:
    try:                                   # 01/12/2026: registro central de quedas (saúde repete com som às 06:35)
        from fontes import quedas
        quedas.registra("goldman", "Goldman Sachs", "python probe_gringas.py --login goldman")
    except Exception:
        pass
    est = _carrega(ESTADO, {})
    hoje = date.today().isoformat()
    print(f"sessão do Goldman vencida ({motivo}): rode `python probe_gringas.py --login goldman`", file=sys.stderr)
    try:
        from fontes import telegram
        if est.get("aviso_sessao") != hoje and telegram.disponivel():
            telegram.enviar(urgente=True, texto="<b>Goldman Sachs Research</b> · a sessão do Marquee venceu. No laptop: "
                            "<code>python probe_gringas.py --login goldman</code> (entre, abra uma empresa e feche a janela)")
            est["aviso_sessao"] = hoje
            _grava(ESTADO, est)
    except Exception as e:
        print(f"  telegram: {e}", file=sys.stderr)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Coletor de research do Goldman Sachs Marquee.")
    ap.add_argument("--dias", type=int, default=3)
    ap.add_argument("--modelos-base", action="store_true")
    ap.add_argument("--resolver", action="store_true")
    ap.add_argument("--retro-antes", default="", metavar="AAAA-MM-DD",
                    help="carga do acervo: relatório publicado antes desta data entra com retro=true (não vai para a leitura)")
    a = ap.parse_args()
    if a.retro_antes:
        RETRO.append(a.retro_antes)
    try:
        fixo = a.modelos_base or a.retro_antes
        dias = a.dias if fixo else gringas.janela("goldman", a.dias)   # mais dias após casa fora do ar (12/12/2026)
        novos, mods = coletar(dias, a.modelos_base, a.resolver)
        _fecha("Goldman Sachs", "goldman", marcar=not fixo)
    except SessaoVencida as e:
        aviso_sessao(str(e))
        return 3
    except Exception as e:
        return _erro("Goldman Sachs", e)
    print(f"Goldman Sachs: {len(novos)} relatório(s) e {len(mods)} modelo(s) novo(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
