"""Aba "Cobertura" do celular (pedido de 30/11/2026): cada papel da cobertura contra o Ibovespa e o DI, o P/L contra a
própria história, o retorno decomposto (lucro esperado + múltiplo + proventos) e o rating, alvo e última revisão das casas,
com um score de revisões. Vai CIFRADO (mesma senha da aba Notícias): rating, alvo e estimativas são research das casas.

Fontes (todas locais):
  preço e proventos  data/ibov_comp.json (hist desde 2019, proventos B3) + preço em tempo real do vigia (valuation)
  Ibovespa           macro.json hist + vigia (índice de retorno total: já reinveste proventos)
  DI 1 ano           data/di_hist.json, prazo constante de 365 dias interpolado entre os contratos DI1F
  P/L 12m e revisão  build.valuation_memo (BTG Stock Guide; série desde 20/04/2026) e o mapa de revisões de 1 mês
  rating e alvo      fontes/ratings.py (cabeçalho dos relatórios de empresa + foto semanal do JPM)

Score de revisões (-100 a +100):
  50% direção das casas nos últimos 30 dias (alvo subiu - caiu, upgrade - downgrade) ÷ casas com informação
  30% revisão de lucro do ano seguinte: média entre o guia do BTG em 1 mês e as revisões de cada casa feitas em 30 dias
      (fontes/lucro_modelos.py: JPM semanal, MS/GS/UBS pelos modelos), cada uma limitada a ±10% (= ±100)
  20% ratings: (upgrades - downgrades) em 30 dias, limitado a ±1 por casa

01/12/2026 (pedido "mais info"): por papel, também o movimento do dia explicado, os relatórios recentes das casas
(cobertura_extra.py) e o lucro estimado por casa com a última revisão.
"""
from __future__ import annotations

import html
import json
import math
from datetime import date, datetime, timedelta

import numpy as np

import config
from fontes import ratings as RT
from cobertura_extra import DIAS_REL as X_DIAS

HORIZ = [("1D", 1), ("1M", 21), ("3M", 63), ("No ano", None), ("12M", 252)]
JANELA_SCORE = 30


def _j(nome, padrao=None):
    try:
        return json.loads((config.DATA / nome).read_text(encoding="utf-8"))
    except Exception:
        return padrao


def _tr(hist: list, provs: list[dict], hoje: tuple[str, float] | None) -> list[tuple[str, float, float]]:
    """[(data, preço, índice de retorno total)] com proventos reinvestidos no dia seguinte à data com."""
    serie = [(d, float(p)) for d, p in hist if p]
    if hoje and hoje[1] and (not serie or hoje[0] > serie[-1][0]):
        serie.append(hoje)
    div: dict[str, float] = {}
    vistos = set()
    for p in provs:
        com, v = p.get("com"), p.get("valor")
        if not com or not v or (com, round(v, 6)) in vistos:
            continue
        vistos.add((com, round(v, 6)))
        div[com] = div.get(com, 0) + float(v)
    out, idx, pend = [], 1.0, 0.0
    for i, (d, p) in enumerate(serie):
        if i:
            p0 = serie[i - 1][1]
            idx *= (p + pend) / p0
            pend = 0.0
        pend += div.get(d, 0.0)                 # pago ao dono na data com -> entra no retorno do pregão seguinte
        out.append((d, p, idx))
    return out


def _di1a(H: dict) -> dict[str, float]:
    """DI de prazo constante 1 ano (% a.a.) por dia, interpolado entre os vencimentos DI1F (1º dia útil de janeiro)."""
    out = {}
    for d, cs in H.items():
        try:
            dd = date.fromisoformat(d)
        except ValueError:
            continue
        alvo = dd + timedelta(days=365)
        pts = sorted((date(2000 + int(k[4:6]), 1, 2), v) for k, v in cs.items() if k.startswith("DI1F") and v)
        ant = [x for x in pts if x[0] <= alvo]
        dep = [x for x in pts if x[0] > alvo]
        if ant and dep:
            (a, ra), (b, rb) = ant[-1], dep[0]
            out[d] = ra + (rb - ra) * (alvo - a).days / (b - a).days
        elif dep and (dep[0][0] - alvo).days < 200:
            out[d] = dep[0][1]
    return out


def _ret(s: list, n: int | None, ano: int) -> float | None:
    """Retorno do índice (coluna 2) em n pregões; n=None = no ano (contra o último pregão do ano anterior)."""
    if len(s) < 2:
        return None
    if n is None:
        base = [x for x in s if x[0] < f"{ano}-01-01"]
        return s[-1][2] / base[-1][2] - 1 if base else None
    return s[-1][2] / s[-1 - n][2] - 1 if len(s) > n else None


def _rets_par(s: list, bench: dict, ano: int) -> tuple[dict, dict]:
    """Retornos do papel por horizonte e do índice NA MESMA DATA DE INÍCIO (o índice pode ter buracos: ex. o dólar do
    macro.json falta às sextas, e contar 21 pontos no índice caía em outro mês — bug de 30/11/2026)."""
    b = sorted((d, v) for d, v in bench.items() if v)
    def em(d):
        ant = [v for x, v in b if x <= d]
        return ant[-1] if ant else None
    rets, brs = {}, {}
    if len(s) < 2 or not b:
        return rets, brs
    fim_b = b[-1][1]
    for k, n in HORIZ:
        if n is None:
            base = [x for x in s if x[0] < f"{ano}-01-01"]
            if not base:
                continue
            d0, v0 = base[-1][0], base[-1][2]
        elif len(s) > n:
            d0, v0 = s[-1 - n][0], s[-1 - n][2]
        else:
            continue
        rets[k] = s[-1][2] / v0 - 1
        bv = em(d0)
        brs[k] = (fim_b / bv - 1) if bv else None
    return rets, brs


def _ffill(serie: dict, datas: list) -> dict:
    """Valor de cada data em `datas` = último conhecido até ela (preenche os buracos da série)."""
    out, ult = {}, None
    s = sorted(serie.items())
    i = 0
    for d in sorted(datas):
        while i < len(s) and s[i][0] <= d:
            ult = s[i][1]
            i += 1
        if ult is not None:
            out[d] = ult
    return out


def _betas(s: list, ibov: dict, di: dict | None, n: int) -> tuple[float | None, float | None]:
    """OLS nos últimos n pregões: r = a + b·r_índice + c·Δjuro(100 bp). Devolve (b, c) com c em % por +100 bp.
    di=None (TEF: sem juro de referência aqui) = 1 fator, só o índice."""
    linhas = []
    for i in range(1, len(s)):
        d0, d1 = s[i - 1][0], s[i][0]
        if d0 in ibov and d1 in ibov and (di is None or (d0 in di and d1 in di)):
            linhas.append((s[i][2] / s[i - 1][2] - 1, ibov[d1] / ibov[d0] - 1, (di[d1] - di[d0]) if di else 0.0))   # Δ em p.p. = 100 bp
    linhas = linhas[-n:]
    if len(linhas) < max(40, n // 2):
        return None, None
    A = np.array(linhas)
    X = np.column_stack([np.ones(len(A)), A[:, 1]] + ([A[:, 2]] if di else []))
    coef, *_ = np.linalg.lstsq(X, A[:, 0], rcond=None)
    return float(coef[1]), (float(coef[2]) * 100 if di else None)   # juro: fração por 1 p.p. -> % por +100 bp


# ------------------------------------------------------------------------------------------------ gringas
# 30/11/2026 ("Cobertura está sem as empresas gringas"): preço e proventos do Yahoo; índice e juro de comparação por
# mercado; P/L = o do JPM para o ano seguinte, ajustado ao preço de hoje (o guia do BTG não cobre). TIT fica fora
# (sem rating no JPM e sem fonte de documentos).
GRINGAS = {"NU": ("NU", "br_usd"), "XP": ("XP", "br_usd"), "INTR": ("INTR", "br_usd"),
           "V": ("V", "us"), "MA": ("MA", "us"), "VZ": ("VZ", "us"), "TEF": ("TEF.MC", "eu")}
BENCH = {"br_usd": ("Ibovespa em US$", "DI 1 ano"), "us": ("S&P 500", "Treasury 10 anos"), "eu": ("Euro Stoxx 50", None)}
MOEDA = {"br_usd": "US$", "us": "US$", "eu": "€"}
YCACHE = config.DATA / "cobertura_yahoo.json"
YCACHE_MIN = 30


def _yahoo(syms: list[str]) -> dict:
    """{sym: {"hist": [[d, p]], "div": [[d, v]]}} com cache de 30 min (data/cobertura_yahoo.json, gitignored)."""
    from fontes import yahoo
    try:
        C = json.loads(YCACHE.read_text(encoding="utf-8")) if YCACHE.exists() else {}
    except (OSError, ValueError):
        C = {}
    agora = datetime.now()
    mudou = False
    for s in syms:
        e = C.get(s) or {}
        try:
            velho = (agora - datetime.fromisoformat(e.get("t"))).total_seconds() > YCACHE_MIN * 60
        except (TypeError, ValueError):
            velho = True
        if not velho:
            continue
        try:
            h = yahoo.historico(s, "2y")
            dv = yahoo.dividendos(s) if not s.startswith("^") else []
            if h:
                C[s] = {"t": agora.isoformat(timespec="seconds"), "hist": h, "div": dv}
                mudou = True
        except Exception as ex:            # 12/12/2026: fica com o cache; saude_rotinas avisa se passar de 3 dias
            print(f"  [yahoo] {s}: {type(ex).__name__}: {str(ex)[:100]} (mantido o cache de {str(e.get('t'))[:16]})")
    if mudou:
        YCACHE.write_text(json.dumps(C), encoding="utf-8")
    return C


def _provs_yahoo(hist: list, div: list) -> list[dict]:
    """Dividendos do Yahoo vêm pela data ex; o _tr usa a data com (último pregão antes da ex)."""
    datas = [d for d, _ in hist]
    out = []
    for ex, v in div or []:
        ant = [d for d in datas if d < str(ex)[:10]]
        if ant:
            out.append({"com": ant[-1], "valor": v})
    return out


BDR = {"NU": "ROXO34", "XP": "XPBR31", "INTR": "INBR32", "V": "VISA34", "MA": "MSCD34", "VZ": "VERZ34"}   # TEF não tem BDR na B3


def _bdrs() -> dict:
    """Preço dos BDRs das gringas no MT5 da Genial (só B3; o laptop roda o terminal para o vigia). Último negócio,
    variação contra o fechamento anterior e hora. {} se o MT5 não estiver aberto. Só leitura: nada de ordem."""
    try:
        import MetaTrader5 as mt5
    except ImportError:
        return {}
    from fontes import mt5 as _fm               # 08/12/2026: initialize() ABRE o terminal; fora do pregão só usa se já estiver aberto
    if not _fm.pode_abrir() and not _fm.terminal_aberto():
        return {}
    if not mt5.initialize():
        return {}
    out = {}
    import time as _t
    from datetime import timezone           # hora do servidor do MT5 já é a de Brasília: lê como UTC (igual fontes/mt5.py)
    try:
        for sym in BDR.values():             # o tick só chega depois de selecionado na Observação de Mercado
            mt5.symbol_select(sym, True)
        _t.sleep(1.5)
        for tk, sym in BDR.items():
            info = mt5.symbol_info(sym)
            if info is None:
                continue
            barras = mt5.copy_rates_from_pos(sym, mt5.TIMEFRAME_D1, 0, 2)
            tick = mt5.symbol_info_tick(sym)
            ult = (tick.last if tick and tick.last else None) or (float(barras[-1]["close"]) if barras is not None and len(barras) else None)
            ant = float(barras[-2]["close"]) if barras is not None and len(barras) >= 2 else None
            ts = tick.time if tick and tick.time else None
            if not ts:
                m1 = mt5.copy_rates_from_pos(sym, mt5.TIMEFRAME_M1, 0, 1)
                ts = int(m1[-1]["time"]) if m1 is not None and len(m1) else (int(barras[-1]["time"]) if barras is not None and len(barras) else None)
            hora = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%d/%m %H:%M") if ts else ""
            out[tk] = {"sym": sym, "preco": ult, "var": (ult / ant - 1) if (ult and ant) else None, "hora": hora,
                       "negocia": info.trade_mode != 0}
    finally:
        mt5.shutdown()
    return out


def _pl_jpm(tk: str, preco: float | None) -> float | None:
    """P/L do JPM para o ano seguinte, levado ao preço de hoje (P/L × preço hoje ÷ preço da foto do JPM)."""
    fotos = sorted((RT.BTGR / "globais" / "jpm_estimativas").glob("*.json"))
    if not fotos:
        return None
    try:
        e = json.loads(fotos[-1].read_text(encoding="utf-8"))["empresas"].get(tk) or {}
    except Exception:
        return None
    lin = (e.get("linhas") or {}).get("Adj. P/E FY") or (e.get("linhas") or {}).get("P/E FY") or {}
    a1 = str(date.today().year + 1)[2:]
    v = next((x for k, x in lin.items() if k.startswith(f"FY{a1}")), None)
    try:
        pl = float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None
    base = e.get("preco_implicito")
    return pl * preco / base if (preco and base) else pl


def _no_dia(serie: list, d: str):
    """Valor da série [(data, v)] no último ponto <= d."""
    ant = [v for x, v in serie if x <= d]
    return ant[-1] if ant else None


def dados() -> dict:
    import build as B
    import mobile
    M = B._macro_tempo_real(mobile._j("macro.json", {}) or {})
    V = B.valuation_memo(M) or {}
    IB = mobile._ibov_hoje(M)
    C = _j("ibov_comp.json", {}) or {}
    emp = json.loads((config.RAIZ / "cobertura.json").read_text(encoding="utf-8"))["empresas"]
    hoje = date.today().isoformat()
    ib_hist = {d: v for d, v in (M.get("hist", {}).get("Ibovespa") or []) if v}
    if IB.get("ultimo") and IB.get("hoje"):
        ib_hist[hoje] = IB["ultimo"]
    ib_s = sorted(ib_hist.items())
    ib_tr = [(d, v, v) for d, v in ib_s]
    di = _di1a(_j("di_hist.json", {}) or {})
    di_s = sorted(di.items())
    lin = {r["cod"]: r for r in V.get("linhas", [])}
    rev1m = {}
    for m in (V.get("revisoes") or {}).get("mapa", []):
        c = m.get("cel", {}).get("1 mês") or {}
        rev1m.update(c.get("revs") or {})
    casas = RT.coleta()
    ano = date.today().year
    corte = (date.today() - timedelta(days=JANELA_SCORE)).isoformat()
    papeis = []
    for tk, e in emp.items():
        if "CVM" not in e.get("ambiente", []) or e.get("sem_acao") or e.get("tambem_b3"):
            continue
        L = lin.get(tk) or {}
        h = (C.get("hist") or {}).get(tk) or []
        preco_rt = L.get("preco")
        intr = (C.get("intraday") or {}).get(tk) or {}
        p_hoje = (hoje, preco_rt) if preco_rt else ((intr.get("data"), intr.get("preco")) if intr.get("preco") else None)
        provs = list((C.get("proventos") or {}).get(tk) or []) + list((C.get("prov_b3_hist") or {}).get(tk) or [])
        s = _tr(h, provs, p_hoje) if h else []
        rets, ib_r = _rets_par(s, ib_hist, ano) if s else ({}, {k: _ret(ib_tr, n, ano) for k, n in HORIZ})
        b252, d252 = _betas(s, ib_hist, di, 252) if s else (None, None)
        b63, d63 = _betas(s, ib_hist, di, 63) if s else (None, None)
        # decomposição em 3 meses: preço = lucro esperado 12m × P/L; proventos = retorno total - retorno de preço
        dec = None
        serie_pl = L.get("serie") or []
        if s and len(s) > 63 and serie_pl:
            d0 = s[-64][0]
            pl0, pl1 = _no_dia(serie_pl, d0), serie_pl[-1][1]
            if pl0 and pl1 and serie_pl[0][0] <= d0:
                rp = s[-1][1] / s[-64][1] - 1
                rt = s[-1][2] / s[-64][2] - 1
                dpl = pl1 / pl0 - 1
                deps = (1 + rp) / (1 + dpl) - 1
                dec = {"total": rt, "preco": rp, "pl": dpl, "eps": deps, "prov": rt - rp, "desde": d0}
        pls = [v for _, v in serie_pl if v]
        pl_hist = {"hoje": L.get("pl12"), "media": sum(pls) / len(pls) if pls else None, "min": min(pls) if pls else None,
                   "max": max(pls) if pls else None, "desde": serie_pl[0][0] if serie_pl else None}
        if L.get("base") == "JPM" or (pl_hist["hoje"] and not pl_hist["desde"]):   # 02/12/2026: P/L do JPM (BPAC11 fora do guia do BTG), sem série
            pl_hist.update({"fonte": "JPM", "media": None, "min": None, "max": None})
        # casas
        cs = RT.por_casa(casas.get(tk, []))
        preco = s[-1][1] if s else preco_rt
        for c in cs:
            c["upside"] = (c["alvo"] / preco - 1) if (c.get("alvo") and preco and (c.get("moeda") in (None, "R$"))) else None
        rec = [c for c in cs if c.get("desde", "") >= corte]
        n_info = len(cs)
        up = sum(1 for c in rec if (c["mudanca"].get("alvo") or 0) > 0.005 or c["mudanca"].get("alvo_dir") == 1)
        dn = sum(1 for c in rec if (c["mudanca"].get("alvo") or 0) < -0.005 or c["mudanca"].get("alvo_dir") == -1)
        upg = sum(1 for c in rec if c["mudanca"].get("rating") == "upgrade")
        dng = sum(1 for c in rec if c["mudanca"].get("rating") == "downgrade")
        r1 = rev1m.get(tk)
        partes = []
        if n_info:
            partes.append((0.5, ((up + upg) - (dn + dng)) / n_info))
            partes.append((0.2, max(-1, min(1, (upg - dng) / n_info))))
        if r1 is not None:
            partes.append((0.3, max(-1, min(1, r1 / 0.10))))
        score = round(100 * sum(w * x for w, x in partes) / sum(w for w, _ in partes)) if partes else None
        baldes = {b: sum(1 for c in cs if c.get("balde") == b) for b in ("compra", "neutro", "venda")}
        papeis.append({"tk": tk, "nome": e.get("nome"), "setor": e.get("setor"), "preco": preco, "rets": rets, "ib": ib_r,
                       "beta": b252, "di": d252, "beta63": b63, "di63": d63, "dec": dec, "pl": pl_hist, "rev1m": r1,
                       "casas": cs, "baldes": baldes, "score": score, "score_det": {"up": up, "dn": dn, "upg": upg, "dng": dng, "n": n_info}})
    for p in papeis:
        p.update(mercado="br", bench="Ibovespa", juro="DI 1 ano", moeda="R$")
    # ---- gringas: Yahoo + índice/juro do mercado de cada uma + P/L do JPM
    Y = _yahoo([s for s, _ in GRINGAS.values()] + ["^STOXX50E", "^GSPC", "^TNX"])
    usd = _ffill({d: v for d, v in (M.get("hist", {}).get("USD/BRL") or []) if v}, list(ib_hist))   # o dólar falta às sextas
    ib_usd = {d: v / usd[d] for d, v in ib_hist.items() if d in usd}
    # S&P e Treasury do Yahoo (vão até hoje, como as ações); o histórico do macro.json é o reserva
    spx = {d: v for d, v in ((Y.get("^GSPC") or {}).get("hist") or [])} or {d: v for d, v in (M.get("hist", {}).get("S&P 500") or []) if v}
    ust = {d: v for d, v in ((Y.get("^TNX") or {}).get("hist") or [])} or {d: v for d, v in (M.get("hist", {}).get("Treasury 10a (%)") or []) if v}
    sx5e = {d: v for d, v in ((Y.get("^STOXX50E") or {}).get("hist") or []) if v}
    BENCH_S = {"br_usd": (ib_usd, di), "us": (spx, ust), "eu": (sx5e, None)}
    bdrs = _bdrs()
    for tk, (sym, mk) in GRINGAS.items():
        if tk not in emp:
            continue
        e = emp[tk]
        yh = Y.get(sym) or {}
        h = yh.get("hist") or []
        s = _tr(h, _provs_yahoo(h, yh.get("div")), None) if h else []
        bench, juro = BENCH_S[mk]
        rets, ib_r = _rets_par(s, bench, ano) if s else ({}, {})
        b252, d252 = _betas(s, bench, juro, 252) if s else (None, None)
        b63, d63 = _betas(s, bench, juro, 63) if s else (None, None)
        preco = s[-1][1] if s else None
        cs = RT.por_casa(casas.get(tk, []))
        for c in cs:
            c["upside"] = (c["alvo"] / preco - 1) if (c.get("alvo") and preco and (c.get("moeda") in (None, MOEDA[mk]))) else None
        rec = [c for c in cs if c.get("desde", "") >= corte]
        n_info = len(cs)
        up = sum(1 for c in rec if (c["mudanca"].get("alvo") or 0) > 0.005 or c["mudanca"].get("alvo_dir") == 1)
        dn = sum(1 for c in rec if (c["mudanca"].get("alvo") or 0) < -0.005 or c["mudanca"].get("alvo_dir") == -1)
        upg = sum(1 for c in rec if c["mudanca"].get("rating") == "upgrade")
        dng = sum(1 for c in rec if c["mudanca"].get("rating") == "downgrade")
        partes = [(0.5, ((up + upg) - (dn + dng)) / n_info), (0.2, max(-1, min(1, (upg - dng) / n_info)))] if n_info else []
        score = round(100 * sum(w * x for w, x in partes) / sum(w for w, _ in partes)) if partes else None
        baldes = {b: sum(1 for c in cs if c.get("balde") == b) for b in ("compra", "neutro", "venda")}
        papeis.append({"tk": tk, "nome": e.get("nome"), "setor": f'{e.get("setor")} · exterior', "preco": preco, "rets": rets, "ib": ib_r,
                       "beta": b252, "di": d252, "beta63": b63, "di63": d63, "dec": None,
                       "pl": {"hoje": _pl_jpm(tk, preco), "media": None, "min": None, "max": None, "desde": None, "fonte": "JPM"},
                       "rev1m": None, "casas": cs, "baldes": baldes, "score": score,
                       "score_det": {"up": up, "dn": dn, "upg": upg, "dng": dng, "n": n_info},
                       "mercado": mk, "bench": BENCH[mk][0], "juro": BENCH[mk][1], "moeda": MOEDA[mk], "sym": sym,
                       "bdr": bdrs.get(tk)})
    # relatórios recentes das casas e movimento do dia explicado (cobertura_extra.py, 01/12/2026)
    import cobertura_extra as X
    try:
        R = X.relatorios()
    except Exception as ex:
        print(f"  cobertura_extra.relatorios: {ex}")
        R = {}
    try:
        MV = X.movimento(papeis)
    except Exception as ex:
        print(f"  cobertura_extra.movimento: {ex}")
        MV = {}
    try:
        from fontes import lucro_modelos
        SL = lucro_modelos.series()
    except Exception as ex:
        print(f"  lucro_modelos.series: {ex}")
        SL = {}
    for p in papeis:
        p["rels"] = R.get(p["tk"]) or {}
        p["mov"] = MV.get(p["tk"]) or {}
        p["lucros"] = X.lucro_por_casa(SL.get(p["tk"]) or {})
        # score com a revisão de lucro POR CASA (fase 2, 01/12/2026): o componente de lucro (30%) passa a ser a média
        # entre a revisão de 1 mês do guia do BTG e as revisões das casas feitas nos últimos 30 dias (cada uma limitada a ±10%)
        revs = [r for r in [p.get("rev1m")] + [l["rev_rec"] for l in p["lucros"]["linhas"]] if r is not None]
        sd = p["score_det"]
        partes = []
        if sd["n"]:
            partes.append((0.5, ((sd["up"] + sd["upg"]) - (sd["dn"] + sd["dng"])) / sd["n"]))
            partes.append((0.2, max(-1, min(1, (sd["upg"] - sd["dng"]) / sd["n"]))))
        if revs:
            partes.append((0.3, sum(max(-1, min(1, r / 0.10)) for r in revs) / len(revs)))
        p["score"] = round(100 * sum(w * x for w, x in partes) / sum(w for w, _ in partes)) if partes else None
        sd["n_rev"] = len(revs)
    # cesta (pesos iguais) contra o Ibov: só as brasileiras (as gringas têm índice próprio)
    papeis_br = [p for p in papeis if p["mercado"] == "br"]
    cesta = {}
    for k, _ in HORIZ:
        rs = [p["rets"].get(k) for p in papeis_br if p["rets"].get(k) is not None]
        ib = papeis_br[0]["ib"].get(k) if papeis_br else None
        cesta[k] = {"ret": sum(rs) / len(rs) if rs else None, "ib": ib,
                    "acima": sum(1 for p in papeis_br if p["rets"].get(k) is not None and ib is not None and p["rets"][k] > ib), "n": len(rs)}
    dis = [p["di"] for p in papeis_br if p["di"] is not None]
    scs = [p["score"] for p in papeis if p["score"] is not None]
    di1 = di_s[-1] if di_s else None
    di_21 = di_s[-22] if len(di_s) > 21 else None
    return {"papeis": papeis, "cesta": cesta, "di_cesta": sum(dis) / len(dis) if dis else None,
            "score_medio": sum(scs) / len(scs) if scs else None, "di": di1, "di_1m": (di1[1] - di_21[1]) if di1 and di_21 else None,
            "guia": V.get("guia"), "ini": V.get("ini"), "hora": datetime.now().strftime("%d/%m %H:%M"),
            "eventos": ((V.get("revisoes") or {}).get("eventos") or [])[:8]}


# ---------------------------------------------------------------------------------------------------------- HTML
def _p(x, dec=1, sinal=True):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "—"
    return f"{x * 100:+.{dec}f}%" if sinal else f"{x * 100:.{dec}f}%"


def _cls(x):
    return "" if x is None else ("up" if x > 0 else "dn" if x < 0 else "")


def _x(v):
    return "—" if v is None else f"{v:.1f}x"


def _e(s):
    return html.escape(str(s or ""))


ROT_CURTO = {"compra": "C", "neutro": "N", "venda": "V"}


def html_card(D: dict) -> str:
    P = D["papeis"]
    hz = [k for k, _ in HORIZ]
    ces = D["cesta"]

    def tile_cesta():
        out = ""
        for k in hz:
            c = ces[k]
            a = (c["ret"] - c["ib"]) if (c["ret"] is not None and c["ib"] is not None) else None
            out += (f'<span data-h="{k}"{" hidden" if k != "1M" else ""}><b class="{_cls(a)}">{_p(a)}</b> vs Ibov'
                    f'<small>cesta {_p(c["ret"])} · Ibov {_p(c["ib"])} · {c["acima"]} de {c["n"]} acima</small></span>')
        return out

    sm = D["score_medio"]
    tiles = (f'<div class="tiles"><div class="tile"><div class="l">Cobertura BR (pesos iguais)</div><div class="v cz">{tile_cesta()}</div></div>'
             f'<div class="tile"><div class="l">Sensibilidade ao DI</div><div class="v {_cls(D["di_cesta"])}">{"—" if D["di_cesta"] is None else f"{D["di_cesta"]:+.1f}%"}</div>'
             f'<div class="d">por +100 bp no DI 1 ano · DI {D["di"][1]:.2f}% ({(D["di_1m"] or 0) * 100:+.0f} bp em 1M)</div></div>'
             f'<div class="tile"><div class="l">Score de revisões</div><div class="v {_cls(sm)}">{"—" if sm is None else f"{sm:+.0f}"}</div>'
             f'<div class="d">média dos papéis · −100 a +100</div></div></div>') if D.get("di") else ""
    seletor = '<div class="filtro hz">' + "".join(f'<button type="button" data-hz="{k}"{" class=on" if k == "1M" else ""}>{k}</button>' for k in hz) + "</div>"
    cab = '<div class="cr cab"><span>Papel</span><span>Retorno · α vs índice</span><span>P/L</span><span>Casas</span><span>Rev.</span></div>'

    def linha(p):
        rets = "".join(f'<span data-h="{k}"{" hidden" if k != "1M" else ""}><b class="{_cls(p["rets"].get(k))}">{_p(p["rets"].get(k))}</b> '
                       f'<small class="{_cls((p["rets"].get(k) or 0) - (p["ib"].get(k) or 0)) if p["rets"].get(k) is not None else ""}">α {_p((p["rets"][k] - p["ib"][k]) if (p["rets"].get(k) is not None and p["ib"].get(k) is not None) else None)}</small></span>'
                       for k in hz)
        b = p["baldes"]
        casas = " ".join(f'{b[x]}{ROT_CURTO[x]}' for x in ("compra", "neutro", "venda") if b[x]) or "—"
        sc = p["score"]
        scc = "sp" if (sc or 0) >= 10 else "sn" if (sc or 0) <= -10 else "s0"
        pl = p["pl"]
        hoje_rel = any(r["data"] == date.today().isoformat() for r in (p.get("rels") or {}).get("empresa", []))
        marca = '<i class="relhj" title="relatório hoje"></i>' if hoje_rel else ""
        return (f'<details class="cob"><summary class="cr"><span class="tk">{_e(p["tk"])}{marca}</span><span>{rets}</span>'
                f'<span>{_x(pl["hoje"])}</span><span class="mut">{casas}</span><span class="sc {scc}">{"—" if sc is None else f"{sc:+.0f}"}</span></summary>'
                f'{detalhe(p)}</details>')

    def detalhe(p):
        o = [f'<p class="cnome">{_e(p["nome"])} · {_e(p["setor"])} · preço {_e(p.get("moeda") or "R$")} {p["preco"]:.2f}'
             + (f' · comparado com o {_e(p["bench"])}' if p.get("mercado") != "br" else "") + '</p>' if p.get("preco") else f'<p class="cnome">{_e(p["nome"])}</p>']
        o.append(bloco_movimento(p))
        d = p["dec"]
        if d:
            tot = abs(d["eps"]) + abs(d["pl"]) + abs(d["prov"]) or 1
            barra = "".join(f'<i style="width:{abs(v) / tot * 100:.0f}%;background:var(--{c})" title="{t}"></i>'
                            for v, c, t in ((d["eps"], "up" if d["eps"] >= 0 else "dn", "lucro esperado"), (d["pl"], "up" if d["pl"] >= 0 else "dn", "múltiplo"), (d["prov"], "s1", "proventos")))
            o.append(f'<h4>Retorno em 3 meses (desde {d["desde"][8:]}/{d["desde"][5:7]}) = lucro esperado + múltiplo + proventos</h4>'
                     f'<div class="dbar">{barra}</div><p class="dlin"><span class="{_cls(d["eps"])}">lucro 12m {_p(d["eps"])}</span> · '
                     f'<span class="{_cls(d["pl"])}">P/L {_p(d["pl"])}</span> · proventos {_p(d["prov"])} = <b class="{_cls(d["total"])}">{_p(d["total"])}</b></p>')
        bd = p.get("bdr")
        if bd and bd.get("preco"):
            o.append(f'<h4>BDR na B3 (MT5 Genial)</h4><p class="dlin"><b>{_e(bd["sym"])}</b> R$ {bd["preco"]:.2f} · '
                     + (f'<span class="{_cls(bd["var"])}">{_p(bd["var"])}</span> no dia · {_e(bd["hora"])}' if bd.get("negocia", True)
                        else f'sem negócio desde {_e(bd["hora"][:5])} · negociação desativada no servidor da Genial') + '</p>')
        elif p.get("mercado") != "br":
            o.append('<p class="nota">Sem BDR na B3 (ou o MT5 estava fechado na última atualização).</p>')
        pl = p["pl"]
        if pl["hoje"] and pl.get("fonte") == "JPM":
            o.append(f'<h4>P/L {"12m à frente" if p.get("br", True) and pl.get("desde") is None and p["tk"][-1:].isdigit() else date.today().year + 1} (JPM, levado ao preço de hoje)</h4><p class="dlin"><b>{_x(pl["hoje"])}</b> · '
                     'sem série histórica (o guia do BTG não cobre); decomposição do retorno indisponível.</p>')
        elif pl["hoje"]:
            if pl["min"] and pl["max"] and pl["max"] > pl["min"]:
                pos = (pl["hoje"] - pl["min"]) / (pl["max"] - pl["min"]) * 100
                med = (pl["media"] - pl["min"]) / (pl["max"] - pl["min"]) * 100
                faixa = (f'<div class="faixa"><i class="med" style="left:{med:.0f}%"></i><i class="hoje" style="left:{pos:.0f}%"></i></div>'
                         f'<p class="dlin"><span>mín {_x(pl["min"])}</span> · média {_x(pl["media"])} · máx {_x(pl["max"])} · hoje <b>{_x(pl["hoje"])}</b></p>')
            else:
                faixa = ""
            o.append(f'<h4>P/L 12m à frente contra a própria história (desde {pl["desde"][8:]}/{pl["desde"][5:7]}/{pl["desde"][2:4]})</h4>{faixa}'
                     + (f'<p class="dlin">revisão do lucro {date.today().year + 1} no guia do BTG em 1 mês: <span class="{_cls(p["rev1m"])}">{_p(p["rev1m"])}</span></p>' if p["rev1m"] is not None else ""))
        if p["beta"] is not None:
            bn, jr = p.get("bench") or "Ibovespa", p.get("juro")
            def sens(b, d):
                return f'beta {bn} {b:.2f}' + (f' · {jr} {d:+.1f}% por +100 bp' if (jr and d is not None) else "")
            o.append(f'<h4>Sensibilidade (regressão diária: {bn}{" e " + jr if jr else ""} juntos)</h4><p class="dlin">12 meses: {sens(p["beta"], p["di"])}'
                     + (f'<br>3 meses: {sens(p["beta63"], p["di63"])}' if p["beta63"] is not None else "") + "</p>")
        cs = sorted(p["casas"], key=lambda c: c.get("desde") or "", reverse=True)
        if cs:
            linhas = ""
            for c in cs:
                m = c["mudanca"]
                mud = []
                if m.get("rating"):
                    mud.append("upgrade" if m["rating"] == "upgrade" else "downgrade")
                if m.get("alvo") is not None:
                    mud.append(f'alvo {_p(m["alvo"], 0)}')
                elif m.get("alvo_dir"):
                    mud.append("alvo ↑" if m["alvo_dir"] > 0 else "alvo ↓")
                alvo = "—" if not c.get("alvo") else (f'{c.get("moeda") or "R$"} {c["alvo"]:.2f}' + (" (ADR)" if c.get("moeda") == "US$" else ""))
                ad = c.get("alvo_data") or ""
                MES = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
                pz = c.get("prazo")
                quando = (f'{ad[8:10]}/{ad[5:7]}/{ad[2:4]}' if ad else "sem data") + (" · 12 meses" if pz == "12m" else f' · para dez/{pz[2:]}' if pz else "")
                dt = c.get("desde") or c.get("data") or ""
                mud_txt = (", ".join(mud) + f' ({dt[8:10]}/{dt[5:7]})') if mud else "sem mudança"
                linhas += (f'<tr><td>{_e(c["casa"])}</td><td class="{ {"compra": "up", "venda": "dn"}.get(c.get("balde"), "")}">{_e(c.get("rotulo") or "—")}</td>'
                           f'<td>{_e(alvo)}<small class="adt">{_e(quando) if c.get("alvo") else ""}</small></td><td class="{_cls(c.get("upside"))}">{_p(c.get("upside"), 0)}</td>'
                           f'<td class="mut">{_e(mud_txt)}</td></tr>')
            sd = p["score_det"]
            o.append(f'<h4>Casas · alvo com a data em que foi fixado e o horizonte</h4><table class="ctab"><thead><tr><th>Casa</th><th>Rating</th><th>Alvo · data</th><th>Upside</th><th>Mudança</th></tr></thead>'
                     f'<tbody>{linhas}</tbody></table><p class="nota">Score {"—" if p["score"] is None else f"{p["score"]:+.0f}"}: em 30 dias, '
                     f'{sd["up"]} alvo(s) para cima, {sd["dn"]} para baixo, {sd["upg"]} upgrade(s), {sd["dng"]} downgrade(s), de {sd["n"]} casa(s) com informação'
                     + (f'; revisão de lucro 1M {_p(p["rev1m"])}' if p["rev1m"] is not None else "") + '.</p>')
        else:
            o.append('<p class="nota">Nenhum relatório de empresa com rating ou alvo identificado.</p>')
        o.append(bloco_lucros(p))
        o.append(bloco_relatorios(p))
        return "".join(o)

    def bloco_lucros(p):
        L = p.get("lucros") or {}
        lin = L.get("linhas") or []
        if not lin:
            return ('<h4>Lucro estimado por casa</h4><p class="nota">Nenhum modelo ou tabela de estimativas das casas para este papel '
                    '(JPM semanal; MS, GS e UBS pelos modelos em Excel).</p>')
        a0, a1 = L["a0"], L["a1"]

        def num(v, med):
            if v is None:
                return "—"
            return f"{v:.2f}" if med == "eps" else (f"{v / 1000:.1f} bi" if abs(v) >= 1000 else f"{v:.0f} mi")
        corpo = ""
        for l in sorted(lin, key=lambda x: x["data"], reverse=True):
            if l["rev"] is not None:
                rv = f'<span class="{_cls(l["rev"])}">{_p(l["rev"])}</span><small class="adt">vs {l["rev_de"][8:10]}/{l["rev_de"][5:7]}</small>'
            else:
                rv = f'<span class="mut">sem versão anterior</span><small class="adt">base desde {l["primeira"][8:10]}/{l["primeira"][5:7]}</small>'
            med = "EPS" if l["medida"] == "eps" else "lucro"
            corpo += (f'<tr><td>{_e(l["casa"])}<small class="adt">{med}{" " + _e(l["moeda"]) if l.get("moeda") else ""} · {l["data"][8:10]}/{l["data"][5:7]}</small></td>'
                      f'<td>{num(l["v0"], l["medida"])}</td><td><b>{num(l["v1"], l["medida"])}</b></td><td>{rv}</td></tr>')
        extra = []
        cons = L.get("consenso")
        if cons:
            extra.append(f'consenso Bloomberg (pela tabela do JPM, {cons["data"][8:10]}/{cons["data"][5:7]}): EPS {a0} {num(cons["v0"], "eps")} · {a1} <b>{num(cons["v1"], "eps")}</b>')
        fx = L.get("faixa")
        if fx:
            extra.append(f'EPS {a1} entre as casas: {fx[0]:.2f} a {fx[1]:.2f} (média {fx[2]:.2f}, dispersão {(fx[1] / fx[0] - 1) * 100:.0f}%)'
                         + (f'; média {_p(fx[2] / cons["v1"] - 1, 0)} contra o consenso' if cons and cons.get("v1") else ""))
        if p.get("rev1m") is not None:
            extra.append(f'guia do BTG: lucro {a1} {_p(p["rev1m"])} em 1 mês')
        return (f'<h4>Lucro estimado por casa ({a0} e {a1}) e última revisão de {a1}</h4><table class="ctab luc"><thead><tr><th>Casa</th>'
                f'<th>{a0}</th><th>{a1}</th><th>Revisão {a1}</th></tr></thead><tbody>{corpo}</tbody></table>'
                + "".join(f'<p class="dlin">{x}</p>' for x in extra))

    def bloco_movimento(p):
        m = p.get("mov") or {}
        if m.get("r1") is None:
            return ('<h4>Hoje</h4><p class="nota">Sem cotação de hoje ainda (pregão fechado ou o vigia não rodou).</p>'
                    if p.get("mercado") == "br" else "")
        bn = m.get("bench") or "índice"
        itens = [f'<b class="{_cls(m["r1"])}">{_p(m["r1"])}</b>']
        if m.get("ibov") is not None:
            itens.append(f'{_e(bn)} <span class="{_cls(m["ibov"])}">{_p(m["ibov"])}</span>')
        if m.get("alpha") is not None:
            z = m.get("z_alpha")
            itens.append(f'alfa{" pelo beta" if p.get("mercado") == "br" else ""} <span class="{_cls(m["alpha"])}">{m["alpha"] * 100:+.1f} pp</span>'
                         + (f' (z {z:+.1f})' if z is not None else ""))
        if m.get("setor_media") is not None:
            itens.append(f'setor na cobertura <span class="{_cls(m["setor_media"])}">{_p(m["setor_media"])}</span>')
        lin2 = ""
        if m.get("vrel") is not None:
            mi = lambda v: f"R$ {v / 1e6:.0f} mi" if v is not None else "—"
            lin2 = (f'<p class="dlin">volume {m["vrel"]:.1f}× a média: projetado {mi(m.get("fin_proj"))} contra média de 20 dias {mi(m.get("fin_med"))}</p>')
        pares = m.get("pares") or []
        lin3 = ('<p class="dlin">pares de fora: ' + " · ".join(f'{_e(n)} <span class="{_cls(v)}">{_p(v)}</span>' for n, _, v in pares) + '</p>') if pares else ""
        hora = f' (até {m["hora"]})' if m.get("hora") else ""
        return (f'<h4>Hoje{hora}</h4><p class="dlin">{" · ".join(itens)}</p>{lin2}{lin3}'
                + (f'<p class="dlin leit">{_e(m["leitura"])}</p>' if m.get("leitura") else ""))

    CASA_CURTA = {"Itaú BBA": "BBA", "Bradesco BBI": "BBI", "JPMorgan": "JPM", "Morgan Stanley": "MS", "Goldman Sachs": "GS",
                  "Santander": "Sant."}

    def bloco_relatorios(p):
        R = p.get("rels") or {}
        hj = date.today().isoformat()

        def lista(regs):
            out = ""
            for r in regs:
                quando = f'{r["data"][8:10]}/{r["data"][5:7]} ' + (r["hora"] or "s/ hora")
                sel = '<span class="novo">hoje</span>' if r["data"] == hj else ""
                out += (f'<li><small>{_e(quando)}</small><b>{_e(CASA_CURTA.get(r["casa"], r["casa"]))}</b>'
                        f'<small>{_e(r["titulo"][:120])}{sel}</small></li>')
            return out
        emp, setr = R.get("empresa") or [], R.get("setor") or []
        if not emp and not setr:
            return f'<h4>Relatórios em {X_DIAS} dias</h4><p class="nota">Nenhum relatório das casas coletadas.</p>'
        o = ""
        if emp:
            o += (f'<h4>Relatórios da empresa em {X_DIAS} dias ({R.get("empresa_n", len(emp))})</h4><ul class="lista rel">{lista(emp)}</ul>')
        if setr:
            o += (f'<h4>Do setor ({R.get("setor_n", len(setr))}, últimos {len(setr)})</h4><ul class="lista rel">{lista(setr)}</ul>')
        return o

    corpo = "".join(linha(p) for p in sorted(P, key=lambda p: (p["setor"] or "", p["tk"])))
    nota = ('<p class="nota">Retorno total (proventos reinvestidos) contra o índice do mercado de cada papel; α = diferença em p.p. '
            'Brasileiras: Ibovespa (já é de retorno total) e DI 1 ano. NU, XP e INTR: Ibovespa em US$ e DI 1 ano. V, MA e VZ: S&P 500 (só preço) e Treasury 10 anos. '
            'TEF: Euro Stoxx 50 (só preço), sem juro. Gringas: preço e proventos do Yahoo, P/L do JPM para o ano seguinte levado ao preço de hoje. '
            'Casas: C/N/V = ratings de compra, neutro e venda entre as casas com relatório de empresa identificado (BTG, Itaú BBA, BBI, JPM, MS, GS, UBS, Santander). '
            f'P/L e revisão de lucro: guia do BTG ({(D.get("guia") or "")[8:]}/{(D.get("guia") or "")[5:7]}). '
            'Score: alvos e ratings das casas (70%) e revisão de lucro (30%, média do guia do BTG em 1 mês e das revisões das casas em 30 dias). '
            'Lucro por casa: JPM pela tabela semanal do portal; MS, GS e UBS pelos modelos em Excel, lidos pelo Opus a cada versão nova '
            '(a revisão aparece quando chega a 2ª versão do modelo). '
            f'Hoje: variação no dia pelo vigia (B3, 5 em 5 min) e pelo Yahoo (gringas e pares, ~15 min de atraso). Relatórios: {X_DIAS} dias, todas as casas coletadas. '
            'Alvo em US$ (ADR) não tem upside contra o preço em reais. Toque no papel para abrir.</p>')
    evs = ""
    for e in D.get("eventos") or []:
        v = e["var"].get("ano1", e["var"].get("ano0"))
        r = e.get("relatorio") or {}
        evs += (f'<li><b>{_e(e["tk"])}</b> <span class="{_cls(v)}">{_p(v, 0) if v is not None else "n.s."}</span>'
                f'<small> {e["data"][8:]}/{e["data"][5:7]} · {_e(((r.get("empresa") or "") + ": " + (r.get("titulo") or ""))[:70]) if r else "sem relatório identificado"}</small></li>')
    revs = (f'<h3 class="sub">Maiores revisões de lucro do mês (guia do BTG, todo o Ibov)</h3><ul class="lista dupla">{evs}</ul>' if evs else "")
    # {{CONFERIDO}}: a hora entra depois do hash (pesquisa_cifrada), para só a hora mudar não recifrar nem publicar
    return (f'<section class="card"><h2>Cobertura<small>{{{{CONFERIDO}}}}</small></h2>{tiles}{seletor}{cab}{corpo}{revs}{nota}</section>')


def gera() -> str:
    return html_card(dados())


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    D = dados()
    for p in D["papeis"]:
        print(f'{p["tk"]:7s} 1M {_p(p["rets"].get("1M"))} α {_p((p["rets"].get("1M") or 0) - (p["ib"].get("1M") or 0))} | PL {_x(p["pl"]["hoje"])} | '
              f'beta {p["beta"] and round(p["beta"], 2)} DI {p["di"] and round(p["di"], 2)} | dec {p["dec"] and {k: round(v, 3) for k, v in p["dec"].items() if k != "desde"}} | '
              f'casas {p["baldes"]} score {p["score"]}')
    print("cesta", {k: (round(v["ret"] or 0, 4), round(v["ib"] or 0, 4), v["acima"]) for k, v in D["cesta"].items()}, "DI", D["di"], D["di_1m"], "di_cesta", D["di_cesta"])
