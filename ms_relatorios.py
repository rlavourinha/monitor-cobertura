"""Coletor de research do Morgan Stanley (Matrix), sem janela. Sessão: `python probe_gringas.py --login ms` (entre e
feche a janela). O cookie de autenticação do Matrix é "de sessão" (o Chrome descarta ao fechar): o login grava todos os
cookies em .playwright/gringas-ms-sessao.json e o Portal reinjeta. O portal informa ~21 dias de validade.

Para cada empresa do cobertura.json com cobertura no MS:
  - relatórios recentes (busca do próprio portal, company==RIC) -> PDF COMPLETO -> texto onde a leitura.py já lê:
        btg-research/globais/txt/<uuid>.txt + indice.json (casa "Morgan Stanley");  PDF em Claude/research-pdfs/ms/
  - modelos (Excel do analista): cada versão nova vai para Claude/research-pdfs/ms/modelos/<RIC>_<data>_<arquivo>
    (histórico; fora de git). Não entram na leitura.

    python ms_relatorios.py               # últimos 3 dias
    python ms_relatorios.py --dias 10
    python ms_relatorios.py --resolver    # refaz o mapa ticker -> RIC do MS (globais/ms_ids.json)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import date, datetime, timedelta

import config
from fontes import escopo, gringas
from jpm_relatorios import (ESPELHO, INDICE, PAUSA_MS, PENDENTES, RETRO, TETO_DOCS, TXT, SessaoVencida, _carrega, _erro,
                            _falhou, _fecha, _grava, _pega, _retro, _texto_pdf, setorial)

H = "https://ny.matrix.ms.com"
BUSCA = H + "/eqr/research/webapp/portalservices/portal-content-service/search/reports"
LOOKUP = H + "/eqr/research/webapp/portalservices/portal-data-service/data/lookupall/allbylanguagecode"
ART = H + "/eqr/article/webapp/services/published/"
HOME = H + "/eqr/research/portal/home/global"
IDS, ESTADO = ESPELHO / "ms_ids.json", ESPELHO / "ms_estado.json"
PDFS = config.RAIZ.parent / "research-pdfs" / "ms"
MODELOS = PDFS / "modelos"
# O MS cobre várias brasileiras pela ADR, não pelo papel da B3
ADR = {"ITUB4": "ITUB.N", "BBDC4": "BBD.N", "VIVT3": "VIV.N", "TIMS3": "TIMB.N", "SANB11": "BSBR.N",
       "NU": "NU.N", "XP": "XP.O", "INTR": "INTR.O", "V": "V.N", "MA": "MA.N", "VZ": "VZ.N", "TEF": "TEF.MC"}
RATING = re.compile(r"\b(Overweight|Underweight|Equal-?weight|Not-Rated)\b", re.I)


def _post_busca(p, consulta: str, tam: int = 50) -> list[dict]:
    corpo = {"search": consulta, "sort": "d", "noSearch": False, "gn": False, "didyoumean": False, "countMode": "best",
             "showcard": False, "page": 1, "size": tam}
    cab = {"content-type": "application/json", "accept": "application/json, text/plain, */*"}
    r = p.ctx.request.post(BUSCA, data=json.dumps(corpo), headers=cab, timeout=90000)
    try:
        j = r.json()
    except Exception:
        # 12/12/2026: uma resposta 204 vazia (sem ser login) virou aviso urgente de sessão vencida em 05/12. Tenta de novo
        # uma vez antes de concluir.
        p.page.wait_for_timeout(5000)
        r = p.ctx.request.post(BUSCA, data=json.dumps(corpo), headers=cab, timeout=90000)
        try:
            j = r.json()
        except Exception:
            raise SessaoVencida(f"busca MS {r.status} não-JSON duas vezes (login?)")
    return j.get("reportcards") or []


# 12/12/2026 (pedido dele: "comece por JPMorgan e Morgan Stanley"): a busca era só por empresa, então macro Brasil e
# estratégia Brasil/LatAm só entravam quando marcavam um papel da cobertura. A busca do portal não filtra por disciplina
# (devolve 204); o que funciona é por analista. Os estrategistas de ações e economistas de América Latina saem do
# cadastro do próprio portal (papel "Equity Strategist" / "Economist"), sem nome fixo no código, e de cada um entra o
# que é de estratégia/economia e não é de outro país (fontes/escopo.FORA: México, Chile, Peru, Colômbia, Argentina...).
# Volume medido em 12/11-12/12/2026: ~15 em 30 dias (Brazil Economics, Week Ahead in Latin America quando o assunto é
# Brasil, Brazil/LatAm Equity Strategy, Stock Guide, Ibovespa Rebalancing, carteira-modelo quando sair).
TEMA_RX = re.compile(r"Strategy|Economics|Week Ahead|^Brazil\b|Outlook|Model Portfolio|Macro", re.I)


# Bloco EUA (12/12/2026, pedido dele: "ligue o núcleo no bloco EUA"): macro e estratégia dos EUA/global. Por analista
# (nome no cadastro do portal) e, de cada um, só as séries abaixo. Volume medido em 12/11-12/12/2026: ~18 em 30 dias.
# De fora, de propósito: U.S. Data Pulse (23/mês), Global Macro Commentary (diário de juros, 19/mês), podcasts e vídeos.
EUA_AUTORES = {"Wilson, Michael": r"^US Equity Strategy$",                          # Weekly Warm-up (segunda cedo) e afins
               "Gapen, Michael": r"^US Economics Weekly$|^Federal Reserve Monitor$"}    # economista-chefe EUA
EUA_TEXTO = {'"Sunday Start"': r"^Sunday Start\b"}    # autor em rodízio: busca pela expressão (entre aspas; sem elas a busca
                                                      # devolve qualquer texto) e fica só a série (campo topic)
TIPO_EUA = "EUA: macro e estratégia"


def _autores(p) -> list:
    r = p.ctx.request.get(LOOKUP, timeout=90000)
    try:
        return next(g for g in r.json() if g.get("type") == "AUTHOR")["sl"]
    except Exception:
        raise SessaoVencida(f"lookup MS {r.status}")


def eua(p, autores: list, janela: str) -> dict:
    """{id do relatório: card} das séries do bloco EUA."""
    out = {}
    for nome, rx in EUA_AUTORES.items():
        a = next((x for x in autores if x.get("name") == nome), None)
        if not a:
            print(f"  bloco EUA: {nome} não está mais no cadastro do portal", file=sys.stderr)
            continue
        for c in _post_busca(p, f"{janela};(analyst=={a['id']})"):
            if re.search(rx, c.get("topic") or "", re.I):
                out[c["id"]] = c
    for termo, rx in EUA_TEXTO.items():
        for c in _post_busca(p, f"{janela};(text=={termo})"):
            for k in ("topic", "hl", "ab"):          # a busca por texto devolve o termo marcado com <span class="highlight">
                if isinstance(c.get(k), str):
                    c[k] = re.sub(r"</?span[^>]*>", "", c[k])
            if re.search(rx, c.get("topic") or "", re.I) and not re.match(r"Podcast|Video", c.get("topic") or "", re.I):
                out[c["id"]] = c
    return out


def estrategistas(p, autores: list | None = None) -> dict:
    """{id do analista: 'estrategia' | 'macro'} — América Latina, pelo cadastro do portal."""
    autores = autores or _autores(p)
    out = {}
    for a in autores:
        if "Latin America" not in (a.get("dn") or ""):
            continue
        papel = next((e.get("v") for e in a.get("exl") or [] if e.get("k") == "functionrole"), "") or ""
        if papel in ("Equity Strategist", "Economist"):
            out[a["id"]] = "estrategia" if papel == "Equity Strategist" else "macro"
    return out


def _tipo(tema: str, titulo: str) -> str:
    """Rótulo que a leitura usa para o escopo (fontes/escopo.MACRO_BR e GERAL); mesma regra do jpm_relatorios._tipo."""
    if tema == "setor":        # setorial sem empresa da cobertura marcada (15/12/2026)
        return "Sector"
    brasil = bool(re.search(r"Bra[sz]il|Copom|Ibovespa", titulo, re.I))
    if tema == "macro":
        return "Macroeconomic Research - Brazil" + ("" if brasil else " · LatAm Weekly")
    return "Brazil Equity Strategy" if brasil else "LatAm Equity Strategy"


def resolver(p, forcar: bool = False) -> dict:
    ids = {} if forcar else _carrega(IDS, {})
    emp = json.loads((config.RAIZ / "cobertura.json").read_text(encoding="utf-8"))["empresas"]
    faltam = [tk for tk in emp if tk not in ids]
    if not faltam:
        return ids
    r = p.ctx.request.get(LOOKUP, timeout=90000)
    try:
        comp = {c["id"] for c in next(g for g in r.json() if g.get("type") == "COMPANY")["sl"]}
    except Exception:
        raise SessaoVencida(f"lookup MS {r.status}")
    for tk in faltam:
        cands = [ADR[tk]] if tk in ADR else [f"{tk}.SA"]
        ids[tk] = next((c for c in cands if c in comp), None)
        print(f"  {tk:7s} -> {ids[tk] or 'sem cobertura no MS'}")
    _grava(IDS, ids)
    return ids


def _pdf(p, uuid: str) -> bytes | None:
    fm = _pega(p, f"{ART}article/frontmatter?uuid={uuid}", timeout=60000).text()
    cob = re.search(r'cobalt\w*"?\s*[:=]\s*"?([0-9a-f-]{20,})', fm, re.I)
    fn = re.search(r"[A-Za-z0-9]+_\d{8}_\d{4}\.pdf", fm)
    if not (cob and fn):
        return None
    b = _pega(p, f"{ART}rendition/pdf/{fn.group(0)}?cobaltId={cob.group(1)}&uuid={uuid}", timeout=120000).body()
    return b if b[:4] == b"%PDF" else None


def coletar(dias: int, forcar_ids: bool = False) -> tuple[list[dict], list[str]]:
    TXT.mkdir(parents=True, exist_ok=True)
    PDFS.mkdir(parents=True, exist_ok=True)
    MODELOS.mkdir(parents=True, exist_ok=True)
    indice = _carrega(INDICE, {})
    est = _carrega(ESTADO, {})
    vistos_mod = set(est.get("modelos", []))
    d1, d0 = date.today() + timedelta(days=1), date.today() - timedelta(days=dias)
    novos, mods = [], []
    with gringas.Portal("ms", headless=True) as p:
        p.abre(HOME)
        p.page.wait_for_timeout(4000)
        if "login" in p.page.url:
            raise SessaoVencida("portal redirecionou para o login")
        ids = resolver(p, forcar_ids)
        docs, quem = {}, {}
        for tk, ric in ids.items():
            if not ric:
                continue
            for c in _post_busca(p, f"date==1M={d0:%d/%m/%Y}..{d1:%d/%m/%Y};(company=={ric})"):
                docs[c["id"]] = c
                quem.setdefault(c["id"], []).append(tk)
        # macro Brasil e estratégia Brasil/LatAm, fora da busca por empresa (12/12/2026)
        temas, autores = {}, _autores(p)
        for uid, c in eua(p, autores, f"date==1M={d0:%d/%m/%Y}..{d1:%d/%m/%Y}").items():
            docs.setdefault(uid, c)
            temas[uid] = "eua"       # a leitura guarda para o bloco EUA das edições da manhã (leitura.EUA_LIDOS)
        for aid, tema in estrategistas(p, autores).items():
            for c in _post_busca(p, f"date==1M={d0:%d/%m/%Y}..{d1:%d/%m/%Y};(analyst=={aid})"):
                base = f"{c.get('topic') or ''}: {c.get('hl') or ''}"
                if not TEMA_RX.search(c.get("topic") or "") or re.search(escopo.FORA, base, re.I):
                    continue
                if temas.get(c["id"]) == "eua":
                    continue
                docs.setdefault(c["id"], c)
                # um relatório assinado por economista e estrategista: vale o assunto ("... Economics" = macro)
                tp = c.get("topic") or ""
                temas[c["id"]] = ("macro" if re.search(r"Economics|Week Ahead", tp, re.I) else
                                  "estrategia" if re.search(r"Strategy|Model Portfolio", tp, re.I) else
                                  "macro" if re.match(r"Brazil\b", tp, re.I) else tema)
        # setoriais do Brasil sem empresa da cobertura marcada (15/12/2026). A busca aceita país (country==BR). Medido em
        # 01-15/12/2026 (85 relatórios): ficavam de fora "Brazil Car Rentals: Ahead of FIPE" (15/12) e "LatAm Healthcare:
        # GLP-1 Brazil Tracker" (04/12). Entra o que passa em setorial() pela série + título; modelo, podcast e vídeo não.
        for c in _post_busca(p, f"date==1M={d0:%d/%m/%Y}..{d1:%d/%m/%Y};(country==BR)", 200):
            tp = c.get("topic") or ""
            if c["id"] in docs or c.get("pcat1") == "Model" or "xls" in (c.get("dt") or "") or re.match(r"Podcast|Video", tp, re.I):
                continue
            if setorial(f"{tp}: {c.get('hl') or ''}"):
                docs[c["id"]] = c
                temas[c["id"]] = "setor"
        for uid, c in sorted(docs.items(), key=lambda x: x[1].get("pd", ""), reverse=True):       # mais novos primeiro
            data_pub = (c.get("pd") or "")[:10]
            modelo = c.get("pcat1") == "Model" or "xls" in (c.get("dt") or "")
            if modelo and uid not in quem:          # planilha de estrategista sem papel da cobertura: fica de fora
                continue
            if modelo:
                if uid in vistos_mod:
                    continue
                try:
                    r = _pega(p, f"{ART}rendition/excel?uuid={uid}", timeout=180000)
                    b = r.body()
                except RuntimeError as e:
                    _falhou(f"modelo {uid}", e)
                    continue
                if b[:2] != b"PK" and b[:4] != b"\xd0\xcf\x11\xe0":
                    print(f"  modelo {uid}: sem arquivo ({r.status})", file=sys.stderr)
                    continue
                nome = re.search(r'filename="?([^";]+)', r.headers.get("content-disposition", ""))
                arq = MODELOS / f"{c.get('pt') or quem[uid][0]}_{data_pub}_{nome.group(1) if nome else uid + '.xlsm'}"
                arq.write_bytes(b)
                vistos_mod.add(uid)
                mods.append(arq.name)
                print(f"  modelo {data_pub} {arq.name} ({len(b) // 1024} KB)")
                continue
            if uid in indice:
                continue
            if len(novos) + len(PENDENTES) >= TETO_DOCS:        # teto por rodada: o mais antigo fica para a próxima
                PENDENTES.append(uid)
                continue
            d_brt, hora_pub = gringas.brt(c.get("pd"))          # Brasília, não UTC (12/12/2026)
            data_pub = d_brt or data_pub
            p.page.wait_for_timeout(PAUSA_MS)
            try:
                dados = _pdf(p, uid)
            except RuntimeError as e:
                _falhou(uid, e)
                continue
            if not dados:
                print(f"  {uid}: sem PDF — pulado ({(c.get('hl') or '')[:60]})", file=sys.stderr)
                continue
            texto, npag = _texto_pdf(dados)
            (PDFS / f"{uid}.pdf").write_bytes(dados)
            (TXT / f"{uid}.txt").write_text("FONTE: PDF completo\n\n" + texto, encoding="utf-8")
            mr = RATING.search(texto[:2500])
            reg = {"id": uid, "casa": "Morgan Stanley", "titulo": (c.get("hl") or "")[:200], "empresa": c.get("topic") or "",
                   "analista": ((c.get("a") or {}).get("n") or "").strip(), "rating": mr.group(1) if mr else "",
                   "data": data_pub, "hora": hora_pub, "paginas": npag, "chars": len(texto),
                   "coletado": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "arquivo": f"{uid}.pdf",
                   "sha1": hashlib.sha1(dados).hexdigest()[:16], "cobertura_ms": quem.get(uid, []),
                   "sinopse": re.sub(r"\s+", " ", c.get("ab") or "")[:400], "fonte_url": H + (c.get("reportUrl") or "")}
            if uid in temas:
                reg.update({"tema": temas[uid], "tipo": TIPO_EUA if temas[uid] == "eua" else _tipo(temas[uid], reg["titulo"])})
            indice[uid] = _retro(reg)
            _grava(INDICE, indice)
            novos.append(reg)
            print(f"  + {data_pub} {hora_pub} [{', '.join(reg['cobertura_ms']) or temas.get(uid, '')}] {reg['titulo'][:80]} · {npag}p"
                  f"{' · retro' if reg.get('retro') else ''}")
    est["modelos"] = sorted(vistos_mod)
    _grava(ESTADO, est)
    return novos, mods


def modelos_base() -> list[str]:
    """Última versão do modelo de cada empresa coberta (busca de 12 meses), se ainda não baixada. Para a carga inicial."""
    MODELOS.mkdir(parents=True, exist_ok=True)
    est = _carrega(ESTADO, {})
    vistos = set(est.get("modelos", []))
    d1, d0 = date.today() + timedelta(days=1), date.today() - timedelta(days=365)
    out = []
    with gringas.Portal("ms", headless=True) as p:
        p.abre(HOME)
        p.page.wait_for_timeout(4000)
        for tk, ric in resolver(p).items():
            if not ric:
                continue
            cs = _post_busca(p, f"date==1Y={d0:%d/%m/%Y}..{d1:%d/%m/%Y};reporttype==Model;(primaryric=={ric})", 5)
            if not cs:
                print(f"  {tk:7s} sem modelo em 12 meses")
                continue
            c = cs[0]
            if c["id"] in vistos:
                print(f"  {tk:7s} já tenho o último ({c.get('pd', '')[:10]})")
                continue
            r = p.ctx.request.get(f"{ART}rendition/excel?uuid={c['id']}", timeout=180000)
            b = r.body()
            if b[:2] != b"PK" and b[:4] != b"\xd0\xcf\x11\xe0":
                print(f"  {tk:7s} sem arquivo ({r.status})")
                continue
            nome = re.search(r'filename="?([^";]+)', r.headers.get("content-disposition", ""))
            arq = MODELOS / f"{ric}_{c.get('pd', '')[:10]}_{nome.group(1) if nome else c['id'] + '.xlsm'}"
            arq.write_bytes(b)
            vistos.add(c["id"])
            out.append(arq.name)
            print(f"  {tk:7s} {arq.name} ({len(b) // 1024} KB)")
    est["modelos"] = sorted(vistos)
    _grava(ESTADO, est)
    return out


def aviso_sessao(motivo: str) -> None:
    try:                                   # 01/12/2026: registro central de quedas (saúde repete com som às 06:35)
        from fontes import quedas
        quedas.registra("ms", "Morgan Stanley", "python probe_gringas.py --login ms")
    except Exception:
        pass
    est = _carrega(ESTADO, {})
    hoje = date.today().isoformat()
    print(f"sessão do Morgan Stanley vencida ({motivo}): rode `python probe_gringas.py --login ms`", file=sys.stderr)
    try:
        from fontes import telegram
        if est.get("aviso_sessao") != hoje and telegram.disponivel():
            telegram.enviar(urgente=True, texto="<b>Morgan Stanley Research</b> · a sessão do Matrix venceu. No laptop: "
                            "<code>python probe_gringas.py --login ms</code> (entre e feche a janela)")
            est["aviso_sessao"] = hoje
            _grava(ESTADO, est)
    except Exception as e:
        print(f"  telegram: {e}", file=sys.stderr)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Coletor de research do Morgan Stanley Matrix (headless).")
    ap.add_argument("--dias", type=int, default=3)
    ap.add_argument("--resolver", action="store_true")
    ap.add_argument("--modelos-base", action="store_true", help="baixa a última versão do modelo de cada empresa coberta")
    ap.add_argument("--retro-antes", default="", metavar="AAAA-MM-DD",
                    help="carga do acervo: relatório publicado antes desta data entra com retro=true (não vai para a leitura)")
    a = ap.parse_args()
    if a.retro_antes:
        RETRO.append(a.retro_antes)
    try:
        if a.modelos_base:
            print(f"Morgan Stanley: {len(modelos_base())} modelo(s) baixado(s) na carga inicial")
            return 0
        if not a.retro_antes:
            a.dias = gringas.janela("ms", a.dias)      # mais dias se a última coleta boa foi há mais de 3 (12/12/2026)
        novos, mods = coletar(a.dias, a.resolver)
        _fecha("Morgan Stanley", "ms", marcar=not a.retro_antes)
    except SessaoVencida as e:
        aviso_sessao(str(e))
        return 3
    except Exception as e:
        return _erro("Morgan Stanley", e)
    print(f"Morgan Stanley: {len(novos)} relatório(s) e {len(mods)} modelo(s) novo(s) em {a.dias} dia(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
