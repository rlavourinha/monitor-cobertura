"""Coletor de research do UBS (UBS Neo; inclui o research do UBS BB), sem janela. Sessão: `python probe_gringas.py
--login ubs` (entre, abra uma empresa e feche). Cookies de sessão gravados no login e reinjetados pelo Portal.

Para cada empresa do cobertura.json com cobertura no UBS (RIC em btg-research/globais/ubs_ids.json; BB não é coberto
desde 2019 por causa da sociedade UBS BB, Telecom Italia parou em 2021):
  - relatórios recentes (POST /api/search/v2/research-stream-advanced, primaryIssuerRicCode) -> PDF COMPLETO
    (/api/super-grid-provider-research/v1/document/<id>.pdf) -> texto em btg-research/globais (casa "UBS")
  - modelos ("<RIC> Company Model <data>", ZIP com o Excel): cada versão nova em Claude/research-pdfs/ubs/modelos/

    python ubs_relatorios.py                # últimos 3 dias
    python ubs_relatorios.py --dias 10
    python ubs_relatorios.py --modelos-base # último modelo de cada empresa (carga inicial)
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import sys
import zipfile
from contextlib import contextmanager
from datetime import date, datetime, timedelta

import config
from fontes import gringas
from jpm_relatorios import (ESPELHO, INDICE, PAUSA_MS, RETRO, TXT, SessaoVencida, _carrega, _erro, _falhou, _fecha, _fila,
                            _grava, _pega, _retro, _teto, _texto_pdf, _tipo, setorial)

N = "https://neo.ubs.com"
BUSCA = N + "/api/search/v2/research-stream-advanced?q=*&limit={lim}&offset=0"
DOC = N + "/api/super-grid-provider-research/v1/document/{arq}"
AQUECE = N + "/feed/stream/company/VZ.N/latest/company-research"
H = {"content-type": "application/json", "accept": "application/json",
     "x-client-component-id": "FedPCC_pcc-client-content-feed", "x-original-client-component-id": "FedPCC_pcc-client-content-feed"}
IDS, ESTADO = ESPELHO / "ubs_ids.json", ESPELHO / "ubs_estado.json"
PDFS = config.RAIZ.parent / "research-pdfs" / "ubs"
MODELOS = PDFS / "modelos"
RATING = re.compile(r"\((Buy|Neutral|Sell|Not Rated)\)")


def _busca(p, ric: str, lim: int = 25, so_modelo: bool = False, citado: bool = False, filtros: dict | None = None) -> list[dict]:
    """citado=True (12/12/2026): tudo o que MARCA o papel, não só o relatório da empresa. A busca só "de empresa" deixava
    de fora os setoriais e diários do UBS (Brazilian Banks, Retail Daily, Financial Espresso), que as outras casas trazem."""
    filtros = dict(filtros) if filtros else {"ric": [ric]} if citado else {"focus": ["company"], "primaryIssuerRicCode": [ric]}
    if so_modelo:
        filtros["fileType"] = ["ZIP"]
    corpo = {"filters": {"andFilters": filtros}, "notFilters": {"researchTypeCode": ["PT.PACKAGE"]}}
    r = p.ctx.request.post(BUSCA.format(lim=lim), data=json.dumps(corpo), headers=H, timeout=90000)
    try:
        j = r.json()
    except Exception:
        raise SessaoVencida(f"busca UBS {r.status} não-JSON")
    if "categories" not in j:
        raise SessaoVencida(f"busca UBS sem resultados ({str(j)[:80]})")
    return (j["categories"].get("research") or {}).get("results") or []


def _tema_brasil(d: dict) -> str | None:
    """Tema de um resultado da busca por país (countryCode = BR) que não marca papel da cobertura (15/12/2026). Medido em
    26/11-15/12/2026 (200 resultados): o UBS não tinha NENHUM macro Brasil no acervo (10 no período: Copom, IPCA, IBC-Br,
    fiscal, PIB), nem a estratégia de ações do Brasil, e perdia o diário setorial nos dias em que ele não marcava um papel
    coberto (TMT Daily, Latam Healthcare Daily Pulse)."""
    t = d.get("distributionTitle") or d.get("title") or ""
    area, so_brasil = d.get("businessArea"), d.get("country") == "Brazil"
    if area == "Economics":          # o comentário de outro país (Colombia CPI...) também vem marcado com Brasil: fica fora
        return "macro" if so_brasil or re.search(r"Bra[sz]il|Week Ahead", t, re.I) else None
    if area == "Equity Strategy":
        return "estrategia" if so_brasil else None
    if area == "Stock" and setorial(t):
        return "setor"
    return None


def _arquivo(d: dict) -> str:
    ext = (d.get("neoUrlPath") or "").rsplit(".", 1)[-1].lower() or "pdf"
    return f"{d['wireId']}.{ext}"


def _modelo(p, ric: str, d: dict, vistos: set) -> str | None:
    # 12/12/2026: o UBS mantém UM documento de modelo por empresa (mesmo wireId) e troca o arquivo a cada revisão.
    # Marcar só o wireId como visto fazia toda revisão posterior ser pulada (Verizon: parado em 27/10, revisto em 11/12).
    # Visto = esta versão (wireId + data); as marcas antigas, só com o wireId, valem se o arquivo daquela data existe.
    chave = f"{d['wireId']}@{(d.get('pubDate') or '')[:10]}"
    if chave in vistos or any(MODELOS.glob(f"{ric}_{chave.split('@')[1]}_{d['wireId']}*")):
        vistos.add(chave)
        return None
    b = p.ctx.request.get(DOC.format(arq=_arquivo(d)), timeout=180000).body()
    if b[:2] != b"PK":
        print(f"  modelo {ric} {d.get('pubDate', '')[:10]}: sem arquivo", file=sys.stderr)
        return None
    dt = (d.get("pubDate") or "")[:10]
    try:                                               # o ZIP traz o Excel: guarda o Excel (abre direto)
        z = zipfile.ZipFile(io.BytesIO(b))
        nome = next(n for n in z.namelist() if n.lower().endswith((".xlsx", ".xlsm", ".xls")))
        arq = MODELOS / f"{ric}_{dt}_{d['wireId']}_{nome.rsplit('/', 1)[-1]}"
        arq.write_bytes(z.read(nome))
    except Exception:
        arq = MODELOS / f"{ric}_{dt}_{d['wireId']}.zip"
        arq.write_bytes(b)
    vistos.add(chave)
    print(f"  modelo {dt} {arq.name} ({arq.stat().st_size // 1024} KB)")
    return arq.name


def _no_login(p) -> bool:
    return "login" in p.page.url or "idp" in p.page.url


def entra_neo(p) -> bool:
    """Abre o Neo; se cair no login, tenta renovar sem senha. A sessão da página expira (~12 h), mas o login de fundo
    (servidor de identidade) segue válido: numa janela de verdade o login redireciona sozinho; sem janela às vezes
    para na tela e precisa do "Continue". Espera até 40 s o redirecionamento automático."""
    p.abre(AQUECE)
    p.page.wait_for_timeout(4000)
    if not _no_login(p):
        return True
    try:
        p.page.get_by_text("Continue", exact=True).first.click(timeout=8000)
    except Exception:
        pass
    for _ in range(20):
        p.page.wait_for_timeout(2000)
        if not _no_login(p):
            break
    if _no_login(p):
        return False
    p.abre(AQUECE)
    p.page.wait_for_timeout(4000)
    return not _no_login(p)


@contextmanager
def abre_portal():
    """Portal do UBS já dentro do Neo: primeiro sem janela; se não renovar, janela fora da tela (redireciona como
    um navegador normal). Levanta SessaoVencida se nenhum dos dois entrar."""
    for modo in (True, "fora"):
        p = gringas.Portal("ubs", headless=modo).__enter__()
        if not entra_neo(p):
            p.__exit__(RuntimeError, None, None)                 # não grava cookies de uma tentativa que falhou
            continue
        try:
            yield p
        except BaseException as e:
            p.__exit__(type(e), e, None)
            raise
        p.__exit__(None, None, None)                             # sucesso: grava os cookies renovados
        return
    raise SessaoVencida("UBS Neo redirecionou para o login")


def coletar(dias: int, modelos_base: bool = False) -> tuple[list[dict], list[str]]:
    for d in (TXT, PDFS, MODELOS):
        d.mkdir(parents=True, exist_ok=True)
    indice, est = _carrega(INDICE, {}), _carrega(ESTADO, {})
    vistos = set(est.get("modelos", []))
    ids = _carrega(IDS, {})
    corte = (date.today() - timedelta(days=dias)).isoformat()
    novos, mods = [], []
    with abre_portal() as p:
        # 12/12/2026: a lista de RICs era feita à mão e papel novo no cobertura.json ficava fora sem aviso (RADL3). Papel da
        # B3 que falte é testado como <ticker>.SA; sem resultado (ou papel de fora) fica marcado sem cobertura (None).
        for tk in json.loads((config.RAIZ / "cobertura.json").read_text(encoding="utf-8"))["empresas"]:
            if tk in ids:
                continue
            ric = tk + ".SA" if tk[-1].isdigit() else None
            try:
                ids[tk] = ric if ric and _busca(p, ric, 1) else None
            except SessaoVencida:
                ids[tk] = None
            print(f"  papel novo na cobertura: {tk} -> {ids[tk] or 'sem cobertura achada no UBS (conferir à mão)'}", file=sys.stderr)
            _grava(IDS, ids)
        docs, quem = {}, {}
        for tk, ric in ids.items():
            if not ric:
                continue
            if modelos_base:
                ms = _busca(p, ric, 1, so_modelo=True)
                if ms and (ms[0].get("pubDate") or "") >= str(date.today().year - 1):
                    m = _modelo(p, ric, ms[0], vistos)
                    mods += [m] if m else []
                continue
            for d in _busca(p, ric):
                if (d.get("pubDate") or "")[:10] < corte:
                    continue
                if (d.get("fileType") or "").upper() == "ZIP" or "Company Model" in (d.get("title") or ""):
                    m = _modelo(p, ric, d, vistos)
                    mods += [m] if m else []
                    continue
                docs[d["wireId"]] = d
                quem.setdefault(d["wireId"], []).append(tk)
            for d in _busca(p, ric, 40 if dias <= 7 else 100, citado=True):      # setoriais e diários que citam o papel
                if (d.get("pubDate") or "")[:10] < corte:
                    continue
                if (d.get("fileType") or "").upper() == "ZIP" or "Company Model" in (d.get("title") or ""):
                    continue                                   # modelo só pela busca da empresa (não baixar o de outro papel)
                docs[d["wireId"]] = d
                if tk not in quem.setdefault(d["wireId"], []):
                    quem[d["wireId"]].append(tk)
        # macro Brasil, estratégia Brasil e setoriais sem papel da cobertura marcado (15/12/2026; ver _tema_brasil)
        temas = {}
        if not modelos_base:
            for d in _busca(p, "", 60 if dias <= 7 else 200, filtros={"countryCode": ["BR"]}):
                if (d.get("pubDate") or "")[:10] < corte or d["wireId"] in docs:
                    continue
                if (d.get("fileType") or "").upper() == "ZIP" or "Company Model" in (d.get("title") or ""):
                    continue
                tema = _tema_brasil(d)
                if tema:
                    docs[d["wireId"]], temas[d["wireId"]] = d, tema
        docs = {k: d for k, d in docs.items() if _arquivo(d).endswith(".pdf")}
        fila = _fila(docs, indice, lambda d: d.get("pubDate") or "")
        for n, (wid, d) in enumerate(fila):
            if _teto(n, fila, novos):
                break
            p.page.wait_for_timeout(PAUSA_MS)
            try:
                r = _pega(p, DOC.format(arq=_arquivo(d)), timeout=180000)
                dados = r.body()
            except RuntimeError as e:
                _falhou(wid, e)
                continue
            if dados[:4] != b"%PDF":
                if r.status in (401, 403):                 # como no JPM: sem isto, sessão caída no meio passava por "sem PDF"
                    raise SessaoVencida(f"PDF {wid}: {r.status}")
                print(f"  {wid}: sem PDF ({r.status}) — {(d.get('title') or '')[:60]}", file=sys.stderr)
                continue
            data_pub, hora_pub = gringas.brt(d.get("pubDate"))          # o portal manda UTC sem fuso; Brasília (12/12/2026)
            texto, npag = _texto_pdf(dados)
            (PDFS / f"{wid}.pdf").write_bytes(dados)
            (TXT / f"{wid}.txt").write_text("FONTE: PDF completo\n\n" + texto, encoding="utf-8")
            titulo = d.get("distributionTitle") or d.get("title") or ""
            ric = d.get("ric")
            varios = isinstance(ric, list) and len(ric) > 1          # setorial/diário: o "(Buy)" do texto é de uma das empresas
            mr = None if varios else (RATING.search(titulo) or RATING.search(texto[:2500]))
            ric1 = (ric[0] if ric else "") if isinstance(ric, list) else (ric or "")
            ric = ", ".join(ric) if isinstance(ric, list) else (ric or "")          # o UBS às vezes manda lista
            reg = {"id": wid, "casa": "UBS", "titulo": titulo[:200], "empresa": ric[:80],
                   "analista": d.get("primaryAnalystName") or d.get("author") or "", "rating": mr.group(1) if mr else "",
                   "data": data_pub or (d.get("pubDate") or "")[:10], "hora": hora_pub, "paginas": npag, "chars": len(texto),
                   "coletado": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "arquivo": f"{wid}.pdf",
                   "sha1": hashlib.sha1(dados).hexdigest()[:16], "cobertura_ubs": quem.get(wid, []),
                   "fonte_url": f"{N}/feed/stream/company/{ric1}/latest/company-research/article/research/{wid}"}
            if wid in temas:
                reg.update({"tema": temas[wid], "tipo": _tipo(temas[wid], titulo)})
            indice[wid] = _retro(reg)
            _grava(INDICE, indice)
            novos.append(reg)
            print(f"  + {reg['data']} {hora_pub} [{', '.join(reg['cobertura_ubs']) or temas.get(wid, '')}] {titulo[:80]} · {npag}p"
                  f"{' · retro' if reg.get('retro') else ''}")
    est["modelos"] = sorted(vistos)
    _grava(ESTADO, est)
    return novos, mods


def aviso_sessao(motivo: str) -> None:
    try:                                   # 01/12/2026: registro central de quedas (saúde repete com som às 06:35)
        from fontes import quedas
        quedas.registra("ubs", "UBS", "python probe_gringas.py --login ubs")
    except Exception:
        pass
    est = _carrega(ESTADO, {})
    hoje = date.today().isoformat()
    print(f"sessão do UBS vencida ({motivo}): rode `python probe_gringas.py --login ubs`", file=sys.stderr)
    try:
        from fontes import telegram
        if est.get("aviso_sessao") != hoje and telegram.disponivel():
            telegram.enviar(urgente=True, texto="<b>UBS Research</b> · a sessão do UBS Neo venceu. No laptop: "
                            "<code>python probe_gringas.py --login ubs</code> (entre, abra uma empresa e feche a janela)")
            est["aviso_sessao"] = hoje
            _grava(ESTADO, est)
    except Exception as e:
        print(f"  telegram: {e}", file=sys.stderr)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Coletor de research do UBS Neo (headless).")
    ap.add_argument("--dias", type=int, default=3)
    ap.add_argument("--modelos-base", action="store_true")
    ap.add_argument("--retro-antes", default="", metavar="AAAA-MM-DD",
                    help="carga do acervo: relatório publicado antes desta data entra com retro=true (não vai para a leitura)")
    a = ap.parse_args()
    if a.retro_antes:
        RETRO.append(a.retro_antes)
    try:
        fixo = a.modelos_base or a.retro_antes
        dias = a.dias if fixo else gringas.janela("ubs", a.dias)       # mais dias após casa fora do ar (12/12/2026)
        novos, mods = coletar(dias, a.modelos_base)
        _fecha("UBS", "ubs", marcar=not fixo)
    except SessaoVencida as e:
        aviso_sessao(str(e))
        return 3
    except Exception as e:
        return _erro("UBS", e)
    print(f"UBS: {len(novos)} relatório(s) e {len(mods)} modelo(s) novo(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
