"""Gera output/monitor.html: resumo + uma aba por empresa (preço, eu vs consenso, revisões).

HTML autocontido: SVG inline gerado aqui, JS puro para hover/abas, sem CDN.
Templates usam .replace(sentinela) — não str.format (CSS/JS têm chaves).

    python build.py            # usa data/ + estimativas/ + consenso/
"""
from __future__ import annotations

import csv
import json
import math
import os
from datetime import date, datetime, timedelta

import config

MINHAS = config.ESTIMATIVAS / "minhas.csv"
CONS = config.CONSENSO / "consenso.csv"
SAIDA = config.OUTPUT / "monitor.html"

# Paleta (dataviz/references/palette.md): Minha = slot 1 azul, Consenso = slot 2 laranja.
COR = {"minha": "var(--s1)", "cons": "var(--s2)"}


# ----------------------------------------------------------------------------- utils
def _f(x) -> float | None:
    try:
        return float(x) if x not in (None, "") else None
    except (TypeError, ValueError):
        return None


def num(x, dec=1, pref="", suf="") -> str:
    """pt-BR: 4.974,7"""
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "—"
    s = f"{x:,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{pref}{s}{suf}"


def pct(x, dec=1, sinal=True) -> str:
    if x is None:
        return "—"
    s = num(x * 100, dec, suf="%")
    return ("+" + s) if (sinal and x > 0) else s


def dlt_cls(x) -> str:
    if x is None:
        return ""
    return "up" if x > 0 else ("dn" if x < 0 else "")


def le_csv(p) -> list[dict]:
    if not p.exists():
        return []
    with p.open(encoding="utf-8", newline="") as fh:
        rows = []
        for r in csv.DictReader(fh):
            if not r.get("ticker"):
                continue
            for k in ("receita", "ebitda", "lucro", "eps", "target"):
                r[k] = _f(r.get(k))
            r["ano"] = int(r["ano"])
            r["n_analistas"] = int(r["n_analistas"]) if r.get("n_analistas") else None
            rows.append(r)
        return rows


def ultima(rows: list[dict], tk: str, ano: int, prefer: tuple[str, ...] = ()) -> dict | None:
    """Última estimativa (por data) do ticker/ano; se `prefer` dado, prioriza essas fontes."""
    c = [r for r in rows if r["ticker"] == tk and r["ano"] == ano and any(v is not None for v in (r["lucro"], r["eps"], r["target"]))]
    if not c:
        return None
    for p in prefer:
        cp = [r for r in c if r["fonte"].startswith(p)]
        if cp:
            return max(cp, key=lambda r: r["data"])
    return max(c, key=lambda r: r["data"])


def ticks(lo: float, hi: float, n=5, from_zero=False) -> list[float]:
    if hi <= lo:
        hi = lo + 1
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(s * mag for s in (1, 2, 2.5, 5, 10) if s * mag >= raw)
    t0 = (math.floor if from_zero else math.ceil)(lo / step) * step
    out, t = [], t0
    while t <= hi + 1e-9:
        out.append(round(t, 6))
        t += step
    return out


# ----------------------------------------------------------------------------- charts
def mt5_intraday(ticker: str, dias_1m: int = 5, dias_5m: int = 21, escala: float = 1.0) -> dict[str, list[list]] | None:
    """Séries alternativas de preço a partir das barras de 1 min do MT5 (data/mt5/m1/{T}_{ano}.csv.gz, só neste PC):
    {"5 min": últimos `dias_5m` pregões reamostrados a 5 min (fechamento), "1 min": últimos `dias_1m` pregões}. None se não há arquivo.
    Preços de ações no MT5 vêm ajustados por proventos; para índices (IBOV) são os próprios pontos."""
    import csv, gzip
    p = config.DATA / "mt5" / "m1" / f"{ticker}_{date.today().year}.csv.gz"
    if not p.exists():                       # fora deste PC (GitHub Actions): usa o extrato publicado pela janela mt5
        pj = config.DATA / "mt5_intraday.json"
        res = None
        if pj.exists():
            J = json.loads(pj.read_text(encoding="utf-8"))
            if ticker in J:
                res = {k: [[h, v * escala] for h, v in pts] for k, pts in J[ticker].items()}
        return _mescla_intraday_hoje(ticker, res, escala)
    with gzip.open(p, "rt", encoding="utf-8", newline="") as fh:
        rows = [(r["hora"], float(r["fechamento"]) * escala) for r in csv.DictReader(fh) if r.get("hora")]
    if not rows:
        return _mescla_intraday_hoje(ticker, None, escala)
    dias = sorted({h[:10] for h, _ in rows})
    d1, d5 = set(dias[-dias_1m:]), set(dias[-dias_5m:])
    m1 = [[h, v] for h, v in rows if h[:10] in d1]
    m5, ult = [], None
    for h, v in rows:                              # 5 min = fechamento da última barra de cada balde de 5 minutos
        if h[:10] not in d5:
            continue
        chave = h[:14] + str(int(h[14:16]) // 5)
        if chave == ult:
            m5[-1] = [h, v]
        else:
            m5.append([h, v]); ult = chave
    return _mescla_intraday_hoje(ticker, {"5 min": m5, "1 min": m1}, escala)


def _nota_intraday_hoje() -> str:
    """Complemento do tooltip do chip 'hoje': hora da última barra e, se o Ibovespa de hoje veio do futuro (IND$), avisa."""
    ph = config.DATA / "intraday_hoje.json"
    if not ph.exists():
        return ""
    try:
        J = json.loads(ph.read_text(encoding="utf-8"))
    except Exception:
        return ""
    nota = f" · última barra {J.get('hora', '')[11:]}"
    if (J.get("proxy") or {}).get("IBOV"):
        px = J["proxy"]["IBOV"]
        nota += (" · Ibovespa de hoje = BOVA11 reescalado em pontos (o índice à vista não tem barras no MT5)" if px == "BOVA11"
                 else f" · Ibovespa de hoje = futuro {px} (o índice à vista não tem barras no MT5)")
    return nota


def _comp_tempo_real(C: dict) -> dict:
    """Sobrepõe ao ibov_comp.json os preços do vigia (data/alertas_tempo_real.json, a cada 5 min no pregão): viram o
    último ponto intraday de cada papel (C["intraday"]), que a decomposição, os setores e o painel de papéis usam como
    ponto provisório de hoje. Só quando o arquivo é de hoje e mais novo que a cotação já gravada (Yahoo, com atraso)."""
    ptr = config.DATA / "alertas_tempo_real.json"
    if not ptr.exists():
        return C
    try:
        TR = json.loads(ptr.read_text(encoding="utf-8"))
    except Exception:
        return C
    if TR.get("hora", "")[:10] != date.today().isoformat():
        return C
    intr = C.setdefault("intraday", {})
    n = 0
    for cod, q in (TR.get("papeis") or {}).items():
        if not q.get("preco") or not q.get("hora"):
            continue
        atual = intr.get(cod) or {}
        if atual.get("hora", "") < q["hora"]:
            intr[cod] = {"preco": q["preco"], "data": q["hora"][:10], "hora": q["hora"], "fonte": "vigia"}
            n += 1
    C["tempo_real"] = TR["hora"] if n else C.get("tempo_real")
    return C


def _ntnb_laptop(M: dict) -> dict:
    """NTN-B (curva de hoje, 2035 e duration 10a) calculada no LAPTOP (tesouro_local.py -> data/tesouro_ntnb.json). O Tesouro
    Transparente derruba a conexão do runner do GitHub (30/11/2026: "connection reset"); o CSV de 15 MB ia no git só para
    contornar isso e congelou a série em 30/10. Vale a versão com o pregão mais recente (laptop ou runner)."""
    p = config.DATA / "tesouro_ntnb.json"
    try:
        T = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except (OSError, ValueError):
        return M
    ult = lambda s: (s[-1][0] if s else "")
    if T.get("ntnb_d10") and ult(T["ntnb_d10"]) >= ult(M.get("ntnb_d10") or []):
        M = dict(M)
        for k in ("ntnb", "ntnb_2035", "ntnb_d10"):
            if T.get(k):
                M[k] = T[k]
    return M


def _macro_tempo_real(M: dict) -> dict:
    """Ibovespa de hoje pelo vigia (data/intraday_hoje.json: BOVA11 reescalado ou IND$) sobre o macro.json: "Último",
    variação do dia e ponto provisório de hoje na série diária (gráfico do Painel, tabela e coluna Janela)."""
    M = _ntnb_laptop(M)
    ph = config.DATA / "intraday_hoje.json"
    if not ph.exists():
        return M
    try:
        J = json.loads(ph.read_text(encoding="utf-8"))
    except Exception:
        return M
    if J.get("data") != date.today().isoformat():
        return M
    bars = (J.get("series") or {}).get("IBOV") or []
    if not bars:
        return M
    hora, preco = bars[-1][0], float(bars[-1][1])
    hist = M.setdefault("hist", {}).get("Ibovespa") or []
    ant = [v for d, v in hist if d < J["data"] and v is not None]
    fech_ant = ant[-1] if ant else None
    mk = M.setdefault("mercado", {})
    q = dict(mk.get("Ibovespa") or {})
    q.update({"preco": preco, "hora": hora, "fech_anterior": fech_ant, "var_dia": (preco / fech_ant - 1) if fech_ant else q.get("var_dia"),
              "fonte": "vigia/" + ((J.get("proxy") or {}).get("IBOV") or "IBOV")})
    mk["Ibovespa"] = q
    if hist and hist[-1][0] < J["data"]:
        M["hist"]["Ibovespa"] = hist + [[J["data"], preco]]
    elif hist and hist[-1][0] == J["data"]:
        M["hist"]["Ibovespa"][-1] = [J["data"], preco]
    # Futuros da B3 pelo vigia (MT5, barras de 1 min): dólar mini (WDO$, pontos/1000 = R$/US$ do contrato), micro S&P 500
    # (WSP$) e cupom IPCA 2035 (DAPK35 = juro real, equivalente à NTN-B 2035). Variação do dia contra o D1 anterior do
    # próprio contrato. Entram no lugar do Yahoo (atrasado 15 min) enquanto a B3 estiver aberta.
    S, F = J.get("series") or {}, J.get("fech_ant") or {}
    mt5_ok = set()
    for sym, nome, esc in (("WDO$", "USD/BRL", 1 / 1000), ("WSP$", "S&P 500", 1.0), ("DAPK35", "Juro real 2035 (DAP)", 1.0)):
        bars = S.get(sym) or []
        if not bars:
            continue
        h, v = bars[-1][0], float(bars[-1][1]) * esc
        fa = F.get(sym)
        fa = float(fa) * esc if fa else None
        q = dict(mk.get(nome) or {})
        q.update({"preco": v, "hora": h, "fech_anterior": fa, "var_dia": (v / fa - 1) if fa else q.get("var_dia"), "fonte": "vigia/" + sym})
        mk[nome] = q
        mt5_ok.add(nome)
        hs = M["hist"].get(nome)
        if hs:
            if hs[-1][0] < J["data"]:
                M["hist"][nome] = hs + [[J["data"], v]]
            elif hs[-1][0] == J["data"]:
                M["hist"][nome][-1] = [J["data"], v]
        if sym == "DAPK35":
            n35 = M.get("ntnb_2035") or []
            if n35 and n35[-1][0] < J["data"]:
                M["ntnb_2035"] = n35 + [[J["data"], v]]
    M["_mt5_ok"] = sorted(mt5_ok)
    # demais variáveis do Painel (Brent, VIX, Treasury e o que o MT5 não cobriu): cotação do Yahoo na hora do build (o build
    # roda a cada 5 min no pregão pelo push do vigia), com ponto provisório de hoje na série diária; falha de rede = mantém o que havia
    try:
        _mercado_yahoo_tempo_real(M)
    except Exception as e:
        print(f"  tempo real (Yahoo): {e}", file=sys.stderr)
    return M


def _mercado_yahoo_tempo_real(M: dict, budget_s: float = 12.0) -> None:
    from concurrent.futures import ThreadPoolExecutor, wait
    from fontes import yahoo
    hoje = date.today().isoformat()
    alvos = {n: s for n, s in getattr(config, "MERCADO", {}).items() if n != "Ibovespa" and n in M.get("hist", {}) and n not in set(M.get("_mt5_ok") or [])}
    if not alvos:
        return
    with ThreadPoolExecutor(max_workers=len(alvos)) as ex:
        futs = {ex.submit(yahoo.intraday, s): n for n, s in alvos.items()}
        wait(futs, timeout=budget_s)
        for f, n in futs.items():
            if not f.done():
                continue
            try:
                q = f.result()
            except Exception:
                continue
            if not q or not q.get("preco") or not q.get("hora") or q["hora"][:10] != hoje:
                continue
            hist = M["hist"].get(n) or []
            ant = [v for d, v in hist if d < hoje and v is not None]
            fech_ant = q.get("fech_anterior") or (ant[-1] if ant else None)
            mk = M.setdefault("mercado", {})
            qq = dict(mk.get(n) or {})
            qq.update({"preco": q["preco"], "hora": q["hora"], "fech_anterior": fech_ant,
                       "var_dia": (q["preco"] / fech_ant - 1) if fech_ant else qq.get("var_dia"), "fonte": "yahoo/build"})
            mk[n] = qq
            if hist and hist[-1][0] < hoje:
                M["hist"][n] = hist + [[hoje, float(q["preco"])]]
            elif hist and hist[-1][0] == hoje:
                M["hist"][n][-1] = [hoje, float(q["preco"])]


def _tempo_real_papeis() -> dict:
    """{cod: {preco, hora}} do vigia (data/alertas_tempo_real.json) se for de hoje; senão {}."""
    ptr = config.DATA / "alertas_tempo_real.json"
    if not ptr.exists():
        return {}
    try:
        TR = json.loads(ptr.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if TR.get("hora", "")[:10] != date.today().isoformat():
        return {}
    out = {c: {"preco": q["preco"], "hora": q["hora"]} for c, q in (TR.get("papeis") or {}).items() if q.get("preco") and q.get("hora")}
    # reserva: última barra de 1 min de data/intraday_hoje.json (cobertura fora do índice, ex.: SAUD3)
    ph = config.DATA / "intraday_hoje.json"
    if ph.exists():
        try:
            J = json.loads(ph.read_text(encoding="utf-8"))
            if J.get("data") == date.today().isoformat():
                for c, bars in (J.get("series") or {}).items():
                    if bars and c not in out and c not in ("IBOV", "WDO$"):
                        out[c] = {"preco": float(bars[-1][1]), "hora": bars[-1][0]}
        except Exception:
            pass
    return out


def _serie_com_hoje(tk: str, serie: list) -> list:
    """Série diária [[data, fechamento], ...] com o ponto provisório de hoje (preço do vigia), se houver e for mais novo."""
    q = _tempo_real_papeis().get(tk)
    pts = [[d, v] for d, v in serie]
    if q and pts and q["hora"][:10] > pts[-1][0]:
        pts.append([q["hora"][:10], float(q["preco"])])
    return pts


def _mercado_tickers_tempo_real(mercado: dict) -> dict:
    """Cotação intraday dos papéis da cobertura pelo vigia (mais nova que a do Yahoo agendado): preço, hora e fechamento
    anterior (COTAHIST) — alimenta o preço/variação do dia e o ponto de hoje no gráfico de preço (svg_preco)."""
    TR = _tempo_real_papeis()
    if not TR:
        return mercado
    from fontes import b3 as _b3
    for tk in config.UNIVERSO:
        q = TR.get(tk)
        if not q:
            continue
        t = mercado.setdefault("tickers", {}).setdefault(tk, {})
        atual = t.get("intraday") or {}
        if (atual.get("hora") or "") >= q["hora"]:
            continue
        s = _b3.serie(tk)
        ant = [v for d, v in s if d < q["hora"][:10]]
        t["intraday"] = {**atual, "preco": q["preco"], "hora": q["hora"], "fech_anterior": ant[-1] if ant else atual.get("fech_anterior"), "fonte": "vigia"}
    return mercado


_DI_CACHE: dict = {}


def _di_dados() -> dict:
    """Curva DI do vigia (data/di_curva.json) + séries diárias dos vértices de 10 e 1 ano (data/di_hist.json) com o ponto
    provisório de hoje pela fotografia. {snap, v, s10, s1}; vazio se não há dados."""
    if _DI_CACHE:
        return _DI_CACHE
    from fontes import di as _di
    snap = {}
    if _di.ARQ.exists():
        try:
            snap = json.loads(_di.ARQ.read_text(encoding="utf-8"))
        except Exception:
            snap = {}
    v = snap.get("vertices") or {}
    s10, s1 = _di.serie_vertice(10), _di.serie_vertice(1)
    hoje = (snap.get("hora") or "")[:10]
    for s, k in ((s10, "10a"), (s1, "1a")):
        if v.get(k) and hoje and (not s or s[-1][0] < hoje):
            s.append([hoje, v[k]["taxa"]])
        elif v.get(k) and hoje and s and s[-1][0] == hoje:
            s[-1] = [hoje, v[k]["taxa"]]
    _DI_CACHE.update({"snap": snap, "v": v, "s10": s10, "s1": s1})
    return _DI_CACHE


def _graficos_di(S1: str, S2: str, MUT: str) -> tuple[str, str]:
    """(curva DI de hoje vs ANBIMA, DI 10 anos e 1 ano no tempo) para a grade do Painel."""
    from fontes import di as _di
    D = _di_dados()
    snap, v = D["snap"], D["v"]
    cs = snap.get("contratos") or []
    liq = set(v.get("_contratos") or [])
    pts = [[c["venc"], c["taxa"], c.get("negocios")] for c in cs if c.get("taxa") and c["cod"] in liq]
    series = []
    if pts:
        series.append((f"DI {snap.get('hora', '')[11:]}", S1, pts))
        # pregão anterior: fechamento D1 dos mesmos contratos (data/di_hist.json) e Δ por vértice no título
        d_ant, v_ant = _di.vertices_anterior((snap.get("hora") or "")[:10] or None, contratos_base=list(liq))
        if d_ant and _di.HIST.exists():
            try:
                Hd = json.loads(_di.HIST.read_text(encoding="utf-8")).get(d_ant) or {}
            except Exception:
                Hd = {}
            pts_ant = [[c["venc"], Hd.get(c["cod"]), None] for c in cs if c["cod"] in liq and Hd.get(c["cod"])]
            refs_el, suf_el = _series_eleicao(_di.HIST, cs, liq, d_ant, MUT)
            if len(pts_ant) >= 2:
                series.append((f"DI {d_ant[8:10]}/{d_ant[5:7]}{suf_el}", S2, pts_ant))
            series += refs_el
        deltas = [f"{k[:-1]}a {'+' if (v['taxa'] - v_ant[k]) >= 0 else ''}{(v['taxa'] - v_ant[k]) * 100:.0f}" for k, v in v.items()
                  if not k.startswith("_") and isinstance(v, dict) and v_ant.get(k) and k in ("1a", "2a", "5a", "10a")]
    else:
        deltas = []
    da, pre = _di.anbima_pre()
    if pre:
        hoje = date.today()
        series.append((f"ANBIMA {da[8:]}/{da[5:7]}", MUT, [[(hoje + timedelta(days=round(d * 365.25 / 252))).isoformat(), t, None] for d, t in sorted(pre) if d <= 3400]))
    if series:
        g = svg_linhas("painel-di-curva", series, 2, suf="%", W=540, H=130, gap=5000,
                       titulo=f"Curva DI (MT5, contratos líquidos) vs pregão anterior e ANBIMA (pré)" + (f" · Δ bps: {' · '.join(deltas)}" if deltas else ""), extras=["negócios"])
        g = g.replace('<div class="janela" data-for="painel-di-curva">', '<div class="janela" data-for="painel-di-curva" style="display:none">')
        g = g.replace('id="painel-di-curva"', 'id="painel-di-curva" data-nosel="1"')   # eixo x = vencimentos
    else:
        g = '<div class="empty small">Curva DI: o vigia grava data/di_curva.json no pregão (MT5).</div>'
    if D["s10"]:
        g10 = svg_linhas("painel-di10", [("DI 10 anos", S1, D["s10"]), ("DI 1 ano", S2, D["s1"])], 2, suf="%", W=260, H=130, ini=5,
                         titulo="DI 10 anos e 1 ano (MT5; vértices de prazo constante, flat-forward)")
    else:
        g10 = '<div class="empty small">Histórico do DI: rode <code>python coletar.py --janela mt5</code>.</div>'
    return g, g10


_DAP_CACHE: dict = {}

# Referência temporária nas curvas DI e DAP: fechamentos da véspera e do dia seguinte ao 1º turno (04/10/2026), em
# tracejado fino. O foco segue d0 vs d-1; apagar esta lista (ou esvaziá-la) quando a referência deixar de interessar.
REFS_ELEICAO = [("pré-1º turno 02/10", "2026-10-02", "stroke-dasharray:2 3;stroke-width:1;opacity:.85"),
                ("pós-1º turno 05/10", "2026-10-05", "stroke-dasharray:6 3;stroke-width:1;opacity:.85")]


def _series_eleicao(hist, cs: list[dict], liq: set, d_ant: str | None, cor: str, campo_extra: str | None = None) -> tuple[list, str]:
    """Séries tracejadas das datas em REFS_ELEICAO a partir do histórico D1 (di_hist/dap_hist), nos contratos líquidos de hoje.
    Devolve (séries, sufixo para o rótulo da série d-1 quando d-1 coincide com uma das datas, p/ não duplicar a linha)."""
    out, suf = [], ""
    try:
        H = json.loads(hist.read_text(encoding="utf-8"))
    except Exception:
        return out, suf
    for nome, d, estilo in REFS_ELEICAO:
        if d == d_ant:
            suf = f" ({nome.rsplit(' ', 1)[0]})"   # "DI 05/10 (pós-1º turno)"
            continue
        Hd = H.get(d) or {}
        pts = [[c["venc"], Hd.get(c["cod"]), None] + ([campo_extra] if campo_extra else []) for c in cs if c["cod"] in liq and Hd.get(c["cod"])]
        if len(pts) >= 2:
            out.append((nome, cor, pts, estilo))
    return out, suf


def _dap_dados() -> dict:
    """Curva de juro real do vigia (data/dap_curva.json, futuros DAP de cupom de IPCA) + séries diárias dos vértices de
    10 e 5 anos (data/dap_hist.json) com o ponto provisório de hoje pela fotografia. {snap, v, s10, s5}; vazio se não há."""
    if _DAP_CACHE:
        return _DAP_CACHE
    from fontes import dap as _dap
    snap = {}
    if _dap.ARQ.exists():
        try:
            snap = json.loads(_dap.ARQ.read_text(encoding="utf-8"))
        except Exception:
            snap = {}
    v = snap.get("vertices") or {}
    s10, s5 = _dap.serie_vertice(10), _dap.serie_vertice(5)
    hoje = (snap.get("hora") or "")[:10]
    for s, k in ((s10, "10a"), (s5, "5a")):
        if v.get(k) and hoje and (not s or s[-1][0] < hoje):
            s.append([hoje, v[k]["taxa"]])
        elif v.get(k) and hoje and s and s[-1][0] == hoje:
            s[-1] = [hoje, v[k]["taxa"]]
    _DAP_CACHE.update({"snap": snap, "v": v, "s10": s10, "s5": s5})
    return _DAP_CACHE


def _graficos_dap(S1: str, S2: str, MUT: str) -> tuple[str, str]:
    """(curva de juro real de hoje vs pregão anterior e ANBIMA IPCA+, juro real 10 e 5 anos no tempo) para a grade do
    Painel — a mesma leitura da curva DI, em cima dos DAP (cupom de IPCA = NTN-B sintética)."""
    from fontes import dap as _dap
    D = _dap_dados()
    snap, v = D["snap"], D["v"]
    cs = snap.get("contratos") or []
    liq = set(v.get("_contratos") or [])
    pts = [[c["venc"], c["taxa"], c.get("negocios"), c.get("origem")] for c in cs if c.get("taxa") and c["cod"] in liq]
    series = []
    deltas = []
    if pts:
        series.append((f"DAP {snap.get('hora', '')[11:]}", S1, pts))
        d_ant, v_ant = _dap.vertices_anterior((snap.get("hora") or "")[:10] or None, contratos_base=list(liq))
        if d_ant and _dap.HIST.exists():
            try:
                Hd = json.loads(_dap.HIST.read_text(encoding="utf-8")).get(d_ant) or {}
            except Exception:
                Hd = {}
            pts_ant = [[c["venc"], Hd.get(c["cod"]), None, "D1"] for c in cs if c["cod"] in liq and Hd.get(c["cod"])]
            refs_el, suf_el = _series_eleicao(_dap.HIST, cs, liq, d_ant, MUT, campo_extra="ref")
            if len(pts_ant) >= 2:
                series.append((f"DAP {d_ant[8:10]}/{d_ant[5:7]}{suf_el}", S2, pts_ant))
            series += refs_el
        deltas = [f"{k[:-1]}a {'+' if (v['taxa'] - v_ant[k]) >= 0 else ''}{(v['taxa'] - v_ant[k]) * 100:.0f}" for k, v in v.items()
                  if not k.startswith("_") and isinstance(v, dict) and v_ant.get(k) and k in ("2a", "5a", "10a", "20a")]
    da, ipca = _dap.anbima_ipca()
    if ipca:
        hoje = date.today()
        series.append((f"ANBIMA {da[8:]}/{da[5:7]}", MUT, [[(hoje + timedelta(days=round(d * 365.25 / 252))).isoformat(), t, None, "ETTJ"] for d, t in sorted(ipca) if 400 <= d <= 7700]))
    if series:
        g = svg_linhas("painel-dap-curva", series, 2, suf="%", W=540, H=130, gap=5000,
                       titulo="Curva de juro real (DAP = cupom de IPCA, MT5) vs pregão anterior e ANBIMA (IPCA+)" + (f" · Δ bps: {' · '.join(deltas)}" if deltas else ""),
                       extras=["negócios", "preço"])
        g = g.replace('<div class="janela" data-for="painel-dap-curva">', '<div class="janela" data-for="painel-dap-curva" style="display:none">')
        g = g.replace('id="painel-dap-curva"', 'id="painel-dap-curva" data-nosel="1"')   # eixo x = vencimentos
    else:
        g = '<div class="empty small">Curva de juro real: o vigia grava data/dap_curva.json no pregão (MT5).</div>'
    if D["s10"]:
        g10 = svg_linhas("painel-dap10", [("juro real 10 anos", S1, D["s10"]), ("juro real 5 anos", S2, D["s5"])], 2, suf="%", W=260, H=130, ini=5,
                         titulo="Juro real 10 e 5 anos (DAP, MT5; vértices de prazo constante, flat-forward)")
    else:
        g10 = '<div class="empty small">Histórico do juro real: rode <code>python coletar.py --janela mt5</code>.</div>'
    return g, g10


def _mescla_intraday_hoje(ticker: str, res: dict | None, escala: float = 1.0) -> dict | None:
    """Sobrepõe as barras de 1 min de HOJE publicadas pelo vigia (data/intraday_hoje.json, a cada 5 min no pregão) ao
    extrato: substitui o dia nas séries "1 min" e "5 min" (o extrato do MT5 só é regravado pela janela mt5)."""
    ph = config.DATA / "intraday_hoje.json"
    if not ph.exists():
        return res
    try:
        bars = (json.loads(ph.read_text(encoding="utf-8")).get("series") or {}).get(ticker)
    except Exception:
        bars = None
    if not bars:
        return res
    dd = str(bars[-1][0])[:10]
    res = res or {"5 min": [], "1 min": []}
    m1 = [p for p in res.get("1 min", []) if str(p[0])[:10] != dd] + [[h, v * escala] for h, v in bars]
    m5, ult = [p for p in res.get("5 min", []) if str(p[0])[:10] != dd], None
    for h, v in bars:
        chave = h[:14] + str(int(h[14:16]) // 5)
        if chave == ult:
            m5[-1] = [h, v * escala]
        else:
            m5.append([h, v * escala]); ult = chave
    return {"5 min": m5, "1 min": m1}


def svg_preco(cid: str, serie: list[tuple[str, float]], intraday: dict | None, alvos: dict[str, float | None], resol: dict | None = None) -> str:
    """Linha de preço (série única) + linhas de referência de target coloridas. Caso particular de svg_linhas."""
    if not serie:
        return '<div class="empty">Sem série de preço no cache. Rode <code>python coletar.py</code>.</div>'
    pts = [[d, v] for d, v in serie]
    if intraday and intraday.get("preco") and intraday.get("hora"):
        d = intraday["hora"][:10]
        if d > pts[-1][0]:
            pts.append([d, float(intraday["preco"])])
    refs = [("alvo meu" if k == "minha" else "alvo consenso", v, COR[k]) for k, v in alvos.items() if v]
    return svg_linhas(cid, [("Fechamento", "var(--s1)", pts)], 2, pref="R$ ", W=960, H=320, refs=refs, resol=resol)


def _xticks(d0: int, d1: int, X, y: float, largura: float = 900) -> list[str]:
    """Rótulos do eixo de datas: anos se a janela passa de 2 anos, senão meses. Passo dos anos cabe na largura."""
    a0, a1 = date.fromordinal(d0).year, date.fromordinal(d1).year
    out = []
    if a1 - a0 >= 2:
        passo = max(1, math.ceil(38 * (a1 - a0) / largura))
        for a in range(a0, a1 + 1):
            o = date(a, 1, 1).toordinal()
            if d0 <= o <= d1 and (a - a0) % passo == 0:
                out.append(f'<text class="tick" x="{X(o):.1f}" y="{y}" text-anchor="middle">{a}</text>')
    else:
        meses = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
        n_m = max(1, (d1 - d0) / 30.44)            # gráficos estreitos: pula meses (jan sempre fica) para os rótulos não se tocarem
        passo_m = next((p for p in (1, 2, 3, 4, 6) if p * largura / n_m >= 28), 12)
        for a in range(a0, a1 + 1):
            for m in range(1, 13):
                o = date(a, m, 1).toordinal()
                if d0 <= o <= d1 and (m - 1) % passo_m == 0:
                    out.append(f'<text class="tick" x="{X(o):.1f}" y="{y}" text-anchor="middle">{meses[m - 1] + ("/" + str(a)[2:] if m == 1 else "")}</text>')
    return out


def _trilhas(series_xy: list[list[tuple[float, float, bool]]]) -> list[list[tuple[float, float]]]:
    """Pontos amostrados (a cada ≤ 4 px) ao longo de cada linha desenhada; (x, y, liga_ao_anterior?)."""
    out = []
    for pts in series_xy:
        t, ant = [], None
        for x, y, liga in pts:
            if liga and ant:
                n = max(1, int(((x - ant[0]) ** 2 + (y - ant[1]) ** 2) ** 0.5 / 4))
                t += [(ant[0] + (x - ant[0]) * k / n, ant[1] + (y - ant[1]) * k / n) for k in range(1, n + 1)]
            else:
                t.append((x, y))
            ant = (x, y)
        out.append(t)
    return out


def _rotulos_livres(labels: list, refs_y: list[float], obst: list[list[float]], base: float, esq: float, dir_: float,
                    trilhas: list | None = None) -> tuple[list, list[float], list]:
    """Rótulos de fim de linha colocados um a um (mesma regra no JS, rotLivres): rótulos iguais no mesmo ponto viram um só;
    cada rótulo testa posições em volta do ponto (acima/abaixo à esquerda, à direita, depois afastando-se de 16 em 16 px):
    descarta as que cruzam linha de referência, saem da área ou colidem com título, rótulo de referência ou outro rótulo;
    entre as válidas, fica a de menor custo: linhas de série atravessadas (até 2) e distância ao ponto.
    labels = [[x, y, texto, acima?]]; obst = [[x0, x1, y0, y1]]; trilhas = pontos das linhas (_trilhas)."""
    uni, vistos = [], []
    for l in sorted(labels, key=lambda l: -l[0]):        # da direita para a esquerda: fica o rótulo do ponto mais à direita
        if not any(u[2] == l[2] and abs(u[0] - l[0]) < 30 and abs(u[1] - l[1]) < 10 for u in vistos):
            uni.append(l)
        vistos.append(l)
    uni.sort(key=lambda l: l[1])
    pos, ys, xs = [list(o) for o in obst], [], []
    for xl, yl, txt, acima in uni:
        w = 6.4 * len(txt) + 2
        L, R = (xl - 7 - w, xl - 7), (xl + 7, xl + 7 + w)
        if L[0] < esq:                                    # série que termina junto ao eixo y: rótulo à direita do ponto
            L = R
        par = lambda a, b: [a, b] if acima else [b, a]
        cands = [(L, y, 0) for y in par(yl - 8, yl + 15)] + [(R, yl + 4, 0)] + [(R, y, 0) for y in par(yl - 8, yl + 15)]
        for k in range(1, 6):
            cands += [(L, y, k) for y in par(yl - 8 - 16 * k, yl + 15 + 16 * k)]
        def cruza(x0, x1, y):
            n = 0
            for t in trilhas or []:
                if any(x0 - 1 <= px <= x1 + 1 and y - 12 <= py <= y + 3 and (px - xl) ** 2 + (py - yl) ** 2 > 49 for px, py in t):
                    n += 1
            return n
        melhor = None
        for i, ((x0, x1), y, k) in enumerate(cands):
            if y - 12 < 0 or y > base - 2 or x1 > dir_ or any(y - 12 < r < y + 3 for r in refs_y):
                continue
            if not all(p[1] <= x0 or p[0] >= x1 or p[3] <= y - 12 or p[2] >= y + 3 for p in pos):
                continue
            nota = min(cruza(x0, x1, y), 2) * 10 + i * 2 + 15 * k      # afastar-se do ponto custa mais que cruzar uma linha
            if melhor is None or nota < melhor[0]:
                melhor = (nota, x0, x1, y)
        _, x0, x1, y = melhor or (0, L[0], L[1], cands[0][1])
        pos.append([x0, x1, y - 12, y + 3])
        ys.append(y)
        xs.append((x0, "start") if x1 > xl else (x1, "end"))
    return uni, ys, xs


def _rotulos_coluna(col: list, base: float) -> tuple[list, list[float]]:
    """Rótulos das séries que terminam na borda direita, em coluna na margem direita (mesma regra no JS, rotColuna):
    cada um na altura do seu ponto, afastados no mínimo 14 px, bloco recentrado sobre os pontos e contido entre o topo e a base.
    Rótulos iguais no mesmo ponto viram um só."""
    uni = []
    for l in sorted(col, key=lambda l: l[1]):
        if not any(u[2] == l[2] and abs(u[1] - l[1]) < 10 for u in uni):
            uni.append(l)
    ys = [l[1] + 4 for l in uni]
    for i in range(1, len(ys)):
        ys[i] = max(ys[i], ys[i - 1] + 14)
    if ys:
        exc = sum(y - (l[1] + 4) for y, l in zip(ys, uni)) / len(ys)
        ys = [y - exc for y in ys]
        dy = max(0, 13 - ys[0]) - max(0, ys[-1] + max(0, 13 - ys[0]) - base)
        ys = [y + dy for y in ys]
    return uni, ys


def svg_linhas(cid: str, series: list[tuple[str, str, list[list]]], dec=1, pref="", suf="", W=470, H=220,
               refs: list[tuple[str, float]] | None = None, titulo: str = "",
               bandas: dict[int, list[list]] | None = None, extras: list[str] | None = None, ini: int = 0,
               curtas: bool = False, sombra_desde: str | None = None, gap: int = 45, livre: bool = False, coluna: bool = False,
               nominal: bool = False, resol: dict[str, list[list]] | None = None,
               ativos: list[str] | None = None, alts: dict[str, list[list]] | None = None, titulo_base: str = "",
               periodos: list[list[str]] | None = None, div: dict[str, list[list]] | None = None, medref: bool = False) -> str:
    """Gráfico de linhas genérico (1 a 4 séries), crosshair via JS. series = [(nome, cor_css, [[data, v, ...extras], ...])].
    bandas = {índice da série: [[data, mínimo, máximo], ...]} desenha a faixa sombreada na cor da série (formato mín–máx + média).
    extras = nomes dos campos adicionais de cada ponto (p[2:]), exibidos no tooltip.
    gap = lacuna máxima (dias) entre pontos ligados por linha; séries trimestrais precisam de gap maior (ex.: 120).
    livre = rótulos de fim de linha posicionados um a um (_rotulos_livres) em vez da pilha única à direita: para séries que
    terminam em datas diferentes ou convergem no mesmo valor.
    div = {ativo: [[data, divisor, data-base?], ...]} em degraus: ao trocar de ativo, o JS divide a série de preço pelo último
    divisor com data ≤ dia (P/VP = fechamento ÷ VPA do último balanço entregue); degrau com data-base anterior ao 1º preço é ignorado. medref = o JS recalcula a referência "mediana" da 1ª série.
    coluna = margem direita maior e rótulos das séries que terminam na borda em coluna à direita dos pontos (_rotulos_coluna);
    os demais seguem a regra livre. Para muitas séries que terminam juntas (a pilha acima dos pontos desalinha rótulo e série).
    nominal = série acumulada (ex.: fluxo): a janela rebaseia cada série em zero no seu início, então o rótulo de fim e a
    variação da seleção mostram o movimento NOMINAL do período (v1 − v0), não a variação percentual.
    resol = {"5 min": pts, "1 min": pts, ...}: séries alternativas da 1ª série em outra resolução (datas "AAAA-MM-DD HH:MM");
    o gráfico ganha o seletor "preço: diário / 5 min / 1 min" (JS troca a série e esconde os chips de janela no intraday).
    periodos = [[início, fim, rótulo], ...]: faixas verticais sombreadas atrás das linhas (ex.: recessões do CODACE)."""
    ML, MR, MT, MB = 56, 16, 22 if titulo else 12, 30
    if coluna:
        MR += 44
    estilos = [s[3] if len(s) > 3 else "" for s in series]          # 4º item opcional: estilo CSS extra da linha (referência tracejada fina)
    pares = [((s[0], s[1], [p for p in s[2] if p[1] is not None]), e) for s, e in zip(series, estilos)]
    estilos = [e for sr, e in pares if sr[2]]
    series = [sr for sr, e in pares if sr[2]]
    if not series:
        return f'<div class="empty small">{titulo or "Série"}: sem dados.</div>'
    d0 = min(datetime.fromisoformat(s[2][0][0]).toordinal() for s in series)
    d1 = max(datetime.fromisoformat(s[2][-1][0]).toordinal() for s in series)
    span = max(d1 - d0, 30)
    bandas = {k: [b for b in v if b[1] is not None and b[2] is not None] for k, v in (bandas or {}).items()}
    ys = [p[1] for s in series for p in s[2]] + [r[1] for r in (refs or []) if r[1] is not None] + [x for b in bandas.values() for _, lo_, hi_ in b for x in (lo_, hi_)]
    lo, hi = min(ys), max(ys)
    pad = (hi - lo) * 0.08 or abs(hi) * 0.05 or 1
    lo, hi = lo - pad, hi + pad
    yt = ticks(lo, hi, 4)
    X = lambda o: ML + (o - d0) / span * (W - ML - MR)
    Y = lambda v: MT + (hi - v) / (hi - lo) * (H - MT - MB)
    out = [f'<text class="sub" x="{ML}" y="12">{titulo}</text>'] if titulo else []
    for t in yt:
        if lo <= t <= hi:
            out.append(f'<line class="grid" x1="{ML}" x2="{W - MR}" y1="{Y(t):.1f}" y2="{Y(t):.1f}"/>'
                       f'<text class="tick" x="{ML - 6}" y="{Y(t) + 4:.1f}" text-anchor="end">{num(t if abs(t) > 1e-9 else 0.0, 0 if abs(t) >= 1000 else dec)}</text>')   # sem "-0,00"
    out += _xticks(d0, d1, X, H - 10, W - ML - MR)
    for p0, p1, rot in (periodos or []):           # faixas de período (recessões): atrás das linhas, rótulo só se couber
        a, b = max(datetime.fromisoformat(p0).toordinal(), d0), min(datetime.fromisoformat(p1).toordinal(), d1)
        if b > a:
            out.append(f'<rect class="rec" x="{X(a):.1f}" y="{MT}" width="{X(b) - X(a):.1f}" height="{H - MT - MB}"/>')
            if X(b) - X(a) >= 5.6 * len(rot) + 6:
                out.append(f'<text class="reclab" x="{(X(a) + X(b)) / 2:.1f}" y="{MT + 11}" text-anchor="middle">{rot}</text>')
    refs = [(r[0], r[1], r[2] if len(r) > 2 else "var(--mut)") for r in (refs or []) if r[1] is not None]
    itens = sorted(refs, key=lambda r: r[1])
    obst = [[ML, ML + 5.6 * len(titulo), 0, 16]] if titulo else []      # título e rótulos de referência: obstáculos p/ rótulos livres
    for i, (lab, v, cor) in enumerate(itens):
        abaixo = (i == 0 and len(itens) > 1 and abs(Y(itens[1][1]) - Y(v)) < 16) or (bool(titulo) and Y(v) - 15 < 16)   # colado no título: rótulo abaixo da linha
        esq = cor == "var(--mut)"          # referência neutra: rótulo à esquerda, longe dos rótulos de fim de linha
        if esq:
            obst.append([ML + 2, ML + 6 + 5.6 * len(lab), Y(v) + (1 if abaixo else -15), Y(v) + (15 if abaixo else -1)])
        out.append(f'<line class="ref" style="stroke:{cor}" x1="{ML}" x2="{W - MR}" y1="{Y(v):.1f}" y2="{Y(v):.1f}"/>'
                   f'<text class="reflab" x="{(ML + 4) if esq else (W - MR)}" y="{Y(v) + (12 if abaixo else -4):.1f}" text-anchor="{"start" if esq else "end"}">{lab}{"" if esq else (" " + pref + num(v, dec) + suf)}</text>')
    for k, b in bandas.items():
        if k < len(series) and b:
            cor = series[k][1]
            ida = " ".join(f"{'M' if i == 0 else 'L'}{X(datetime.fromisoformat(p[0]).toordinal()):.1f},{Y(p[2]):.1f}" for i, p in enumerate(b))
            volta = " ".join(f"L{X(datetime.fromisoformat(p[0]).toordinal()):.1f},{Y(p[1]):.1f}" for p in reversed(b))
            out.append(f'<path d="{ida} {volta} Z" style="fill:{cor};opacity:.13;stroke:none"/>')
    labels = []  # (xl, yl, texto, cor, acima?)
    for (n, cor, pts), estilo in zip(series, estilos):
        segs, prev = [], None                     # quebra a linha em lacunas > 45 dias (série sem título no prazo)
        for p in pts:
            o = datetime.fromisoformat(p[0]).toordinal()
            segs.append(f"{'L' if prev is not None and o - prev <= gap else 'M'}{X(o):.1f},{Y(p[1]):.1f}")
            prev = o
        out.append(f'<path class="line" style="stroke:{cor}{(";" + estilo) if estilo else ""}" d="{" ".join(segs)}"/>')
        xl, yl = X(datetime.fromisoformat(pts[-1][0]).toordinal()), Y(pts[-1][1])
        out.append(f'<circle class="dot" cx="{xl:.1f}" cy="{yl:.1f}" r="{2.5 if estilo else 4}" style="fill:{cor}"/>')
        # rótulo acima, salvo se a linha recente sobe até ele (então vai abaixo)
        rec = [p[1] for p in pts[-max(3, len(pts) // 12):]]
        acima = not (max(rec) > pts[-1][1] + (hi - lo) * 0.04)
        labels.append([xl, yl, f"{pref}{num(pts[-1][1], dec)}{suf}", acima])
    # afasta rótulos de séries que terminam juntas
    labels.sort(key=lambda l: l[1])
    trilhas = _trilhas([[(X(datetime.fromisoformat(p[0]).toordinal()), Y(p[1]), i > 0 and datetime.fromisoformat(p[0]).toordinal() - datetime.fromisoformat(pts[i - 1][0]).toordinal() <= gap)
                          for i, p in enumerate(pts)] for _, _, pts in series]) if (livre or coluna) else []
    if coluna:
        cl = [l for l in labels if l[0] >= W - MR - 10]
        cl, ys_c = _rotulos_coluna(cl, H - MB + 4)
        obst += [[l[0] + 9, l[0] + 11 + 6.4 * len(l[2]), y - 12, y + 3] for l, y in zip(cl, ys_c)]
        resto, ys_r, xs_r = _rotulos_livres([l for l in labels if l[0] < W - MR - 10], [Y(r[1]) for r in refs], obst, H - MB, ML + 2, W - 2, trilhas)
        labels, ys_lab, xs_lab = cl + resto, ys_c + ys_r, [(l[0] + 9, "start") for l in cl] + xs_r
    elif livre:
        labels, ys_lab, xs_lab = _rotulos_livres(labels, [Y(r[1]) for r in refs], obst, H - MB, ML + 2, W - 2, trilhas)
    else:
        ys_lab = []
        for xl, yl, txt, acima in labels:          # empilha de cima para baixo com folga mínima de 13px
            y = yl - 8 if acima else yl + 15
            if titulo and y - 12 < 16:             # não encosta no título: vai abaixo do ponto
                y = yl + 15
            if ys_lab and y < ys_lab[-1] + 17:
                y = ys_lab[-1] + 17
            ys_lab.append(y)
        # a pilha não invade o eixo x (séries que convergem no fim): sobe o conjunto até caber acima dos ticks
        if ys_lab and ys_lab[-1] > H - MB - 2:
            dy = ys_lab[-1] - (H - MB - 2)
            ys_lab = [y - dy for y in ys_lab]
        xs_lab = [(l[0] - 7, "end") for l in labels]
    for (xl, yl, txt, acima), y, (xt, anc) in zip(labels, ys_lab, xs_lab):
        out.append(f'<text class="endlab" x="{xt:.1f}" y="{y:.1f}" text-anchor="{anc}">{txt}</text>')
    hdots = "".join(f'<circle class="hdot" r="5" style="fill:{cor}"/>' for _, cor, _ in series)
    # dados completos para o renderizador JS (o seletor de janela redesenha o gráfico no navegador)
    def _r(p):   # 4 decimais bastam para qualquer série daqui; floats longos dobravam o tamanho do HTML (parse lento no celular)
        return [p[0]] + [(round(x, 4) if isinstance(x, float) else x) for x in p[1:]]
    data_js = json.dumps({"series": [{"n": n, "cor": c, "pts": [_r(p) for p in pts], "st": st} for (n, c, pts), st in zip(series, estilos)], "bandas": {str(k): [_r(p) for p in v] for k, v in bandas.items()},
                          "refs": [[r[0], r[1], r[2]] for r in refs], "pref": pref, "suf": suf, "dec": dec, "extras": extras or [],
                          "titulo": titulo, "W": W, "H": H, "ML": ML, "MR": MR, "MT": MT, "MB": MB, "gap": gap, "livre": livre, "coluna": coluna,
                          "nominal": nominal, "resol": resol or {}, "alts": alts or {}, "tituloBase": titulo_base, "periodos": periodos or [],
                          "div": div or {}, "medref": medref})
    anos_total = (d1 - d0) / 365.25
    ini = ini if (ini and ini < anos_total) else 0        # janela inicial (anos); 0 = máx
    chips = "".join(f'<button data-a="{a}"{" disabled" if a >= anos_total else ""}{" class=on" if a == ini else ""}>{a}a</button>' for a in ((2, 3, 5, 10) if curtas else (1, 2, 3, 5, 10)))
    if curtas:   # pregões (1, 5, 21), mês corrente, ano corrente e 12 meses (o Painel liga a decomposição do Ibovespa a esta mesma janela)
        # "hoje" (só onde há barras de 1 min): o gráfico vira o intraday do último pregão e a janela dos demais passa a 1 d
        chips = ((f'<button data-hoje="1" title="Barras de 1 minuto do último pregão (atualizadas pelo vigia a cada 5 min no pregão); os outros gráficos e a coluna Janela passam a 1 d{_nota_intraday_hoje()}">hoje</button>' if resol and "1 min" in resol else "")
                 + '<button data-d="1">1 d</button><button data-d="5">5 d</button><button data-d="21">21 d</button><button data-mtd="1">MTD</button><button data-ytd="1">YTD</button><button data-m="12">12 m</button>' + chips)
    sel_res = (f'<div class="resol" data-for="{cid}"><span>preço</span><button data-r="" class="on">diário</button>'
               + "".join(f'<button data-r="{k}">{k}</button>' for k in resol) + "</div>") if resol else ""
    if ativos:   # lista de ativos: o JS troca a 1ª série pelo escolhido (alts embutidos ou hist do #ibov-dados)
        sel_res = (f'<div class="resol" data-for="{cid}"><span>ativo</span><select class="ativo">'
                   + "".join(f'<option value="{a}"{" selected" if a == series[0][0] else ""}>{a}</option>' for a in ativos) + "</select></div>") + sel_res
    return f'''<div class="lin">{sel_res}<div class="janela" data-for="{cid}">{chips}<button data-a="0"{"" if ini else " class=on"}>máx</button></div><svg class="chart" id="{cid}" viewBox="0 0 {W} {H}" data-x0="{d0}" data-span="{span}" data-lo="{lo}" data-hi="{hi}" data-ini="{ini}"{f' data-desde="{sombra_desde}"' if sombra_desde else ""}
  data-ml="{ML}" data-mr="{MR}" data-mt="{MT}" data-mb="{MB}" data-w="{W}" data-h="{H}" role="img" aria-label="{titulo}">
  <g class="corpo">{"".join(out)}</g>
  <g class="hover" style="display:none"><line class="xh" y1="{MT}" y2="{H - MB}"/>{hdots}</g>
  <rect class="hit" x="{ML}" y="{MT}" width="{W - ML - MR}" height="{H - MT - MB}" fill="transparent"/>
  <script type="application/json" class="data">{data_js}</script>
</svg><div class="tip" id="{cid}-tip"></div></div>'''


def svg_curva(pontos: list[tuple[str, float]], titulo: str, suf="%", W=470, H=200) -> str:
    """Curva por vencimento (eixo x = ano do vencimento), pontos ligados, rótulo em cada ponto (poucos)."""
    ML, MR, MT, MB = 50, 16, 22, 30
    if not pontos:
        return f'<div class="empty small">{titulo}: sem dados.</div>'
    xs = [int(p[0][:4]) + (int(p[0][5:7]) - 1) / 12 for p in pontos]
    ys = [p[1] for p in pontos]
    x0, x1 = min(xs) - 1, max(xs) + 1
    lo, hi = min(ys) - 0.3, max(ys) + 0.3
    X = lambda x: ML + (x - x0) / (x1 - x0) * (W - ML - MR)
    Y = lambda v: MT + (hi - v) / (hi - lo) * (H - MT - MB)
    out = [f'<text class="sub" x="{ML}" y="12">{titulo}</text>']
    for t in ticks(lo, hi, 3):
        if lo <= t <= hi:
            out.append(f'<line class="grid" x1="{ML}" x2="{W - MR}" y1="{Y(t):.1f}" y2="{Y(t):.1f}"/><text class="tick" x="{ML - 6}" y="{Y(t) + 4:.1f}" text-anchor="end">{num(t, 1)}</text>')
    ux = -1e9
    for p, x in zip(pontos, xs):
        if X(x) - ux < 34:   # evita colisão de rótulos de vencimentos próximos
            continue
        ux = X(x)
        out.append(f'<text class="tick" x="{X(x):.1f}" y="{H - 10}" text-anchor="middle">{p[0][:4]}</text>')
    out.append('<path class="line" style="stroke:var(--s1)" d="%s"/>' % " ".join(f"{'M' if i == 0 else 'L'}{X(x):.1f},{Y(y):.1f}" for i, (x, y) in enumerate(zip(xs, ys))))
    for p, x, y in zip(pontos, xs, ys):
        out.append(f'<circle class="dot" data-tip="{p[0]}: {num(y, 2)}{suf}" cx="{X(x):.1f}" cy="{Y(y):.1f}" r="4" style="fill:var(--s1)"/>'
                   f'<text class="cap" x="{X(x):.1f}" y="{Y(y) - 9:.1f}" text-anchor="middle">{num(y, 2)}</text>')
    return f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="{titulo}">{"".join(out)}</svg>'


def svg_curva_ust(W=540, H=150, cab: bool = True) -> str:
    """Movimento da curva de Treasuries (U.S. Treasury, par yield): último dia contra 1 semana, 1 mês e 1 ano antes.
    Eixo x = prazos igualmente espaçados (1m … 30a); Δ em bps no tooltip de cada ponto e no título (2a, 10a, 30a vs 1 mês).
    cab=False omite título e legenda dentro do SVG (o mobile põe os dois em HTML, ver mobile.bloco_ust)."""
    from fontes import ust
    D = ust.ler()
    S = D.get("serie") or {}
    if len(S) < 260:
        return '<div class="empty small">Curva de Treasuries: rode a janela diária (U.S. Treasury).</div>'
    rot = D.get("rotulos") or ust.ROTULOS
    ds = list(S)
    d0 = ds[-1]
    def antes(dias):                                       # último dia com dado até d0 − dias
        alvo = (date.fromisoformat(d0) - timedelta(days=dias)).isoformat()
        return next((d for d in reversed(ds) if d <= alvo), None)
    S1, S2, S3, S4, MUT = "var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)", "var(--axis)"
    d_ant = ds[-2] if len(ds) > 1 else None                # dia anterior com dado (delta do dia)
    comp = [(antes(365), "1 ano", MUT, "stroke-dasharray:5 3;stroke-width:1.4"), (antes(30), "1 mês", S3, "stroke-width:1.4"),
            (antes(7), "1 semana", S2, "stroke-width:1.4"), (d_ant, "dia anterior", S4, "stroke-width:1.6;stroke-dasharray:4 3"), (d0, "hoje", S1, "stroke-width:2.4")]
    comp = [c for c in comp if c[0]]
    ys = [v for d, *_ in comp for v in S[d] if v is not None]
    lo, hi = min(ys) - 0.15, max(ys) + 0.15
    ML, MR, MT, MB = 34, 12, (36 if cab else 12), 20
    n = len(rot)
    X = lambda i: ML + i / (n - 1) * (W - ML - MR)
    Y = lambda v: MT + (hi - v) / (hi - lo) * (H - MT - MB)
    hoje = S[d0]; mes = S[antes(30)] if antes(30) else None; ant = S[d_ant] if d_ant else None
    def dbp(i, ref):
        return None if (ref is None or ref[i] is None or hoje[i] is None) else round((hoje[i] - ref[i]) * 100)
    i2, i10, i30 = rot.index("2a"), rot.index("10a"), rot.index("30a")
    deltas = " · ".join(f"{rot[i]} {dbp(i, mes):+d}" for i in (i2, i10, i30) if dbp(i, mes) is not None)
    deltas_d = " · ".join(f"{rot[i]} {dbp(i, ant):+d}" for i in (i2, i10, i30) if dbp(i, ant) is not None)
    s2s10 = round((hoje[i10] - hoje[i2]) * 100) if hoje[i10] is not None and hoje[i2] is not None else None
    titulo = f"Treasuries (% a.a.) {d0[8:]}/{d0[5:7]} · Δ 1 dia, bps: {deltas_d or deltas}" + (f" · 2s10s {s2s10:+d} bps" if s2s10 is not None else "")
    out = [f'<text class="sub" x="{ML}" y="12">{titulo}</text>'] if cab else []
    x = ML
    for d, lab, cor, est in (comp[::-1] if cab else []):
        leg = f"{lab.replace('dia anterior', 'dia ant.')} ({d[8:]}/{d[5:7]}{'/' + d[2:4] if lab == '1 ano' else ''})"
        out.append(f'<line x1="{x:.0f}" x2="{x + 14:.0f}" y1="23" y2="23" style="stroke:{cor};{est}"/><text class="tick" x="{x + 18:.0f}" y="27">{leg}</text>')
        x += 18 + 4.8 * len(leg) + 12                       # ~4,5 px por caractere na fonte do eixo + folga (5 linhas cabem em 540)
    for t in ticks(lo, hi, 3):
        if lo <= t <= hi:
            out.append(f'<line class="grid" x1="{ML}" x2="{W - MR}" y1="{Y(t):.1f}" y2="{Y(t):.1f}"/><text class="tick" x="{ML - 5}" y="{Y(t) + 4:.1f}" text-anchor="end">{num(t, 1)}</text>')
    for i, r in enumerate(rot):
        out.append(f'<text class="tick" x="{X(i):.1f}" y="{H - 5}" text-anchor="middle">{r}</text>')
    # 04/12/2026: o dia anterior vai POR CIMA de hoje, tracejado. Com Δ de 0-1 bp ele ficava inteiro embaixo da linha grossa
    # de hoje e sumia ("Cadê o dia anterior?"); tracejado por cima, o azul de hoje continua aparecendo nos vãos.
    for d, lab, cor, est in sorted(comp, key=lambda c: c[1] == "dia anterior"):
        v = S[d]
        segs, pen = [], "M"
        for i, y in enumerate(v):
            if y is None:
                pen = "M"
                continue
            segs.append(f"{pen}{X(i):.1f},{Y(y):.1f}"); pen = "L"
        out.append(f'<path class="line" style="stroke:{cor};fill:none;{est}" d="{" ".join(segs)}"/>')
    for d, lab, cor, _ in comp:                              # pontos com tooltip: taxa e Δ de hoje contra a data da linha
        v = S[d]
        for i, y in enumerate(v):
            if y is None:
                continue
            dd = dbp(i, v) if d != d0 else None
            tip = f"{rot[i]} · {lab} ({d[8:]}/{d[5:7]}/{d[:4]}): {num(y, 2)}%" + (f" · hoje vs {lab}: {dd:+d} bps" if dd is not None else "")
            out.append(f'<circle class="dot" data-tip="{tip}" cx="{X(i):.1f}" cy="{Y(y):.1f}" r="{3.2 if d == d0 else 2.4}" style="fill:{cor}"/>')
    for i, y in enumerate(hoje):
        if y is not None and i in (0, i2, rot.index("5a"), i10, i30):
            out.append(f'<text class="cap" x="{X(i):.1f}" y="{Y(y) - 7:.1f}" text-anchor="middle">{num(y, 2)}</text>')
    return f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="Curva de Treasuries">{"".join(out)}</svg>'


def svg_colunas(titulo: str, cats: list[str], vals: list[float | None], cores: list[str] | str, dec=2, suf="",
                W=960, H=260, rotulos=True, passo_rotulo_x=1) -> str:
    """Colunas por categoria (meses, trimestres). `cores` = cor única ou lista por barra (ex.: realizado cinza, esperado azul)."""
    ML, MR, MT, MB = 56, 16, 26, 34
    v = [x for x in vals if x is not None]
    if not v:
        return f'<div class="empty small">{titulo}: sem dados.</div>'
    lo, hi = min(v + [0]), max(v + [0])
    yt = ticks(lo, hi, 4, from_zero=True)
    lo, hi = min(lo, yt[0]), max(hi, yt[-1]) * 1.12 if hi > 0 else max(hi, yt[-1])
    if lo < 0:
        lo = lo * 1.12
    Y = lambda x: MT + (hi - x) / (hi - lo) * (H - MT - MB)
    n = len(cats)
    slot = (W - ML - MR) / n
    bw = min(24, slot * 0.6)
    out = [f'<text class="sub" x="{ML}" y="12">{titulo}</text>']
    for t in yt:
        out.append(f'<line class="grid" x1="{ML}" x2="{W - MR}" y1="{Y(t):.1f}" y2="{Y(t):.1f}"/><text class="tick" x="{ML - 6}" y="{Y(t) + 4:.1f}" text-anchor="end">{num(t, dec if abs(t) < 10 else 0)}</text>')
    for i, (c, x) in enumerate(zip(cats, vals)):
        cx = ML + slot * (i + 0.5)
        if i % passo_rotulo_x == 0:
            out.append(f'<text class="tick" x="{cx:.1f}" y="{H - 12}" text-anchor="middle">{c}</text>')
        if x is None:
            continue
        cor = cores[i] if isinstance(cores, list) else cores
        y, y0 = Y(max(x, 0)), Y(min(x, 0))
        out.append(f'<rect class="bar" data-tip="{c}: {num(x, dec)}{suf}" x="{cx - bw / 2:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{max(y0 - y, 1):.1f}" rx="3" style="fill:{cor}"/>')
        if rotulos:
            out.append(f'<text class="cap" x="{cx:.1f}" y="{y - 5 if x >= 0 else y0 + 13:.1f}" text-anchor="middle">{num(x, dec)}</text>')
    out.append(f'<line class="axis" x1="{ML}" x2="{W - MR}" y1="{Y(0):.1f}" y2="{Y(0):.1f}"/>')
    return f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="{titulo}">{"".join(out)}</svg>'


def svg_dispersao(linhas: list[tuple[str, float, float, float, float, int, int, str]], W=960) -> str:
    """Faixa mínimo–máximo dos respondentes, com mediana (ponto) e média (traço). Uma linha por indicador/ano, escala própria.
    linhas = [(rótulo, min, mediana, média, max, n, dec, sufixo)]"""
    RH, ML, MR = 44, 250, 140
    H = 16 + RH * len(linhas)
    out = []
    for i, (lab, mn, md, me, mx, n, dec, suf) in enumerate(linhas):
        y = 16 + RH * i + RH / 2
        span = (mx - mn) or 1
        X = lambda v: ML + (v - mn) / span * (W - ML - MR)
        out.append(f'<text class="tick" style="font-size:12.5px;fill:var(--ink)" x="{ML - 64}" y="{y + 4:.1f}" text-anchor="end">{lab}</text>')
        out.append(f'<line x1="{X(mn):.1f}" x2="{X(mx):.1f}" y1="{y:.1f}" y2="{y:.1f}" style="stroke:var(--grid);stroke-width:10;stroke-linecap:round"/>')
        out.append(f'<text class="tick" x="{X(mn) - 8:.1f}" y="{y + 4:.1f}" text-anchor="end">{num(mn, dec)}</text><text class="tick" x="{X(mx) + 8:.1f}" y="{y + 4:.1f}">{num(mx, dec)}{suf}</text>')
        out.append(f'<line x1="{X(me):.1f}" x2="{X(me):.1f}" y1="{y - 9:.1f}" y2="{y + 9:.1f}" style="stroke:var(--s2);stroke-width:2"/>')
        out.append(f'<circle class="dot" data-tip="{lab}: mediana {num(md, dec)}{suf} · média {num(me, dec)}{suf} · {n} respondentes" cx="{X(md):.1f}" cy="{y:.1f}" r="6" style="fill:var(--s1)"/>')
        out.append(f'<text class="cap" x="{X(md):.1f}" y="{y - 12:.1f}" text-anchor="middle">{num(md, dec)}{suf}</text>')
        out.append(f'<text class="tick" x="{W - 4}" y="{y + 4:.1f}" text-anchor="end">n={n}</text>')
    return f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="Dispersão do consenso">{"".join(out)}</svg>'



def svg_spark(titulo: str, pts: list[list], cor: str, dec: int, pref="", suf="", W=300, H=66) -> str:
    """Sparkline estática: linha, mínimo/máximo do período e último valor."""
    pts = [p for p in pts if p[1] is not None]
    if len(pts) < 2:
        return f'<div class="empty small">{titulo}</div>'
    ML, MR, MT, MB = 6, 60, 18, 8
    ys = [p[1] for p in pts]
    lo, hi = min(ys), max(ys)
    pad = (hi - lo) * 0.1 or 1
    lo, hi = lo - pad, hi + pad
    d0 = datetime.fromisoformat(pts[0][0]).toordinal(); d1 = datetime.fromisoformat(pts[-1][0]).toordinal(); span = max(d1 - d0, 1)
    X = lambda o: ML + (o - d0) / span * (W - ML - MR); Y = lambda v: MT + (hi - v) / (hi - lo) * (H - MT - MB)
    path = " ".join(f"{'M' if i == 0 else 'L'}{X(datetime.fromisoformat(p[0]).toordinal()):.1f},{Y(p[1]):.1f}" for i, p in enumerate(pts))
    imax = max(range(len(pts)), key=lambda i: pts[i][1]); imin = min(range(len(pts)), key=lambda i: pts[i][1])
    xl, yl = X(d1), Y(pts[-1][1])
    return (f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="{titulo}"><text class="sub" x="{ML}" y="11">{titulo}</text>'
            f'<path class="line" style="stroke:{cor};stroke-width:1.6" d="{path}"/>'
            f'<circle class="dot" cx="{xl:.1f}" cy="{yl:.1f}" r="3" style="fill:{cor}"/><text class="endlab" x="{xl + 6:.1f}" y="{yl + 4:.1f}">{pref}{num(pts[-1][1], dec)}{suf}</text>'
            f'<text class="tick" x="{X(datetime.fromisoformat(pts[imax][0]).toordinal()):.1f}" y="{Y(pts[imax][1]) - 4:.1f}" text-anchor="middle">{num(pts[imax][1], dec)}</text>'
            f'<text class="tick" x="{X(datetime.fromisoformat(pts[imin][0]).toordinal()):.1f}" y="{Y(pts[imin][1]) + 11:.1f}" text-anchor="middle">{num(pts[imin][1], dec)}</text></svg>')


JANELAS_IBOV = [("dia", "1 d", 1), ("5d", "5 d", 5), ("21d", "21 d", 21), ("ano", "ano", None)]
UNIT_COMP = {"BPAC11": 3, "ENGI11": 5, "IGTI11": 3, "KLBN11": 5, "SANB11": 2, "TAEE11": 3}   # units com composição conhecida (o valor por unit já vem somado da coleta)


def _q_inicio(cod: str, q_atual: float, proventos: list[dict], calend: list[str], t0: str, t: str, classe: str, preco_em=None) -> tuple[float, bool]:
    """Quantidade teórica em t0 reconstruída dos eventos com data ex em (t0, t]:
    dividendo/JCP: q(t0) = q(t) / (Pcum / (Pcum − D)), Pcum = fechamento oficial na data-com;
    bonificação/desdobramento: q(t0) = q(t) / (1 + fator/100). Units usam a composição ON+PN (aproximação se faltar PN)."""
    q, exato = q_atual, True
    for p in proventos or []:
        com, ex = p.get("com"), p.get("ex")                      # B3: data-com (ex = pregão seguinte); Yahoo: data ex direta
        if ex is None:
            if not com:
                continue
            ex = next((d for d in calend if d > com), None)
        elif com is None:
            com = next((d for d in reversed(calend) if d < ex), None)
        if not ex or not (t0 < ex <= t):
            continue
        if p.get("fator") is not None:
            acao = (p.get("acao") or "").upper()
            if "BONIFIC" in acao or "DESDOBR" in acao:       # quantidade sobe 1 + fator/100
                q = q / (1 + p["fator"] / 100)
            elif "GRUPAM" in acao and p["fator"]:            # grupamento n:1 -> antes havia n vezes mais ações
                q = q * (p["fator"] if p["fator"] >= 1 else 1 / p["fator"])
            # outros eventos (resgate, subscrição) não alteram a quantidade teórica aqui
            continue
        D = p.get("valor") or 0
        pcum = p.get("pcum") or (preco_em(cod, com) if (preco_em and com) else None)   # fechamento oficial na data-com (B3) ou da série
        if pcum and pcum > D > 0:
            q = q / (pcum / (pcum - D))
        elif D > 0:
            exato = False
    if classe == "UNT" and cod not in UNIT_COMP:
        exato = False
    return q, exato


def _q_avanca(cod: str, q_s: float, proventos: list[dict], calend: list[str], s: str, t0: str, classe: str, preco_em=None) -> tuple[float, bool]:
    """Inverso de _q_inicio: leva a quantidade teórica de uma fotografia em s para t0 > s (eventos com data ex em (s, t0])."""
    q, exato = q_s, True
    for p in proventos or []:
        com, ex = p.get("com"), p.get("ex")
        if ex is None:
            if not com:
                continue
            ex = next((d for d in calend if d > com), None)
        elif com is None:
            com = next((d for d in reversed(calend) if d < ex), None)
        if not ex or not (s < ex <= t0):
            continue
        if p.get("fator") is not None:
            acao = (p.get("acao") or "").upper()
            if "BONIFIC" in acao or "DESDOBR" in acao:
                q = q * (1 + p["fator"] / 100)
            elif "GRUPAM" in acao and p["fator"]:            # grupamento n:1 -> depois há n vezes menos ações
                q = q / (p["fator"] if p["fator"] >= 1 else 1 / p["fator"])
            continue
        D = p.get("valor") or 0
        pcum = p.get("pcum") or (preco_em(cod, com) if (preco_em and com) else None)
        if pcum and pcum > D > 0:
            q = q * (pcum / (pcum - D))
        elif D > 0:
            exato = False
    if classe == "UNT" and cod not in UNIT_COMP:
        exato = False
    return q, exato


def _fator_preco(proventos: list[dict], calend: list[str], a: str, b: str) -> float:
    """Fator que leva o preço em b para a base de ações de a (eventos com fator e data ex em (a, b]): desdobramento/bonificação
    multiplica por 1 + fator/100, grupamento n:1 divide por n. Serve para a variação exibida não mostrar um desdobramento como queda."""
    f = 1.0
    for p in proventos or []:
        if p.get("fator") is None:
            continue
        ex = p.get("ex") or next((d for d in calend if d > p["com"]), None) if (p.get("ex") or p.get("com")) else None
        if not ex or not (a < ex <= b):
            continue
        acao = (p.get("acao") or "").upper()
        if "BONIFIC" in acao or "DESDOBR" in acao:
            f *= 1 + p["fator"] / 100
        elif "GRUPAM" in acao and p["fator"]:
            f /= p["fator"] if p["fator"] >= 1 else 1 / p["fator"]
    return f


def saltos_inferidos(hist: dict, prov: dict) -> dict:
    """Grupamentos/desdobramentos que a B3 não cobre (só ~13 meses): um salto de preço de um dia para o outro maior que
    +60% ou menor que −40%, sem evento com fator naquela data, vira evento inferido com razão inteira (15:1, 1:5...).
    {cod: [{"ex": data, "fator": n, "acao": "GRUPAMENTO (inferido)"} | {"ex": data, "fator": (n-1)*100, "acao": "DESDOBRAMENTO (inferido)"}]}"""
    out = {}
    for cod, h in hist.items():
        evs = []
        datas_ev = {p.get("ex") or p.get("com") for p in prov.get(cod, []) if p.get("fator") is not None}
        for i in range(1, len(h)):
            p0, p1 = h[i - 1][1], h[i][1]
            if not p0 or not p1:
                continue
            r = p1 / p0
            d = h[i][0]
            if any(abs((date.fromisoformat(d) - date.fromisoformat(x)).days) <= 3 for x in datas_ev if x):
                continue
            if r >= 1.6:
                n = round(r)
                if abs(r / n - 1) <= 0.12:
                    evs.append({"ex": d, "fator": float(n), "acao": "GRUPAMENTO (inferido)", "fonte": "salto"})
            elif r <= 0.6:
                n = round(1 / r)
                if abs((1 / r) / n - 1) <= 0.12:
                    evs.append({"ex": d, "fator": (n - 1) * 100.0, "acao": "DESDOBRAMENTO (inferido)", "fonte": "salto"})
        if evs:
            out[cod] = evs
    return out


def proventos_completos(C: dict) -> dict:
    """Proventos por papel: B3 (data-com, ~13 meses, inclui bonificações) e, antes da cobertura da B3, os dividendos do
    Yahoo (data ex, valores na base de ações de hoje). Os do Yahoo levam 'fonte': 'yahoo' e são tratados como aproximados."""
    b3 = C.get("proventos", {}) or {}
    ini = min((p["com"] for ps in b3.values() for p in ps if p.get("com")), default="9999")
    hist = C.get("hist", {}) or {}
    calend = sorted({d for h in hist.values() for d, _ in h})
    b3_hist = C.get("prov_b3_hist", {}) or {}
    yahoo_div = C.get("prov_yahoo", {}) or {}
    yahoo_split = C.get("split_yahoo", {}) or {}
    out = {}
    for cod in set(b3) | set(yahoo_div) | set(b3_hist) | set(yahoo_split):
        lst = []
        for p in b3.get(cod, []):
            if p.get("em") and p.get("fator") is not None:
                # bonificação paga em ações de OUTRA classe (CYRE3 -> CYRE4): a quantidade teórica do papel não muda; vale como
                # provento em espécie = fator/100 x 1º fechamento da classe nova (referência do redutor), como um dividendo
                ex = next((d for d in calend if d > p["com"]), None)
                p_novo = next((v for d, v in hist.get(p["em"], []) if ex and d >= ex), None)
                if p_novo:
                    lst.append({"com": p["com"], "valor": p["fator"] / 100 * p_novo, "acao": f"{p['acao']} em {p['em']}", "fonte": "outra_classe"})
                continue
            lst.append(p)
        # antes da cobertura do suplemento (~13 meses): histórico completo da B3 (valor bruto + fechamento oficial na data-com)
        antigos = [p for p in b3_hist.get(cod, []) if p["com"] < ini]
        if antigos:
            lst += [{"com": p["com"], "valor": p["valor"], "pcum": p.get("pcum"), "acao": p.get("acao") or "DIVIDENDO", "fonte": "b3_hist"} for p in antigos]
        else:
            # reserva: Yahoo (data ex; valores na base de ações de HOJE -> desfaz os desdobramentos/bonificações posteriores)
            sp = yahoo_split.get(cod, [])
            for d, v in yahoo_div.get(cod, []):
                if d > ini:
                    continue
                f = 1.0
                for sd, num, den in sp:
                    if sd > d:
                        f *= num / den
                lst.append({"ex": d, "valor": v * f, "acao": "DIVIDENDO (Yahoo)", "fonte": "yahoo"})
        # desdobramentos, grupamentos e bonificações do Yahoo (events=split) fora da cobertura da B3: 110:100 = bonificação 10%
        com_fator = [(p.get("ex") or next((d for d in calend if d > p["com"]), None)) for p in lst if p.get("fator") is not None]
        for d, num, den in yahoo_split.get(cod, []):
            if any(x and abs((date.fromisoformat(d) - date.fromisoformat(x)).days) <= 3 for x in com_fator):
                continue
            if num > den:
                lst.append({"ex": d, "fator": (num / den - 1) * 100, "acao": "BONIFICACAO/DESDOBRAMENTO (Yahoo)", "fonte": "yahoo_split"})
            else:
                lst.append({"ex": d, "fator": den / num, "acao": "GRUPAMENTO (Yahoo)", "fonte": "yahoo_split"})
        out[cod] = lst
    for cod, evs in saltos_inferidos(C.get("hist", {}), out).items():
        out.setdefault(cod, []).extend(evs)
    # JCP entra LÍQUIDO de IR na reconstrução da quantidade teórica: é assim que a B3 ajusta o Ibovespa (retorno total com
    # proventos líquidos). Testado: com o bruto a réplica derivava +0,15%/quadrimestre; com 85% fecha em ±0,05%.
    jcp_liq = 1 - float(os.environ.get("JCP_IR", getattr(config, "JCP_IR", 0.15)))
    if jcp_liq != 1:
        for lst in out.values():
            for p in lst:
                if p.get("valor") and "JRS" in (p.get("acao") or "").upper() and not p.get("liq"):
                    p["valor"] *= jcp_liq; p["liq"] = True
    return out


def carrega_fotos() -> dict:
    """Fotografias da carteira (data -> {redutor, q, peso}), com códigos antigos traduzidos para os atuais (config.ALIAS_TICKER),
    para que um papel renomeado não apareça como 'saiu' e 'entrou'. Só fotografias com redutor."""
    fdir = config.DATA / "ibov_carteira"
    if not fdir.exists():
        return {}
    alias = getattr(config, "ALIAS_TICKER", {})
    inv = {v: k for k, v in alias.items()}          # antigo -> novo
    out = {}
    for f in sorted(fdir.glob("*.json")):
        obj = json.loads(f.read_text(encoding="utf-8"))
        if not obj.get("redutor") or obj.get("ok") is False:
            continue
        for chave in ("q", "peso"):
            if isinstance(obj.get(chave), dict):
                obj[chave] = {inv.get(k, k): v for k, v in obj[chave].items()}
        out[f.stem] = obj
    return out


def _foto_quadri(fotos: dict, t0: str, rebal: list[str]) -> tuple[str | None, dict | None]:
    """Fotografia mais próxima de t0 dentro do mesmo quadrimestre (nenhum rebalanceamento entre as duas datas)."""
    melhor = None
    for s, f in fotos.items():
        a, b = min(s, t0), max(s, t0)
        if any(a < r <= b for r in rebal):
            continue
        dist = abs(date.fromisoformat(s).toordinal() - date.fromisoformat(t0).toordinal())
        if melhor is None or dist < melhor[0]:
            melhor = (dist, s, f)
    return (melhor[1], melhor[2]) if melhor else (None, None)


def datas_rebalanceamento(calend: list[str]) -> list[str]:
    """Primeiro pregão de janeiro, maio e setembro de cada ano (início de cada carteira quadrimestral do Ibovespa)."""
    out, vistos = [], set()
    for d in calend:
        if d[5:7] in ("01", "05", "09") and d[:7] not in vistos:
            vistos.add(d[:7]); out.append(d)
    return out[1:] if out and calend and out[0][:7] == calend[0][:7] else out   # o mês inicial do calendário não é um rebalanceamento


def decomp_ibov(M: dict) -> dict | None:
    """Decomposição do Ibovespa por identidade: índice = Σ q_i·p_i / redutor. Contribuição_i = (q_i(t)p_i(t) − q_i(t0)p_i(t0)) / Σ q(t0)p(t0).
    q(t0) vem de fotografia diária da carteira (exato) ou é reconstruída dos proventos (exato p/ ON/PN, aprox. p/ units).
    Janelas que cruzam rebalanceamento sem fotografia (ano) usam peso atual × retorno e são marcadas como aproximadas."""
    p = config.DATA / "ibov_comp.json"
    if not p.exists():
        return None
    C = _comp_tempo_real(json.loads(p.read_text(encoding="utf-8")))
    hist, itens = C.get("hist", {}), C.get("itens", [])
    if not hist or not itens:
        return None
    for cod, q in (C.get("intraday") or {}).items():          # último ponto intraday (vigia ou Yahoo) sobre o fechamento oficial (B3)
        h = hist.get(cod)
        if h and q.get("data") and q["data"] > h[-1][0]:
            hist[cod] = h + [[q["data"], q["preco"]]]
    prov = proventos_completos(C)
    fotos = carrega_fotos()
    calend = sorted({d for h in hist.values() for d, _ in h})
    if not calend:
        return None
    t = calend[-1]
    ib = M.get("hist", {}).get("Ibovespa", [])
    ibq = (M.get("mercado") or {}).get("Ibovespa") or {}
    ib_map = {d: v for d, v in ib}
    if ibq.get("preco") and ibq.get("hora") and ibq["hora"][:10] >= t:
        ib_map[t] = ibq["preco"]
    ano = date.today().year
    rebal = datas_rebalanceamento(calend)
    out = {"data": C.get("data"), "jan": {}, "fotos": len(fotos)}
    def preco_em(cod, d):
        h = hist.get(cod) or []
        return next((v for dd, v in reversed(h) if dd <= d), None)
    for chave, rotulo, n in JANELAS_IBOV:
        if n is not None:
            if len(calend) <= n:
                continue
            t0 = calend[-1 - n]
        else:
            t0 = next((d for d in reversed(calend) if d < f"{ano}-01-01"), None)
            if not t0:
                continue
        s0, foto0 = _foto_quadri(fotos, t0, rebal)          # fotografia do mesmo quadrimestre (exata no dia, ajustada por proventos se em outro dia)
        cruza = any(t0 < r <= t for r in rebal) and not foto0
        exato_janela = bool(foto0) or (not cruza and n is not None)   # com fotografia, exato mesmo cruzando rebalanceamento (redutor incluído)
        red_t = float(C.get("redutor") or 0) or 1.0
        red_0 = float((foto0 or {}).get("redutor") or 0) or red_t
        prov_ini = min((p["com"] for ps in prov.values() for p in ps if p.get("com")), default="9999")
        papeis, v0_tot, vt_tot, exato_all = [], 0.0, 0.0, exato_janela
        if foto0 and s0 != t0 and min(s0, t0) < prov_ini:
            exato_all = False                                  # entre a fotografia e t0 os proventos vêm do Yahoo (aproximados)
        for it in itens:
            cod, w, classe = it["cod"], it["peso"] / 100, it.get("classe", "ON")
            pt, p0 = preco_em(cod, t), preco_em(cod, t0)
            if not pt or (not p0 and not foto0):
                continue
            pt_r = pt * _fator_preco(prov.get(cod, []), calend, t0, t)   # preço final na base de ações de t0 (só para a variação exibida)
            qt = float(it.get("q") or 0)
            if exato_janela and qt:
                if foto0:
                    qs = foto0.get("q", {}).get(cod)
                    if qs is None or not p0:                    # entrou no índice depois de t0: valor inicial zero
                        q0, ex, p0 = 0.0, True, (p0 or 0.0)
                    elif s0 == t0:
                        q0, ex = qs, True
                    elif s0 > t0:
                        q0, ex = _q_inicio(cod, qs, prov.get(cod, []), calend, t0, s0, classe, preco_em)
                    else:
                        q0, ex = _q_avanca(cod, qs, prov.get(cod, []), calend, s0, t0, classe, preco_em)
                else:
                    q0, ex = _q_inicio(cod, qt, prov.get(cod, []), calend, t0, t, classe, preco_em)
                exato_all = exato_all and ex
                v0, vt = q0 * p0 / red_0, qt * pt / red_t
                v0_tot += v0; vt_tot += vt
                papeis.append([cod, it["setor"], it["peso"], (pt_r / p0 - 1) if p0 else 0.0, v0, vt])
            else:
                r = pt_r / p0 - 1
                papeis.append([cod, it["setor"], it["peso"], r, None, w * r * 100])
        if foto0:                                              # papéis que saíram do índice: valor inicial, valor final zero
            atuais = {it["cod"] for it in itens}
            for cod, qs in foto0.get("q", {}).items():
                if cod in atuais:
                    continue
                p0 = preco_em(cod, t0)
                if p0:
                    v0 = qs * p0 / red_0
                elif foto0.get("peso", {}).get(cod) is not None and s0 in ib_map:
                    v0 = foto0["peso"][cod] / 100 * ib_map[s0]; exato_all = False
                else:
                    continue
                v0_tot += v0
                papeis.append([cod, "Saíram do índice", 0.0, -1.0, v0, 0.0])
        if exato_janela and v0_tot > 0:
            papeis = [(c, s, w, r, (vt - v0) / v0_tot * 100) for c, s, w, r, v0, vt in papeis]
            replica = (vt_tot / v0_tot - 1) * 100
        else:
            papeis = [(c, s, w, r, x) for c, s, w, r, _, x in papeis]
            replica = None
        setores: dict[str, list] = {}
        for cod, setor, peso, r, c in papeis:
            s = setores.setdefault(setor, [0.0, 0.0]); s[0] += peso; s[1] += c
        lst = sorted([(k, v[0], v[1], (v[1] / v[0]) if v[0] else 0.0) for k, v in setores.items()], key=lambda x: -x[2])
        soma = sum(c for *_, c in papeis)
        indice = (ib_map[t] / ib_map[t0] - 1) * 100 if (t in ib_map and t0 in ib_map) else None
        out["jan"][chave] = {"rotulo": rotulo, "t0": t0, "t": t, "setores": lst, "papeis": sorted(papeis, key=lambda x: -x[4]),
                             "soma": soma, "indice": indice, "replica": replica,
                             "metodo": (("exato" if exato_all else "quase exato (units/proventos aprox.)") + (f" · fotografia {s0[8:]}/{s0[5:7]}/{s0[2:4]}" if foto0 else "")) if exato_janela else "aprox. (cruza rebalanceamento sem fotografia)",
                             "erro": (soma - indice) if indice is not None else None}
    return out


def svg_hbar(linhas: list[tuple[str, float]], W=560, RH=13, ML=170, MR=56, dec=2, suf=" p.p.", chaves: list[str] | None = None) -> str:
    """Barras horizontais divergentes (positivo azul, negativo vermelho) com rótulo do valor na ponta.
    `chaves` (uma por linha) vira data-setor na barra e no rótulo: o Painel usa para abrir os papéis do setor ao clicar."""
    if not linhas:
        return '<div class="empty small">sem dados</div>'
    H = 8 + RH * len(linhas) + 4
    vals = [v for _, v in linhas]
    lo, hi = min(vals + [0]), max(vals + [0])
    span = (hi - lo) or 1
    X = lambda v: ML + (v - lo) / span * (W - ML - MR)
    out = [f'<line class="axis" x1="{X(0):.1f}" x2="{X(0):.1f}" y1="4" y2="{H - 4}"/>']
    for i, (lab, v) in enumerate(linhas):
        y = 8 + RH * i
        x0, x1 = X(min(v, 0)), X(max(v, 0))
        cor = "var(--s1)" if v >= 0 else "var(--dn)"
        ds = f' data-setor="{chaves[i]}"' if chaves else ""
        cur = ";cursor:pointer" if chaves else ""
        out.append(f'<text class="tick"{ds} style="font-size:10.5px;fill:var(--ink){cur}" x="{ML - 6}" y="{y + RH - 4:.1f}" text-anchor="end">{lab}</text>')
        out.append(f'<rect class="bar"{ds} data-tip="{lab}: {num(v, dec)}{suf}{" · clique para ver os papéis" if chaves else ""}" x="{x0:.1f}" y="{y + 1.5:.1f}" width="{max(x1 - x0, 0.8):.1f}" height="{RH - 3}" rx="2" style="fill:{cor}{cur}"/>')
        esq = v < 0 and (x0 - ML) >= 34   # negativo curto: rótulo à direita do eixo, para não invadir os nomes
        out.append(f'<text class="cap" style="font-size:10px" x="{(x0 - 4) if esq else (x1 + 4):.1f}" y="{y + RH - 4:.1f}" text-anchor="{"end" if esq else "start"}">{num(v, dec, "+" if v > 0 else "")}</text>')
    return f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="Contribuição por setor">{"".join(out)}</svg>'


def bloco_ibov_painel(D: dict) -> str:
    """Bloco do painel: barras por setor + maiores/menores contribuições, com chips dia/5d/20d/ano (troca por JS)."""
    if not D:
        return '<div class="pbox"><h2>Ibovespa · decomposição</h2><div class="empty small">Rode <code>python coletar.py --janela diario</code>.</div></div>'
    chips = "".join(f'<button data-j="{k}"{" class=on" if k == "dia" else ""}>{r}</button>' for k, r, _ in JANELAS_IBOV)
    vs, vp = [], []
    for k, _, _ in JANELAS_IBOV:
        j = D["jan"].get(k)
        if not j:
            continue
        cab = (f'<div class="mut" style="font-size:11px;margin:0 0 4px">Ibovespa {num(j["indice"], 2, "+" if j["indice"] and j["indice"] > 0 else "", "%") if j["indice"] is not None else "—"} · soma {num(j["soma"], 2, "+" if j["soma"] > 0 else "", " p.p.")}'
               f' · erro {num(j["erro"], 2, "+" if j["erro"] and j["erro"] > 0 else "", " p.p.") if j["erro"] is not None else "—"} · {j["metodo"]}</div>')
        ABREV = {"Consumo não cíclico": "Cons. não cíclico", "Consumo cíclico": "Cons. cíclico", "Utilidade pública": "Utilidade públ.", "Materiais básicos": "Mat. básicos", "Bens industriais": "Bens indust."}
        vs.append(f'<div data-j="{k}"{"" if k == "dia" else " style=display:none"}>{cab}{svg_hbar([(ABREV.get(s, s), c) for s, _, c, _ in j["setores"]], W=430, RH=15, ML=104, MR=44)}</div>')
        top, bot = j["papeis"][:3], j["papeis"][-3:][::-1]
        tr = "".join(f'<tr><td class="tk">{c}</td><td class="{dlt_cls(r)}">{pct(r)}</td><td class="{dlt_cls(x)}">{num(x, 2, "+" if x > 0 else "")}</td></tr>' for c, _, _, r, x in top)
        tr2 = "".join(f'<tr><td class="tk">{c}</td><td class="{dlt_cls(r)}">{pct(r)}</td><td class="{dlt_cls(x)}">{num(x, 2, "+" if x > 0 else "")}</td></tr>' for c, _, _, r, x in bot)
        vp.append(f'<div data-j="{k}" style="display:{"grid" if k == "dia" else "none"};grid-template-columns:1fr 1fr;gap:8px"><table class="mini"><thead><tr><th>Puxaram</th><th>Var.</th><th>p.p.</th></tr></thead><tbody>{tr}</tbody></table>'
                  f'<table class="mini"><thead><tr><th>Seguraram</th><th>Var.</th><th>p.p.</th></tr></thead><tbody>{tr2}</tbody></table></div>')
    return (f'<div class="pbox dec"><div style="display:flex;justify-content:space-between;align-items:center;gap:6px"><h2 style="margin:0;white-space:nowrap">Ibovespa · decomposição</h2><div class="janela" style="margin:0">{chips}</div></div>'
            f'<div style="margin-top:4px">{"".join(vs)}</div><div style="margin-top:4px">{"".join(vp)}</div></div>')


def agrupa_empresa(papeis: list) -> list:
    """Soma as classes da mesma empresa (PETR3+PETR4, ELET3+ELET6...) pelo radical de 4 letras: [rótulo, setor, peso, retorno ponderado, contribuição]."""
    g: dict[str, list] = {}
    for cod, setor, peso, r, x in papeis:
        e = g.setdefault(cod[:4], [set(), setor, 0.0, 0.0, 0.0])
        e[0].add(cod[4:]); e[2] += peso; e[3] += peso * r; e[4] += x
    out = []
    for raiz, (cls, setor, peso, wr, x) in g.items():
        rot = raiz + ("+".join(sorted(cls)) if len(cls) > 1 else next(iter(cls)))
        out.append([rot, setor, peso, (wr / peso) if peso else 0.0, x])
    return sorted(out, key=lambda e: -e[4])


LIMIAR_NOME = 0.5      # p.p.: todo nome com contribuição ≥ 0,5 p.p. aparece, mesmo além do mínimo de linhas


def seleciona_nomes(emp: list, minimo: int = 4, maximo: int = 8) -> tuple[list, list, str]:
    """Quem puxou (positivos) e quem segurou (negativos): pelo menos `minimo` linhas, mais todo nome acima do limiar, até `maximo`.
    Devolve também a frase de cobertura: quanto do movimento os nomes mostrados explicam."""
    pos = [e for e in emp if e[4] > 0]
    neg = [e for e in emp if e[4] < 0][::-1]
    def corta(lst):
        n = max(minimo, sum(1 for e in lst if abs(e[4]) >= LIMIAR_NOME))
        return lst[:min(n, maximo)]
    top, bot = corta(pos), corta(neg)
    tp, tn = sum(e[4] for e in pos), sum(e[4] for e in neg)
    sp, sn = sum(e[4] for e in top), sum(e[4] for e in bot)
    cab = (f'Mostrados explicam {num(sp, 2, "+")} de {num(tp, 2, "+")} p.p. que puxaram e {num(sn, 2)} de {num(tn, 2)} p.p. que seguraram'
           f' ({num((abs(sp) + abs(sn)) / (abs(tp) + abs(tn)) * 100, 0) if (tp or tn) else "—"}% do movimento bruto). Classes da mesma empresa somadas.')
    return top, bot, cab


def _alinha(base: list[list], outra: list[list]) -> list[list]:
    """[[data, valor da outra série no último dia <= data]] nas datas de `base` (a outra pode ter outro calendário)."""
    j, v, out = 0, None, []
    for r in base:
        while j < len(outra) and outra[j][0] <= r[0]:
            v = outra[j][1]; j += 1
        if v is not None:
            out.append([r[0], v])
    return out


def premio_real(M: dict) -> tuple[list[list], float | None]:
    """Prêmio de juro real do Brasil: NTN-B com duration constante de 10 anos (Tesouro; sem ela, a NTN-B 2035) menos TIPS de
    10 anos (FRED DFII10), em p.p., com a média histórica. Série diária nas datas da NTN-B, com o último TIPS até cada data."""
    n35 = M.get("ntnb_d10") or M.get("ntnb_2035") or []; tips = M.get("tips10") or []
    if not n35 or not tips:
        return [], None
    ti = 0; tv = None; prem = []
    for d, v, *_ in n35:
        while ti < len(tips) and tips[ti][0] <= d:
            tv = tips[ti][1]; ti += 1
        if tv is not None and v is not None:
            prem.append([d, v - tv])
    return prem, (sum(p[1] for p in prem) / len(prem) if prem else None)


def svg_juro_real(M: dict, c_br: str, c_us: str, c_uk: str, W: int = 260, H: int = 130) -> str:
    br = [[r[0], r[1]] for r in (M.get("ntnb_d10") or [])]
    if not br:
        return '<div class="empty small">Juro real 10 anos: rode a janela diária (NTN-B no Tesouro Direto).</div>'
    tips, uk = M.get("tips10") or [], M.get("uk_real10") or []
    prem, med = premio_real(M)
    pm = {d: v for d, v in prem}
    series = [("Brasil (NTN-B dur. 10a)", c_br, [[d, v, (num(pm[d], 2) + " p.p.") if d in pm else None] for d, v in br])]
    if tips:
        series.append(("EUA (TIPS 10a)", c_us, [[d, v] for d, v in tips if d >= br[0][0]]))
    if uk:
        series.append(("Reino Unido (gilt indexado 10a)", c_uk, [[d, v] for d, v in uk if d >= br[0][0]]))
    lim = (date.today() - timedelta(days=7)).isoformat()   # série parada há mais de 7 dias mostra a data (30/11: NTN-B parou em 30/10 sem aviso)
    ult = lambda p: (num(p[-1][1], 2) + (f" (em {p[-1][0][8:10]}/{p[-1][0][5:7]})" if p[-1][0] < lim else "")) if p else "—"   # o título identifica cada linha pelo nível de hoje
    tit = f"Juro real 10a: BR {ult(br)} · EUA {ult(tips)} · UK {ult(uk)}%"
    return svg_linhas("painel-premio", series, 2, suf="%", W=W, H=H, ini=5, titulo=tit, extras=["prêmio s/ TIPS"], livre=True)


def linha_variaveis_painel(M: dict) -> str:
    """Linha de variáveis-chave do Painel: juro nominal de 10 anos (Tesouro, vértice constante interpolado), Treasury de
    10 anos, Brent à vista e a curva futura do Brent (hoje contra a fotografia mais antiga disponível)."""
    S1, S2, MUT = "var(--s1)", "var(--s2)", "var(--axis)"
    pc = config.DATA / "curva_tesouro.json"
    CT = json.loads(pc.read_text(encoding="utf-8")) if pc.exists() else {}
    prazos = CT.get("prazos_pre") or []
    g_br = ""
    if CT.get("pre") and 10 in prazos:
        i = prazos.index(10) + 1
        pts = [[r[0], r[i]] for r in CT["pre"] if r[i] is not None]
        g_br = svg_linhas("painel-pre10", [("Pré 10 anos", S1, pts)], 2, suf="%", W=260, H=130, ini=5, titulo="Juro nominal 10 anos (Tesouro, vértice constante)")
    else:
        g_br = '<div class="empty small">Curva do Tesouro ausente.</div>'
    tnx = M.get("hist", {}).get("Treasury 10a (%)") or []
    g_us = svg_linhas("painel-tnx", [("Treasury 10a", S1, [[d, v] for d, v in tnx])], 2, suf="%", W=260, H=130, ini=5, titulo="Treasury 10 anos (%)") if tnx else '<div class="empty small">Sem histórico do Treasury: rode a janela diária.</div>'
    br = M.get("hist", {}).get("Brent (US$)") or []
    g_brent = svg_linhas("painel-brent", [("Brent", S1, [[d, v] for d, v in br])], 1, pref="US$ ", W=260, H=130, ini=5, titulo="Brent à vista (US$/bbl)") if br else '<div class="empty small">Sem histórico do Brent.</div>'
    pb = config.DATA / "brent_curva.json"
    BC = json.loads(pb.read_text(encoding="utf-8")) if pb.exists() else {}
    fotos = BC.get("fotos") or {}
    if fotos:
        datas = sorted(fotos)
        hoje, ant = datas[-1], datas[0]
        def pts_de(f):   # [venc, preço(, contratos negociados)] -> ponto com o volume como extra do tooltip
            return [[f"{r[0]}-15", r[1], (r[2] if len(r) > 2 else None)] for r in f]
        series = [(f"curva {hoje[8:]}/{hoje[5:7]}", S1, pts_de(fotos[hoje]))]
        if ant != hoje:
            series.append((f"curva {ant[8:]}/{ant[5:7]}", MUT, pts_de(fotos[ant])))
        spot = br[-1][1] if br else None
        g_curva = svg_linhas("painel-brent-curva", series, 1, pref="US$ ", W=260, H=130, titulo="Curva futura do Brent (US$/bbl; contratos/dia no tooltip)",
                             refs=[("à vista", spot)] if spot else None, extras=["contratos"])
        g_curva = g_curva.replace('<div class="janela" data-for="painel-brent-curva">', '<div class="janela" data-for="painel-brent-curva" style="display:none">')
        g_curva = g_curva.replace('id="painel-brent-curva"', 'id="painel-brent-curva" data-nosel="1"')   # eixo x = vencimentos, não entra na seleção de datas
    else:
        g_curva = '<div class="empty small">Curva do Brent: rode a janela diária.</div>'
    # 5º: fluxo por tipo de investidor (janela nominal); 6º: ativo à escolha (lista = cobertura + carteira do Ibovespa)
    fl = fluxo_tiles(M)
    g_fluxo = fl[2] if fl else '<div class="empty small">Fluxo por investidor: rode a janela diária.</div>'
    from fontes import b3 as _b3
    try:
        C = json.loads((config.DATA / "ibov_comp.json").read_text(encoding="utf-8"))
        cods_ibov = sorted(C.get("hist", {}))
    except Exception:
        cods_ibov = []
    ativos = sorted(set(config.UNIVERSO) | set(cods_ibov))
    tk0 = next(iter(config.UNIVERSO), ativos[0] if ativos else None)
    if tk0:
        s0 = _serie_com_hoje(tk0, _b3.serie(tk0))
        alts = {tk: _serie_com_hoje(tk, _b3.serie(tk)) for tk in config.UNIVERSO if tk != tk0}   # os demais vêm do #ibov-dados
        g_ativo = svg_linhas("painel-ativo", [(tk0, S1, s0)], 2, pref="R$ ", W=260, H=130, ini=5, titulo=f"{tk0} · fechamento (R$)",
                             ativos=ativos, alts=alts, titulo_base="fechamento (R$)")
    else:
        g_ativo = '<div class="empty small">Sem papéis.</div>'
    # 7º: juro real de 10 anos — Brasil (NTN-B com duration constante de 10 anos) × EUA (TIPS 10a, FRED) × Reino Unido (BoE,
    # curva real spot de 10 anos): dois juros reais sem risco de crédito como régua; prêmio BR − TIPS no título e no tooltip
    g_prem = svg_juro_real(M, S1, S2, "var(--s3)")
    # câmbio: PTAX oficial (BCB SGS 1, desde 1994) com o último ponto intraday do Yahoo; sem PTAX, Yahoo desde 2003
    ptax = (M.get("sgs", {}).get("1") or {}).get("serie") or []
    fx = [[d, v] for d, v in ptax] if len(ptax) > 2000 else [[d, v] for d, v in (M.get("hist", {}).get("USD/BRL") or [])]
    q = (M.get("mercado") or {}).get("USD/BRL") or {}
    if fx and q.get("preco") and q.get("hora") and q["hora"][:10] > fx[-1][0]:
        fx = fx + [[q["hora"][:10], q["preco"]]]
    g_fx = svg_linhas("painel-fx", [("USD/BRL", S1, fx)], 2, W=260, H=130, ini=5, titulo="USD/BRL (PTAX venda; último ponto intraday)" if len(ptax) > 2000 else "USD/BRL (Yahoo)",
                      resol=mt5_intraday("WDO$", escala=0.001)) if fx else '<div class="empty small">Sem histórico do câmbio.</div>'
    g_di_curva, g_di10 = _graficos_di(S1, S2, MUT)     # curva DI de hoje (vigia/MT5) vs ANBIMA; DI 10 anos e 1 ano no tempo
    g_dap_curva, g_dap10 = _graficos_dap(S1, S2, MUT)  # a mesma leitura para o juro real (DAP = cupom de IPCA)
    g_ust = svg_curva_ust()                            # curva de Treasuries: hoje vs 1 semana, 1 mês, 1 ano (U.S. Treasury)
    # 13 gráficos em 4 colunas × 4 linhas: as três curvas (eixo = prazo) ocupam 2 colunas cada e ficam juntas embaixo
    simples = (g_br, g_di10, g_dap10, g_us, g_prem, g_fx, g_brent, g_curva, g_fluxo, g_ativo)
    largos = (g_ust, g_di_curva, g_dap_curva)
    return (f'<div class="pgrid pg6" style="grid-template-columns:repeat(4,1fr);margin-top:10px">'
            + "".join(f'<div class="pbox">{g}</div>' for g in simples)
            + "".join(f'<div class="pbox" style="grid-column:span 2">{g}</div>' for g in largos) + '</div>')


def linha_ibov_painel(D: dict, M: dict) -> str:
    """Linha de baixo do Painel: gráfico do Ibovespa (clicável) + decomposição em dois blocos (setores; puxaram/seguraram).
    O clique num ponto do gráfico dispara, no navegador, a decomposição daquela data até hoje (dados embutidos em #ibov-dados)."""
    ib = M.get("hist", {}).get("Ibovespa", [])
    if not D:
        g = svg_linhas("painel-ibov", [("Ibovespa", "var(--s1)", [[d, v] for d, v in ib])], 0, W=800, H=232, ini=2, titulo="Ibovespa") if ib else '<div class="empty small">Sem histórico do Ibovespa.</div>'
        return (f'<div class="pgrid dec" style="grid-template-columns:1.6fr 1fr;margin-top:10px"><div class="pbox" style="padding:8px 12px 4px">{g}</div>'
                f'<div class="pbox"><h2>Ibovespa · decomposição</h2><div class="empty small">Rode <code>python coletar.py --janela diario</code>.</div></div></div>')
    ABREV = {"Consumo não cíclico": "Cons. não cíclico", "Consumo cíclico": "Cons. cíclico", "Utilidade pública": "Utilidade públ.", "Materiais básicos": "Mat. básicos", "Bens industriais": "Bens indust."}
    # dados para o clique: carteira, histórico (com o último ponto intraday), proventos, fotografias, índice, calendário, rebalanceamentos
    C = _comp_tempo_real(json.loads((config.DATA / "ibov_comp.json").read_text(encoding="utf-8")))
    hist = C.get("hist", {})
    for cod, q in (C.get("intraday") or {}).items():
        h = hist.get(cod)
        if h and q.get("data") and q["data"] > h[-1][0]:
            hist[cod] = h + [[q["data"], q["preco"]]]
    calend = sorted({d for h in hist.values() for d, _ in h})
    fotos = carrega_fotos()
    rebal = datas_rebalanceamento(calend)
    ini_h = calend[0] if calend else "9999"
    prov_ini = min((p["com"] for ps in C.get("proventos", {}).values() for p in ps if p.get("com")), default="9999")
    dados = {"itens": [{"cod": i["cod"], "setor": i["setor"], "peso": i["peso"], "q": i.get("q"), "classe": i.get("classe", "ON")} for i in C.get("itens", [])],
             "hist": hist, "prov": proventos_completos(C), "prov_ini": prov_ini, "red": C.get("redutor"), "fotos": fotos, "cal": calend, "rebal": rebal,
             "ib": [[d, v] for d, v in ib if d >= ini_h], "unit": {k: 1 for k in UNIT_COMP}, "abrev": ABREV, "setor_ex": getattr(config, "SETOR_EX", {})}
    dados_js = json.dumps(dados, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    # a janela do gráfico (1 d … máx) é a janela da decomposição; a área sem fechamentos dos papéis (antes de ini_h) fica sombreada
    # Ibovespa à esquerda (2/4 da largura) e a explicação à direita (setores; puxou/segurou), numa linha só: com a grade de
    # 8 gráficos logo abaixo, o print de uma tela mostra o índice, a decomposição e as variáveis juntos
    g = svg_linhas("painel-ibov", [("Ibovespa", "var(--s1)", [[d, v] for d, v in ib])], 0, W=760, H=250, ini=2, curtas=True, sombra_desde=ini_h,
                   titulo="Ibovespa · a janela escolhida (ou o ponto clicado) define a decomposição ao lado e a janela dos outros gráficos",
                   resol=mt5_intraday("IBOV"))
    # volume embaixo do preço: toda a B3 à vista (COTAHIST, conferido com o oficial da B3) e média de 21 pregões; segue a janela do Ibovespa
    Mk = _volume_mercado({})
    g_vol = ""
    if Mk:
        rot = f"{Mk['data'][8:]}/{Mk['data'][5:7]}"
        proj = ""                                          # estimativa do dia pelo vigia (MT5): R$ projetado para o pregão inteiro
        try:
            TR = json.loads((config.DATA / "alertas_tempo_real.json").read_text(encoding="utf-8"))
            ibv = TR.get("ibov") or {}
            if TR.get("hora", "")[:10] == date.today().isoformat() and TR["hora"][:10] > Mk["data"] and ibv.get("b3_proj") and ibv.get("fin_med"):
                proj = (f" · hoje ({TR['hora'][11:]}): projeção R$ {num(ibv['b3_proj'] / 1e9, 1)} bi, {num(ibv['fin_proj'] / ibv['fin_med'], 2, suf='x')} a média"
                        f" (até agora R$ {num(ibv['fin_acum'] / ibv['fin_proj'] * ibv['b3_proj'] / 1e9, 1)} bi)")
        except Exception:
            pass
        g_vol = svg_linhas("painel-volume", [("B3 à vista", "var(--axis)", [[d, v] for d, v in Mk["serie"]]), ("Média 21 pregões", "var(--s2)", [[d, v] for d, v in Mk["mm21"]])],
                           1, pref="R$ ", suf=" bi", W=760, H=120, ini=2, curtas=True,
                           titulo=f"Volume financeiro diário · toda a B3 à vista, sem o exercício de opções de índice (R$ bi) e média de 21 pregões · {rot}: R$ {num(Mk['hoje'], 1)} bi, {num(Mk['razao'], 2, suf='x')} a média"
                                 + (f" (+ R$ {num(Mk['indice'], 1)} bi de exercício de opções de Ibovespa)" if Mk.get("indice", 0) > 1 else "") + proj)
    return (f'<div class="pgrid dec pg2" style="grid-template-columns:2fr 1fr 1fr">'
            f'<div class="pbox pib">{g}{g_vol}</div>'
            f'<div class="pbox" data-slot="setores"><h2 style="margin:0 0 4px">Decomposição por setor</h2><div class="empty small">calculando…</div></div>'
            f'<div class="pbox" data-slot="papeis"><h2>Quem puxou, quem segurou</h2><div class="empty small">calculando…</div></div>'
            f'<script type="application/json" id="ibov-dados">{dados_js}</script></div>')


def slide_ibov_decomp(D: dict) -> tuple[str, str] | None:
    if not D:
        return None
    chips = "".join(f'<button data-j="{k}"{" class=on" if k == "21d" else ""}>{r}</button>' for k, r, _ in JANELAS_IBOV)
    blocos = []
    for k, _, _ in JANELAS_IBOV:
        j = D["jan"].get(k)
        if not j:
            continue
        trs = "".join(f'<tr><td class="tk">{s}</td><td>{num(w, 1, suf="%")}</td><td class="{dlt_cls(r)}">{pct(r)}</td><td class="{dlt_cls(c)}">{num(c, 2, "+" if c > 0 else "")}</td></tr>' for s, w, c, r in j["setores"])
        tab_s = f'<table class="compact"><thead><tr><th>Setor</th><th>Peso</th><th>Retorno</th><th>Contrib. p.p.</th></tr></thead><tbody>{trs}</tbody></table>'
        top, bot = j["papeis"][:12], j["papeis"][-12:][::-1]
        def tab(lst, tit):
            tr = "".join(f'<tr><td class="tk">{c}<small>{s[:14]}</small></td><td>{num(w, 2, suf="%")}</td><td class="{dlt_cls(r)}">{pct(r)}</td><td class="{dlt_cls(x)}">{num(x, 2, "+" if x > 0 else "")}</td></tr>' for c, s, w, r, x in lst)
            return f'<table class="compact"><thead><tr><th>{tit}</th><th>Peso</th><th>Var.</th><th>p.p.</th></tr></thead><tbody>{tr}</tbody></table>'
        cab = (f'<p class="note" style="margin:0 0 8px">Ibovespa {num(j["indice"], 2, "+" if j["indice"] and j["indice"] > 0 else "", "%") if j["indice"] is not None else "—"} de {j["t0"][8:]}/{j["t0"][5:7]} a {j["t"][8:]}/{j["t"][5:7]}; soma das contribuições {num(j["soma"], 2, "+" if j["soma"] > 0 else "", " p.p.")}; '
               f'erro {num(j["erro"], 2, "+" if j["erro"] and j["erro"] > 0 else "", " p.p.") if j["erro"] is not None else "—"}. Método: {j["metodo"]}.</p>')
        blocos.append(f'<div data-j="{k}"{"" if k == "21d" else " style=display:none"}>{cab}<div class="grid3"><div>{tab_s}</div><div>{tab(top, "Maiores contribuições")}</div><div>{tab(bot, "Menores contribuições")}</div></div></div>')
    corpo = f'<div class="dec"><div class="janela" style="justify-content:flex-start;margin-bottom:8px">{chips}</div>{"".join(blocos)}</div>'
    return slide("Macro", "ibov-decomp", "Ibovespa · decomposição",
                 corpo, "Quem puxou e quem segurou o índice. Identidade do índice: Σ quantidade teórica × preço ÷ redutor; a quantidade já reinveste o dividendo, então a soma bate com o índice.",
                 f"B3: carteira teórica de {D.get('data', '—')} ({sum(1 for _ in D['jan'].get('dia', {}).get('papeis', []))} papéis, {D.get('fotos', 0)} fotografias diárias), fechamentos oficiais (COTAHIST) e proventos (canal de listadas); último ponto intraday do Yahoo. Quantidade na data inicial: fotografia do dia ou reconstruída dos proventos (units aproximadas). Janela que cruza rebalanceamento sem fotografia: peso atual × retorno.")


def dy_ibov() -> dict:
    """Lê data/ibov_dy.json (série exata diária, papéis de hoje, histórico mensal aproximado)."""
    p = config.DATA / "ibov_dy.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def analise_papeis(M: dict) -> dict | None:
    """Variação diária e de 5 pregões de cada papel do Ibovespa (e BDRs acompanhados), com alertas de comportamento fora
    do padrão: |retorno do dia| ≥ ALERTA_Z desvios-padrão dos retornos diários dos últimos 60 pregões, ou volume
    financeiro ≥ ALERTA_VOL × a média de 21 pregões. Fechamentos e volumes do COTAHIST; último preço intraday (Yahoo)
    quando é mais novo que o último fechamento (o volume do dia corrente só entra depois do COTAHIST do dia)."""
    from fontes import b3 as _b3
    import math
    pc = config.DATA / "ibov_comp.json"
    if not pc.exists():
        return None
    C = json.loads(pc.read_text(encoding="utf-8"))
    itens = {i["cod"]: i for i in C.get("itens", [])}
    intr = C.get("intraday") or {}
    S = _b3.series_todas(("fechamento", "quantidade", "volume"), desde="2025-06-01")
    zlim, vlim = getattr(config, "ALERTA_Z", 2.0), getattr(config, "ALERTA_VOL", 2.0)
    linhas, alertas = [], []
    for cod in sorted(set(itens) | set(getattr(config, "BDRS", []))):
        s = [r for r in S.get(cod, []) if r[1]]
        if len(s) < 25:
            continue
        fech = [r[1] for r in s]; vols = [r[3] for r in s]
        data_f = s[-1][0]
        preco, data_p = fech[-1], data_f
        q = intr.get(cod) or {}
        if q.get("preco") and q.get("data") and q["data"] > data_f:
            preco, data_p = float(q["preco"]), q["data"]
        base1 = fech[-1] if data_p > data_f else fech[-2]           # fechamento anterior ao preço mostrado
        r1 = preco / base1 - 1 if base1 else None
        i5 = -5 if data_p > data_f else -6
        r5 = preco / fech[i5] - 1 if len(fech) >= 6 and fech[i5] else None
        i21 = -21 if data_p > data_f else -22
        r21 = preco / fech[i21] - 1 if len(fech) >= 22 and fech[i21] else None
        rets = [math.log(fech[i] / fech[i - 1]) for i in range(max(1, len(fech) - 60), len(fech)) if fech[i - 1]]
        sig = (sum((x - sum(rets) / len(rets)) ** 2 for x in rets) / (len(rets) - 1)) ** 0.5 if len(rets) > 10 else None
        z = (math.log(1 + r1) / sig) if (sig and r1 is not None and r1 > -1) else None
        vmed = sum(vols[-22:-1]) / 21 if len(vols) >= 22 else None
        vrel = (vols[-1] / vmed) if vmed else None
        flags = []
        if z is not None and abs(z) >= zlim:
            flags.append(f"oscilação {num(r1 * 100, 1, '+' if r1 > 0 else '', '%')} = {num(abs(z), 1)}σ")
        if vrel is not None and vrel >= vlim:
            flags.append(f"volume {num(vrel, 1)}× a média ({data_f[8:]}/{data_f[5:7]})")
        it = itens.get(cod, {})
        lin = {"cod": cod, "setor": it.get("setor", "BDR" if cod in getattr(config, "BDRS", []) else "—"), "peso": it.get("peso"), "preco": preco, "data": data_p,
               "r1": r1, "r5": r5, "r21": r21, "vol": vols[-1], "vrel": vrel, "z": z, "sig": sig, "flags": flags}
        linhas.append(lin)
        if flags:
            alertas.append({"cod": cod, "txt": " e ".join(flags), "score": (abs(z) if z is not None else 0) + (vrel if vrel else 0)})
    # tempo real (vigia.py neste PC durante o pregão): preço, z e volume projetado do dia sobrepõem o cálculo acima
    tr_hora = None
    ptr = config.DATA / "alertas_tempo_real.json"
    if ptr.exists():
        try:
            TR = json.loads(ptr.read_text(encoding="utf-8"))
            if TR.get("hora", "")[:10] == date.today().isoformat():
                tr_hora = TR["hora"]
                por = {l["cod"]: l for l in linhas}
                for cod, q in TR.get("papeis", {}).items():
                    l = por.get(cod)
                    if not l:
                        continue
                    l.update({"preco": q["preco"], "data": q["hora"][:10], "r1": q["r1"], "z": q["z"], "sig": q.get("sig") or l["sig"], "flags": q["flags"], "tempo_real": q["hora"][11:]})
                    if q.get("vrel") is not None:
                        l["vrel"] = q["vrel"]; l["vol_proj"] = True
                    if q.get("fin_proj"):
                        l["vol"] = q["fin_proj"]             # coluna R$ mi passa a ser a estimativa do dia (≈)
                alertas = [{"cod": a["cod"], "txt": a["txt"], "score": a["score"]} for a in TR.get("alertas", [])]
        except Exception as e:
            print(f"  alertas em tempo real: {e}", file=sys.stderr)
    alertas.sort(key=lambda a: -a["score"])
    return {"linhas": linhas, "alertas": alertas, "n": len(linhas), "data": max((l["data"] for l in linhas), default="—"), "tempo_real": tr_hora}


def slide_papeis_ibov(M: dict) -> tuple[str, str] | None:
    """Painel de papéis: todos os constituintes do Ibovespa e BDRs acompanhados, com variação do dia, 5 e 21 pregões,
    volume relativo e z-score; alertas no topo; linhas fora do padrão destacadas."""
    P = analise_papeis(M)
    if not P or not P["linhas"]:
        return None
    zlim, vlim = getattr(config, "ALERTA_Z", 2.0), getattr(config, "ALERTA_VOL", 2.0)
    L = sorted(P["linhas"], key=lambda l: (-(abs(l["z"]) if l["z"] is not None else 0)))
    _pl = {r["cod"]: r for r in ((valuation_memo(M) or {}).get("linhas") or [])}
    def cls_z(l):
        return ' style="background:rgba(220,38,38,.08)"' if (l["z"] is not None and abs(l["z"]) >= zlim) else (' style="background:rgba(37,99,235,.07)"' if (l["vrel"] and l["vrel"] >= vlim) else "")
    tr = "".join(f'<tr{cls_z(l)}><td class="tk">{l["cod"]}<small>{l["setor"]}</small></td><td>{num(l["peso"], 1, suf="%") if l["peso"] else "—"}</td><td>{num(l["preco"], 2)}</td>'
                 f'<td class="{dlt_cls(l["r1"])}">{pct(l["r1"])}</td><td class="{dlt_cls(l["r5"])}">{pct(l["r5"])}</td><td class="{dlt_cls(l["r21"])}">{pct(l["r21"])}</td>'
                 f'<td class="{dlt_cls(l["z"])}">{num(l["z"], 1) if l["z"] is not None else "—"}</td><td>{num(l["sig"] * 100, 1, suf="%") if l["sig"] else "—"}</td>'
                 f'<td{" class=up" if l["vrel"] and l["vrel"] >= vlim else ""}>{num(l["vrel"], 1, suf="×") if l["vrel"] else "—"}</td><td>{"≈ " if l.get("vol_proj") else ""}{num(l["vol"] / 1e6, 0)}</td><td>{num((_pl.get(l["cod"]) or {}).get("pl12"), 1, suf="x")}</td><td class="mut" style="text-align:left">{"; ".join(l["flags"])}</td></tr>'
                 for l in L)
    tab = (f'<table class="mini"><thead><tr><th>Papel</th><th>Peso</th><th>Preço</th><th>Dia</th><th>5 d</th><th>21 d</th><th>z do dia</th><th>σ diário</th><th>Vol. × méd. 21 d</th><th>Vol. R$ mi</th><th><a href="#valuation">P/L 12m</a></th><th style="text-align:left">Alerta</th></tr></thead><tbody>{tr}</tbody></table>')
    al = "".join(f'<li><b>{a["cod"]}</b> · {a["txt"]}</li>' for a in P["alertas"]) or "<li>Nenhum papel fora do padrão hoje.</li>"
    sobe = sorted([l for l in L if l["r1"] is not None], key=lambda l: -l["r1"])[:5]; cai = sorted([l for l in L if l["r1"] is not None], key=lambda l: l["r1"])[:5]
    def mini(lst, tit):
        return f'<table class="mini"><thead><tr><th>{tit}</th><th>Dia</th><th>5 d</th></tr></thead><tbody>' + "".join(f'<tr><td class="tk">{l["cod"]}</td><td class="{dlt_cls(l["r1"])}">{pct(l["r1"])}</td><td class="{dlt_cls(l["r5"])}">{pct(l["r5"])}</td></tr>' for l in lst) + "</tbody></table>"
    tr_txt = f' · tempo real {P["tempo_real"][11:]} (MT5)' if P.get("tempo_real") else " · último fechamento"
    corpo = (f'<div class="grid3" style="align-items:start;margin-bottom:10px"><div><h2 style="font-size:13px;margin:0 0 4px">Alertas · {P["data"][8:]}/{P["data"][5:7]}{tr_txt}</h2><ul class="sinais">{al}</ul></div>'
             f'<div>{mini(sobe, "Maiores altas do dia")}</div><div>{mini(cai, "Maiores quedas do dia")}</div></div>'
             f'<div style="overflow-x:auto">{tab}</div>')
    return slide("Macro", "papeis-ibov", "Papéis do Ibovespa · variação e alertas", corpo,
                 f"Os {P['n']} papéis do índice e os BDRs acompanhados, ordenados pelo tamanho do movimento do dia em desvios-padrão. Vermelho = oscilação fora do padrão (≥ {num(zlim, 0)}σ); azul = volume fora do padrão (≥ {num(vlim, 0)}× a média).",
                 f"Fechamentos e volumes B3 (COTAHIST); último preço intraday do Yahoo quando mais novo que o fechamento. z = ln(1 + retorno do dia) ÷ desvio-padrão dos retornos diários de 60 pregões; volume relativo = volume financeiro do último pregão fechado ÷ média dos 21 anteriores. Limites em config.ALERTA_Z e config.ALERTA_VOL.")


def analise_valuation(M: dict) -> dict | None:
    """Múltiplos 12 meses à frente de cada papel do screening com o preço de tela:
    - P/L e dividend yield: LPA/DPA do ano corrente e do seguinte do BTG Stock Guide (fontes/lucros_casas.py), interpolados
      por dias até 31/12;
    - EV/EBITDA: EBITDA e dívida líquida do guia (empresa), valor de mercado do guia andando com o preço do papel principal;
    - P/VP: patrimônio dos controladores do último ITR/DFP na CVM ÷ ações em circulação (fontes/cvm_pl.py).
    Agregados do Ibovespa e por setor com as quantidades teóricas da carteira (ibov_comp.json): Σ q·preço ÷ Σ q·LPA,
    Σ q·preço ÷ Σ q·VPA, Σ q·DPA ÷ Σ q·preço; EV/EBITDA = Σ EV ÷ Σ EBITDA por empresa. P/L com série diária desde o 1º guia."""
    from fontes import b3 as _b3, lucros_casas as LC, cvm_pl
    L = LC.carrega()
    if not L.get("btg"):
        return None
    PV = cvm_pl.carrega()
    FX = LC.fator_cambio(L)                       # efeito cambial nas empresas que o BTG modela em dólar (revisão sem câmbio)
    SA0 = LC.serie_ajustada(L)
    P = analise_papeis(M) or {"linhas": []}
    por = {l["cod"]: l for l in P["linhas"]}
    pc = config.DATA / "ibov_comp.json"
    C = json.loads(pc.read_text(encoding="utf-8")) if pc.exists() else {}
    itens = {i["cod"]: i for i in C.get("itens", [])}
    ini = min(p[0] for pts in L["btg"].values() for p in pts)
    S = _b3.series_todas(("fechamento",), desde=ini)
    fech = {tk: {r[0]: r[1] for r in v if r[1]} for tk, v in S.items()}
    hoje = date.today().isoformat()
    sem_pv = ("PETR3", "PETR4", "VALE3")

    ptr = config.DATA / "alertas_tempo_real.json"         # papéis fora do painel (EZTC3, MOVI3...): preço do vigia
    TRp = {}
    try:
        _T = json.loads(ptr.read_text(encoding="utf-8")) if ptr.exists() else {}
        if (_T.get("hora") or "")[:10] == hoje:
            TRp = _T.get("papeis") or {}
    except Exception:
        pass

    def preco_de(tk):
        l = por.get(tk) or {}
        f_tk = sorted((fech.get(tk) or {}).items())
        if tk in LC.SO_EXTERIOR:                          # PicPay: sem BDR, preço do último guia (US$)
            return (L["btg"].get(tk) or [[None] * 7])[-1][6]
        return l.get("preco") or (TRp.get(tk) or {}).get("preco") or (f_tk[-1][1] if f_tk else None)

    import trades as _tr
    fx_tela = _tr._fx(hoje)                                  # dólar de tela (WDO do vigia) para os BDRs de empresas em dólar
    # setor dos papéis fora do Ibov: o setor do Ibov mais comum entre os papéis com o mesmo setor no guia do BTG
    from collections import Counter as _C
    sg = L.get("setor_guia") or {}
    _cont = {}
    for tk, it in itens.items():
        if sg.get(tk):
            _cont.setdefault(sg[tk], _C())[it.get("setor")] += 1
    setor_de = {k: c.most_common(1)[0][0] for k, c in _cont.items()}

    linhas = []
    try:
        JPMF = json.loads(LC.JPM_ARQ.read_text(encoding="utf-8")) if LC.JPM_ARQ.exists() else {}
    except Exception:
        JPMF = {}
    extra = set(getattr(config, "VALUATION_EXTRA", []))
    from datetime import timedelta as _td0
    lim_guia = (date.fromisoformat(max(L.get("guias") or [hoje])) - _td0(days=30)).isoformat()
    for tk in sorted((set(por) | set(config.UNIVERSO) | extra) & (set(L["btg"]) | set(PV))):
        pts = LC.lpas(tk, L, fech) if tk in L["btg"] else []
        X = LC.extras(tk, L, fech) if tk in L["btg"] else []
        pv = PV.get(tk) or {}
        velho = pts[-1][0] if (pts and pts[-1][0] < lim_guia) else None
        if velho:                 # empresa que saiu do guia (BPAC11 em mai/26, JBS congelada): lucro velho não entra no múltiplo
            pts, X = [], []
        if not pts and not pv and not velho:
            continue
        l = por.get(tk) or {}
        preco = preco_de(tk)
        it = itens.get(tk) or {}
        st = it.get("setor") or setor_de.get(sg.get(tk)) or l.get("setor") or "—"
        r = {"cod": tk, "setor": st, "ibov": tk in itens, "peso": it.get("peso"), "preco": preco, "pl12": None, "obs": "",
             "ano0": None, "pl0": None, "pl1": None, "cresc": None, "rev": None, "dpl": None, "base": "", "serie": [], "lpa": pts,
             "ev12": None, "dy12": None, "x": X[-1] if X else None,
             "pvp": (preco / pv["vpa"]) if (preco and pv.get("vpa") and pv["vpa"] > 0) else None, "vpa": pv.get("vpa"), "pl_data": pv.get("data")}
        if velho:
            r["obs"] = f"fora do guia desde {velho[8:]}/{velho[5:7]}"
        if pts:
            ult = pts[-1]
            e12, obs = LC.lpa12(ult, hoje)
            if ult[4] == "dólar" and fx_tela and LC.dolar(ult[0]):   # BDR de empresa em dólar: lucro ao dólar de tela
                k = fx_tela / LC.dolar(ult[0])
                ult = (ult[0], ult[1], ult[2] * k if ult[2] else None, ult[3] * k if ult[3] else None, ult[4])
                pts = pts[:-1] + [ult]
                r["lpa"] = pts
                e12 = e12 * k if e12 else None
            ser = LC.serie_pl(tk, L, fech)
            pl = preco / e12 if (preco and e12 and e12 > 0) else None
            r.update({"pl12": pl, "obs": obs, "ano0": ult[1], "base": ult[4], "serie": ser,
                      "pl0": preco / ult[2] if (preco and ult[2] and ult[2] > 0) else None,
                      "pl1": preco / ult[3] if (preco and ult[3] and ult[3] > 0) else None,
                      "cresc": (ult[3] / ult[2] - 1) if (ult[2] and ult[3] and ult[2] > 0) else None,
                      "rev": LC.revisao(tk, L, SA0), "mtm": "usd" if tk in FX[1] else ("mtm" if tk in FX[2] else ""),
                      "dpl": (pl - ser[0][1]) if (pl and ser) else None,
                      # estimativa do último guia trocada pela do relatório de empresa do BTG, mais novo (lucros_casas)
                      "rel": (lambda x: x if (x and x.get("ate") == ((L.get("btg") or {}).get(tk) or [[None]])[-1][0]) else None)(
                          (L.get("relatorio_btg") or {}).get(tk))})
        elif tk in JPMF and preco:       # 02/12/2026: fora do guia do BTG (BPAC11) -> LPA do JPM; só a linha, não os agregados
            j = JPMF[tk]
            e12, _ = LC.lpa12((j["data"], j["ano0"], j["lpa0"], j["lpa1"], "JPM"), hoje)
            if e12 and e12 > 0:
                r.update({"pl12": preco / e12, "obs": f"lucro do JPM ({j['data'][8:]}/{j['data'][5:7]})", "ano0": j["ano0"], "base": "JPM",
                          "pl0": preco / j["lpa0"] if j["lpa0"] and j["lpa0"] > 0 else None,
                          "pl1": preco / j["lpa1"] if j["lpa1"] > 0 else None,
                          "cresc": (j["lpa1"] / j["lpa0"] - 1) if j["lpa0"] and j["lpa0"] > 0 else None})
        if r["x"]:
            r["ev12"] = LC.ev_ebitda12(r["x"], preco_de(r["x"]["prim"]), hoje)
            r["dy12"] = LC.dy12(r["x"], preco, hoje)
        linhas.append(r)
    lin = {r["cod"]: r for r in linhas}

    def agrega(sel):
        """Série diária Σ q·fechamento ÷ Σ q·LPA 12m dos papéis em sel (só os que têm LPA no dia)."""
        nu, de = {}, {}
        for tk in sel:
            q = (itens.get(tk) or {}).get("q")
            pts = lin[tk]["lpa"] if tk in lin else []
            if not q or not pts:
                continue
            j = -1
            for d in sorted(fech.get(tk, {})):
                if d < pts[0][0]:
                    continue
                while j + 1 < len(pts) and pts[j + 1][0] <= d:
                    j += 1
                e, _ = LC.lpa12(pts[j], d)
                if e is None:
                    continue
                nu[d] = nu.get(d, 0) + q * fech[tk][d]
                de[d] = de.get(d, 0) + q * e
        tot = {}
        for tk in sel:
            q = (itens.get(tk) or {}).get("q")
            if q:
                for d, v in fech.get(tk, {}).items():
                    tot[d] = tot.get(d, 0) + q * v
        cob_d = {d: nu[d] / tot[d] for d in nu if tot.get(d)}
        alvo = 0.9 * max(cob_d.values(), default=0)      # Petrobras e Vale não estão no guia antigo: a série só começa com o índice coberto
        return [[d, nu[d] / de[d]] for d in sorted(nu) if de[d] > 0 and cob_d.get(d, 0) >= alvo]

    def agrega_hoje(sel):
        """Agregados de hoje com o preço de tela: P/L, P/VP, DY (quantidades teóricas) e EV/EBITDA (Σ EV ÷ Σ EBITDA por empresa)."""
        a = {"pl": [0.0, 0.0], "pvp": [0.0, 0.0], "dy": [0.0, 0.0]}
        ev = eb = 0.0
        empresas = set()
        w = LC.peso_ano(hoje)
        for tk in sel:
            r, q = lin.get(tk), (itens.get(tk) or {}).get("q")
            if not (r and q and r["preco"]):
                continue
            v = q * r["preco"]
            if r["lpa"]:
                e, _ = LC.lpa12(r["lpa"][-1], hoje)
                if e is not None:
                    a["pl"][0] += v; a["pl"][1] += q * e
            if r["vpa"] and r["vpa"] > 0:
                a["pvp"][0] += v; a["pvp"][1] += q * r["vpa"]
            if r["dy12"] is not None:
                a["dy"][0] += q * r["dy12"] * r["preco"]; a["dy"][1] += v
            x = r["x"]
            if x and r["ev12"] and x["prim"] not in empresas:
                empresas.add(x["prim"])
                eb12 = w * x["e0"] + (1 - w) * x["e1"]
                ev += r["ev12"] * eb12; eb += eb12
        return {k: (n / d if d > 0 else None) for k, (n, d) in a.items()} | {"ev": ev / eb if eb > 0 else None}

    cob = [tk for tk in itens if tk in lin and lin[tk]["lpa"]]
    cob_ex = [tk for tk in cob if tk not in sem_pv]
    setores = {}
    for tk in itens:
        if tk in lin:
            setores.setdefault(lin[tk]["setor"], []).append(tk)
    fora = {}
    for r in linhas:
        if not r["ibov"]:
            fora.setdefault(r["setor"], []).append(r["cod"])
    tab_set = []
    for st, tks in setores.items():
        sr = agrega(tks)
        ah = agrega_hoje(tks)
        luc = [(SA0[tk][5][-1][1], SA0[tk][5][0][1]) for tk in tks if tk in SA0 and len(SA0[tk].get(5) or []) >= 2]
        rev = (sum(a for a, _ in luc) / sum(b for _, b in luc) - 1) if luc and sum(b for _, b in luc) > 0 else None
        tab_set.append({"setor": st, "n": len(tks), "tks": tks, "fora": fora.get(st, []), "pl": ah["pl"] or (sr[-1][1] if sr else None), "pl_ini": sr[0][1] if sr else None,
                        "rev": rev, "pvp": ah["pvp"], "dy": ah["dy"], "ev": ah["ev"], "peso": sum((itens[tk].get("peso") or 0) for tk in tks)})
    tab_set.sort(key=lambda r: r["pl"] if r["pl"] else 999)
    # ---------------------------------------------------------------- revisões de lucro (direção e intensidade)
    from datetime import timedelta as _td
    JAN = [("1 sem", 7), ("1 mês", 30), ("3 meses", 91)]
    LIM = 0.01                                             # revisão abaixo de 1% = ruído
    SA = LC.serie_ajustada(L)                              # lucro sem câmbio/movimentos comuns do guia, com o ruído de arredondamento
    empresas = {}                                          # 1 ticker por empresa (PETR3/PETR4, BBDC3/BBDC4)
    for r in linhas:
        if r["cod"] in L["btg"] and r["cod"] in itens:
            nome = LC.REV.get(r["cod"], (r["cod"], 0))[0]
            empresas.setdefault(nome, r["cod"])
    def rev_emp(tk, dias, i):
        """(lucro hoje, lucro na base, ruído) da série ajustada"""
        ser = (SA.get(tk) or {}).get(i) or []
        if not ser:
            return None
        d1, v1, r1 = ser[-1]
        lim_d = (date.fromisoformat(d1) - _td(days=dias)).isoformat()
        base = next((x for x in reversed(ser) if x[0] <= lim_d), None)
        return (v1, base[1], r1 + base[2]) if base else None
    def celula(tks, dias, i):
        pares = {tk: rev_emp(tk, dias, i) for tk in tks}
        pares = {tk: v for tk, v in pares.items() if v}
        if not pares:
            return None
        revs = {tk: b / a - 1 for tk, (b, a, _) in pares.items()}
        ruid = {tk: r for tk, (_, _, r) in pares.items()}
        up = sorted([tk for tk, v in revs.items() if v >= LIM + ruid[tk]], key=lambda t: -revs[t])
        dn = sorted([tk for tk, v in revs.items() if v <= -LIM - ruid[tk]], key=lambda t: revs[t])
        inten = sum(b for b, _, _ in pares.values()) / sum(a for _, a, _ in pares.values()) - 1
        n = len(pares)
        larga = lambda k: k >= 2 and k >= 0.4 * n
        if inten <= -0.02 and larga(len(dn)):
            rot = "cortes disseminados"
        elif inten >= 0.02 and larga(len(up)):
            rot = "upgrades disseminados"
        elif inten <= -LIM or (dn and not up and inten < 0):
            rot = "corte pontual"
        elif inten >= LIM or (up and not dn and inten > 0):
            rot = "upgrade pontual"
        else:
            rot = "estável"
        # quem mais pesou (variação absoluta de lucro)
        drv = max(pares, key=lambda t: abs(pares[t][0] - pares[t][1])) if (up or dn) else None
        return {"inten": inten, "up": up, "dn": dn, "n": n, "rot": rot, "drv": drv, "revs": revs}
    por_setor = {}
    for nome, tk in empresas.items():
        por_setor.setdefault(lin[tk]["setor"], []).append(tk)
    mapa_rev = []
    for st, tks in sorted(por_setor.items()):
        cel = {j: celula(tks, d, 5) for j, d in JAN}
        cel["1 mês " + str(int(hoje[:4]))] = celula(tks, 30, 4)
        mapa_rev.append({"setor": st, "n": len(tks), "cel": cel, "peso": sum((itens.get(t) or {}).get("peso") or 0 for t in tks)})
    todos = [tk for tk in empresas.values() if tk in itens]
    mapa_ibov = {j: celula(todos, d, 5) for j, d in JAN} | {"1 mês " + str(int(hoje[:4])): celula(todos, 30, 4)}
    # P/L 1 mês: preço × revisão × calendário (rolagem do 12m), por setor e Ibov, com as quantidades teóricas
    def decomp(tks, dias=30):
        t0 = (date.fromisoformat(hoje) - _td(days=dias)).isoformat()
        p1 = p0 = e_now = e_now_g0 = e_t0 = 0.0
        ok = 0
        for tk in tks:
            q, r = (itens.get(tk) or {}).get("q"), lin.get(tk)
            if not (q and r and r["lpa"] and r["preco"]):
                continue
            ds = [d for d in sorted(fech.get(tk, {})) if d <= t0]
            if not ds:
                continue
            d0 = ds[-1]
            g0 = next((pt for pt in reversed(r["lpa"]) if pt[0] <= d0), None)
            g1 = r["lpa"][-1]
            if not g0:
                continue
            a, _ = LC.lpa12(g1, hoje); b, _ = LC.lpa12(g0, hoje); c, _ = LC.lpa12(g0, d0)
            if not (a and b and c) or a <= 0 or b <= 0 or c <= 0:
                continue
            p1 += q * r["preco"]; p0 += q * fech[tk][d0]
            e_now += q * a; e_now_g0 += q * b; e_t0 += q * c
            ok += 1
        if not ok or not (p0 and e_t0 and e_now_g0):
            return None
        preco, rev, cal = p1 / p0 - 1, e_now / e_now_g0 - 1, e_now_g0 / e_t0 - 1
        return {"pl0": p0 / e_t0, "pl1": p1 / e_now, "preco": preco, "rev": rev, "cal": cal, "n": ok}
    # nível do P/L: todas as classes da carteira (o mapa de revisões é por empresa; aqui, PETR3 e PETR4 pesam as duas,
    # senão o Ibov da decomposição sai sem 9,7% de Petrobras e diverge do tile)
    dec = [{"setor": st, **d} for st, tks in setores.items() for d in [decomp([t for t in tks if t in itens])] if d]
    dec.sort(key=lambda d: d["pl1"] / d["pl0"] - 1)
    dec_ibov = decomp(cob)
    # eventos do último mês (gravados pelo coletor local com o relatório que os explica)
    lim_ev = (date.fromisoformat(max(L.get("guias") or [hoje])) - _td(days=30)).isoformat()
    tela = set(lin)
    evs = [e for e in (L.get("eventos") or []) if e["data"] >= lim_ev and (e["tk"] in tela or any(t in tela for t in LC.MAPA_BTG.get(e["empresa"], [])))
           and not (e["tk"] in FX[2] and max(abs(v) for v in e["var"].values() if v is not None) < 0.05)]   # PRIO: marcação diária fora da lista
    evs.sort(key=lambda e: -max(abs(v) for v in e["var"].values() if v is not None) if any(v is not None for v in e["var"].values()) else 0)
    revisoes = {"mapa": mapa_rev, "ibov": mapa_ibov, "janelas": [j for j, _ in JAN] + ["1 mês " + str(int(hoje[:4]))],
                "dec": dec, "dec_ibov": dec_ibov, "eventos": evs[:14], "hist_ini": min(L.get("guias") or [hoje])}
    ah, ahx = agrega_hoje(cob), agrega_hoje(cob_ex)
    tudo = agrega_hoje([tk for tk in itens if tk in lin])
    s_ib, s_ex = agrega(cob), agrega(cob_ex)
    # pregão em andamento (preço de tela mais novo que o último fechamento): ponto de hoje nas séries e nas minisséries
    if P.get("tempo_real") and P["tempo_real"][:10] == hoje:
        for ser, v in ((s_ib, ah["pl"]), (s_ex, ahx["pl"])):
            if v and (not ser or ser[-1][0] < hoje):
                ser.append([hoje, v])
        for r in linhas:
            if r["pl12"] and r["serie"] and r["serie"][-1][0] < hoje:
                r["serie"] = r["serie"] + [(hoje, r["pl12"])]
    return {"linhas": linhas, "ibov": s_ib, "ibov_ex": s_ex, "ibov_hoje": ah["pl"], "ibov_ex_hoje": ahx["pl"],
            "ibov_pvp": tudo["pvp"], "ibov_dy": ah["dy"], "ibov_ev": ahx["ev"],
            "cob_peso": sum((itens[tk].get("peso") or 0) for tk in cob), "setores": tab_set, "ini": ini,
            "guia": max(L.get("guias") or [ini]), "sem": sorted(set(itens) - set(cob)), "tempo_real": P.get("tempo_real"),
            "ano0": next((r["ano0"] for r in linhas if r["ano0"]), int(hoje[:4])),
            "pl_data": max((r["pl_data"] for r in linhas if r["pl_data"]), default=None), "revisoes": revisoes}


def valuation_memo(M: dict) -> dict | None:
    """analise_valuation uma vez por build (o painel, o slide do Ibov e o de valuation usam o mesmo resultado)."""
    if "_valuation" not in M:
        try:
            M["_valuation"] = analise_valuation(M)
        except Exception as e:
            print(f"  valuation: {e}", file=sys.stderr)
            M["_valuation"] = None
    return M["_valuation"]


REV_COR = {"cortes disseminados": "rgba(220,38,38,.20)", "corte pontual": "rgba(220,38,38,.07)",
           "upgrades disseminados": "rgba(22,163,74,.20)", "upgrade pontual": "rgba(22,163,74,.08)", "estável": "transparent"}
BTG_URL = "https://www.btgpactual.com/research/report-view/"


def _rev_cel(c) -> str:
    """Célula do mapa de revisões: intensidade (lucro do setor) + amplitude (↓ cortes ↑ altas / n), cor pelo rótulo."""
    if not c:
        return '<td class="mut" title="histórico de guias ainda curto para a janela">—</td>'
    lst = lambda ks: ", ".join(f'{k} {pct(c["revs"][k], 0)}' for k in ks[:6])
    tip = c["rot"] + (f' · cortes: {lst(c["dn"])}' if c["dn"] else "") + (f' · altas: {lst(c["up"])}' if c["up"] else "")
    cor = dlt_cls(c["inten"] if abs(c["inten"]) >= 0.001 else None)
    return (f'<td style="background:{REV_COR[c["rot"]]}" title="{tip}"><b class="{cor}">{pct(c["inten"])}</b>'
            f'<small class="mut"> ↓{len(c["dn"])} ↑{len(c["up"])}/{c["n"]}</small></td>')


def bloco_revisoes(V: dict) -> str:
    """Revisões de lucro no slide de valuation: mapa setor × janela, P/L decomposto (preço, revisão, calendário) e eventos."""
    R = V.get("revisoes")
    if not R:
        return ""
    J = R["janelas"]
    cab = "".join(f"<th>{j}</th>" for j in J)
    chave = lambda m: (m["cel"].get("1 mês") or m["cel"].get("1 sem") or {"inten": 0})["inten"]
    linhas = "".join(f'<tr><td style="text-align:left">{m["setor"]}<small> · {m["n"]}</small></td>' + "".join(_rev_cel(m["cel"].get(j)) for j in J) + "</tr>"
                     for m in sorted(R["mapa"], key=chave))
    linhas += '<tr style="border-top:2px solid var(--grid)"><td style="text-align:left"><b>Ibovespa</b></td>' + "".join(_rev_cel(R["ibov"].get(j)) for j in J) + "</tr>"
    leg = "".join(f'<span><i style="background:{c};border:1px solid var(--grid)"></i>{k}</span>' for k, c in REV_COR.items() if k != "estável")
    mapa = (f'<div><h2 style="font-size:13px;margin:0 0 4px">Revisões de lucro {V["ano0"] + 1} por setor · direção e intensidade</h2>'
            f'<table class="mini" style="width:100%"><thead><tr><th style="text-align:left">Setor · empresas</th>{cab}</tr></thead><tbody>{linhas}</tbody></table>'
            f'<div class="legend" style="margin-top:4px;font-size:11px">{leg}</div>'
            f'<p class="note" style="font-size:11px;margin:2px 0 0">Valor = variação do lucro somado do setor na janela (guias do BTG, sem o câmbio nas empresas em dólar); '
            f'↓/↑ = empresas com corte/alta ≥ 1%. Disseminado = lucro do setor ±2% e ≥ 40% das empresas na mesma direção. '
            f'A última coluna é o lucro {V["ano0"]}. Passe o mouse para ver os nomes.</p></div>')

    def dline(nome, d, forte=False):
        if not d:
            return ""
        dp = d["pl1"] / d["pl0"] - 1
        b = (lambda x: f"<b>{x}</b>") if forte else (lambda x: x)
        return (f'<tr><td style="text-align:left">{b(nome)}</td><td>{num(d["pl0"], 1, suf="x")} → {b(num(d["pl1"], 1, suf="x"))}</td>'
                f'<td class="{dlt_cls(-dp)}">{pct(dp)}</td><td class="{dlt_cls(d["preco"])}">{pct(d["preco"])}</td>'
                f'<td class="{dlt_cls(d["rev"])}">{pct(d["rev"])}</td><td class="mut">{pct(d["cal"])}</td></tr>')
    if R.get("dec") or R.get("dec_ibov"):
        dec = (f'<div><h2 style="font-size:13px;margin:0 0 4px">Por que o P/L mudou · último mês</h2>'
               f'<table class="mini" style="width:100%"><thead><tr><th style="text-align:left">Setor</th><th>P/L 12m</th><th>Δ P/L</th><th>Preço</th><th>Revisão</th><th>Calendário</th></tr></thead>'
               f'<tbody>{dline("Ibovespa", R.get("dec_ibov"), True)}{"".join(dline(d["setor"], d) for d in R["dec"])}</tbody></table>'
               f'<p class="note" style="font-size:11px;margin:2px 0 0">P/L de hoje ÷ P/L de 1 mês atrás = (1 + preço) ÷ [(1 + revisão) × (1 + calendário)]. '
               f'Revisão = lucro 12m com o guia de hoje contra o de 1 mês atrás, na mesma data; calendário = o 12m à frente anda para {V["ano0"] + 1} com os dias. '
               f'Revisão negativa com P/L subindo = o lucro caiu e o preço não acompanhou.</p></div>')
    else:
        dec = '<div><h2 style="font-size:13px;margin:0 0 4px">Por que o P/L mudou · último mês</h2><p class="note">Histórico de guias ainda curto (precisa de 1 mês).</p></div>'

    def ev(e):
        vs = e["var"]
        def fv(k, ano):
            if k not in vs:
                return ""
            return f'{ano} <b class="{dlt_cls(vs[k])}">{pct(vs[k], 0)}</b>' if vs[k] is not None else f"{ano} sem lucro positivo"
        partes = " · ".join(x for x in (fv("ano1", e["ano0"] + 1), fv("ano0", e["ano0"])) if x)
        r = e.get("relatorio")
        rel = (f' · <a href="{BTG_URL}{r["id"]}" target="_blank" rel="noopener">{r["empresa"]}: {(r["titulo"] or "")[:70]}</a>' if r
               else ' · <span class="mut">sem relatório identificado</span>')
        cam = " <small class=mut>(sem câmbio)</small>" if e.get("cambio") else ""
        return f'<li><b>{e["tk"]}</b> {partes}{cam} · {e["data"][8:]}/{e["data"][5:7]}{rel}</li>'
    evs = "".join(ev(e) for e in R.get("eventos") or []) or "<li>Nenhuma revisão ≥ 1% no último mês.</li>"
    eventos = (f'<div><h2 style="font-size:13px;margin:0 0 4px">Maiores revisões do mês e o relatório que as explica</h2>'
               f'<ul class="sinais" style="font-size:11.6px;line-height:1.35">{evs}</ul></div>')
    return (f'<div style="display:grid;grid-template-columns:5fr 4fr;gap:14px;align-items:start;margin-bottom:10px">{mapa}'
            f'<div style="display:grid;gap:10px">{dec}{eventos}</div></div>')


def slide_valuation(M: dict, V: dict | None = None) -> tuple[str, str] | None:
    """Valuation: múltiplos 12m à frente do Ibovespa (agregado), por setor (clique abre as empresas) e por papel."""
    V = V or valuation_memo(M)
    if not V or not V["linhas"]:
        return None
    S1, S2 = "var(--s1)", "var(--s2)"
    ini = V["ini"]; dd = f"{ini[8:]}/{ini[5:7]}"; gd = f'{V["guia"][8:]}/{V["guia"][5:7]}'
    ib, ibx, h_ib, h_ex = V["ibov"], V["ibov_ex"], V["ibov_hoje"], V["ibov_ex_hoje"]
    ntnb = ((M.get("ntnb_2035") or [[None, None]])[-1] or [None, None])[1]
    ey = 1 / h_ib if h_ib else None
    a0 = V["ano0"]
    def dx(v):
        return num(v, 1, "+" if (v or 0) > 0 else "", "x")
    def x1(v):
        return num(v, 1, suf="x")
    pld = V.get("pl_data") or ""
    tiles = "".join(f'<div class="tile"><div class="l">{l}</div><div class="v">{v}</div><div class="d">{s}</div></div>' for l, v, s in (
        ("Ibovespa · P/L 12m", x1(h_ib), f"{dx(h_ib - ib[0][1])} desde {ib[0][0][8:]}/{ib[0][0][5:7]} · cobre {num(V['cob_peso'], 0, suf='%')} do índice" if (h_ib and ib) else "—"),
        ("Ex-Petrobras e Vale", x1(h_ex), f"{dx(h_ex - ibx[0][1])} desde {ibx[0][0][8:]}/{ibx[0][0][5:7]}" if (h_ex and ibx) else "—"),
        ("EV/EBITDA 12m", x1(V.get("ibov_ev")), "EV atual ÷ EBITDA 12m · ex-Petro e Vale, sem bancos"),
        ("P/VP", num(V.get("ibov_pvp"), 2, suf="x"), f"PL dos controladores, último ITR na CVM (até {pld[5:7]}/{pld[2:4]})" if pld else "CVM"),
        ("Dividend yield 12m", pct(V.get("ibov_dy"), 1, sinal=False), "dividendos esperados ÷ preço"),
        ("EY − NTN-B 2035", num((ey * 100 - ntnb) if (ey and ntnb) else None, 1, suf=" pp"), f"EY {pct(ey, 1, sinal=False)} · NTN-B {num(ntnb, 2, suf='%')}")))
    g = svg_linhas("pl-ibov", [("Ibovespa", S1, ib), ("Ex-Petro e Vale", S2, ibx)], 1, suf="x", W=700, H=190,
                   titulo="P/L 12 meses à frente, agregado (Σ valor ÷ Σ lucro, quantidades teóricas da carteira)")
    lin = {r["cod"]: r for r in V["linhas"]}
    def rsup(r):
        x = r.get("rel")
        if not x:
            return ""
        import html as _h
        t = _h.escape(f'estimativa do relatório do BTG de {x["data"][8:]}/{x["data"][5:7]} ({x.get("titulo") or ""}): o guia diário ainda traz a anterior' + ('; dívida líquida sem arrendamento, do guia (o relatório passou a somar o arrendamento)' if x.get("dl_guia") else ''), quote=True)
        return f'<sup title="{t}">r</sup>'
    def emp(tk):
        r = lin[tk]
        return (f'<tr class="vs-emp" data-s="{{i}}" hidden><td style="text-align:left;padding-left:16px">{tk}</td><td>{num(r["peso"], 1, suf="%")}</td>'
                f'<td><b>{x1(r["pl12"])}</b>{"*" if r["obs"] else ""}{rsup(r)}</td><td>{x1(r["ev12"])}</td><td>{num(r["pvp"], 2, suf="x")}</td><td>{pct(r["dy12"], 1, sinal=False)}</td>'
                f'<td class="{dlt_cls(-r["dpl"] if r["dpl"] is not None else None)}">{dx(r["dpl"])}</td><td class="{dlt_cls(r["rev"])}">{pct(r["rev"])}{ {"usd": "<sup>$</sup>", "mtm": "<sup>~</sup>"}.get(r.get("mtm"), "")}</td></tr>')
    ts = ""
    for i, r in enumerate(V["setores"]):
        d_pl = (r["pl"] - r["pl_ini"]) if (r["pl"] and r["pl_ini"]) else None
        filhos = "".join(emp(tk).replace("{i}", str(i)) for tk in sorted(r["tks"], key=lambda t: lin[t]["pl12"] or 999))
        filhos += "".join(emp(tk).replace("{i}", str(i)).replace(f'>{tk}</td>', f'>{tk} <small class="mut">fora do Ibov</small></td>', 1)
                          for tk in sorted(r.get("fora") or [], key=lambda t: lin[t]["pl12"] or 999))
        ts += (f'<tr class="vs-set" data-s="{i}" style="cursor:pointer" title="clique para abrir as empresas"><td style="text-align:left"><span class="vs-seta">▸</span> {r["setor"]}<small> · {r["n"]}</small></td>'
               f'<td>{num(r["peso"], 1, suf="%")}</td><td><b>{x1(r["pl"])}</b></td><td>{x1(r["ev"])}</td><td>{num(r["pvp"], 2, suf="x")}</td><td>{pct(r["dy"], 1, sinal=False)}</td>'
               f'<td class="{dlt_cls(-d_pl if d_pl is not None else None)}">{dx(d_pl)}</td><td class="{dlt_cls(r["rev"])}">{pct(r["rev"])}</td></tr>{filhos}')
    t_set = (f'<table class="mini vs-tab" style="width:100%"><thead><tr><th style="text-align:left">Setor · papéis <small>(clique abre)</small></th><th>Peso</th><th>P/L 12m</th>'
             f'<th>EV/EBITDA</th><th>P/VP</th><th>DY</th><th>Δ P/L</th><th>Rev. lucro {a0 + 1}</th></tr></thead><tbody>{ts}</tbody></table>'
             '<script>document.querySelectorAll(".vs-tab .vs-set").forEach(function(tr){tr.addEventListener("click",function(){'
             'var s=tr.getAttribute("data-s"),ab=tr.classList.toggle("aberto");tr.querySelector(".vs-seta").textContent=ab?"▾":"▸";'
             'tr.parentNode.querySelectorAll("tr.vs-emp").forEach(function(e){if(e.getAttribute("data-s")===s)e.hidden=!ab;});});});</script>')
    def spark(ser):
        if len(ser) < 2:
            return ""
        vs = [v for _, v in ser]; lo, hi = min(vs), max(vs); W, H = 70, 16
        pts = " ".join(f"{i / (len(vs) - 1) * W:.1f},{H - 1 - ((v - lo) / (hi - lo) * (H - 2) if hi > lo else H / 2):.1f}" for i, v in enumerate(vs))
        return f'<svg width="{W}" height="{H}" viewBox="0 0 {W} {H}" style="vertical-align:middle"><polyline points="{pts}" fill="none" stroke="var(--s1)" stroke-width="1.3"/></svg>'
    def marca(r):
        return {"usd": "<sup>$</sup>", "mtm": "<sup>~</sup>"}.get(r.get("mtm"), "")
    def marca_t(r):
        t = {"usd": "modelada em dólar pelo BTG: revisão sem o efeito do câmbio do guia",
             "mtm": "lucro muda a cada guia (marcação de câmbio/commodity): revisão sem o câmbio, ainda com a marcação"}.get(r.get("mtm"))
        return f' title="{t}"' if t else ""
    Ls = sorted(V["linhas"], key=lambda r: (r["setor"], r["pl12"] if r["pl12"] else 999))
    tr = "".join(f'<tr><td class="tk">{r["cod"]}<small>{r["setor"]}</small></td><td>{num(r["preco"], 2)}</td>'
                 f'<td title="{r["obs"]}"><b>{x1(r["pl12"])}</b>{"*" if r["obs"] else ""}{rsup(r)}</td><td>{x1(r["pl0"])}</td><td>{x1(r["pl1"])}</td>'
                 f'<td>{x1(r["ev12"])}</td><td title="VPA {num(r["vpa"], 2)} · PL de {r["pl_data"] or "—"}">{num(r["pvp"], 2, suf="x")}</td><td>{pct(r["dy12"], 1, sinal=False)}</td>'
                 f'<td class="{dlt_cls(r["cresc"])}">{pct(r["cresc"], 0)}</td><td class="{dlt_cls(r["rev"])}"{marca_t(r)}>{pct(r["rev"])}{marca(r)}</td>'
                 f'<td class="{dlt_cls(-r["dpl"] if r["dpl"] is not None else None)}">{dx(r["dpl"])}</td><td>{spark(r["serie"])}</td>'
                 f'<td class="mut" style="text-align:left">{r["obs"] if r["obs"].startswith("fora") else ("" if r["base"] in ("guia", "") else "P/L do guia sobre o fechamento")}</td></tr>' for r in Ls)
    tab = (f'<table class="mini"><thead><tr><th>Papel</th><th>Preço</th><th>P/L 12m</th><th>P/L {a0}</th><th>P/L {a0 + 1}</th><th>EV/EBITDA 12m</th><th>P/VP</th><th>DY 12m</th>'
           f'<th>Lucro {a0 + 1} ÷ {a0}</th><th>Rev. lucro {a0 + 1}</th><th>Δ P/L</th><th>P/L 12m desde {dd}</th><th></th></tr></thead><tbody>{tr}</tbody></table>')
    bloco_rev = bloco_revisoes(V)
    corpo = (f'<div class="tiles strip" style="grid-template-columns:repeat(6,1fr);margin-bottom:10px">{tiles}</div>'
             f'<div style="display:grid;grid-template-columns:5fr 6fr;gap:14px;align-items:start;margin-bottom:10px">'
             f'<div class="panel" style="padding:10px 14px 4px"><div class="legend"><span><i style="background:{S1}"></i>Ibovespa</span>'
             f'<span><i style="background:{S2}"></i>ex-Petrobras e Vale</span></div>{g}</div><div>{t_set}</div></div>'
             f'{bloco_rev}<div style="overflow-x:auto">{tab}</div>')
    hora = (f'preços de tela {V["tempo_real"][11:16]} (MT5) · guia {gd}' if V.get("tempo_real") else f'último fechamento · guia {gd}')
    return slide("Macro", "valuation", "Valuation · múltiplos 12 meses à frente", corpo,
                 "Quanto o mercado paga pelo lucro, pelo EBITDA e pelo patrimônio, papel a papel e no agregado, e se o múltiplo mexeu por preço ou por revisão.",
                 f"BTG Pactual Stock Guide (LatAm Valuation Summary, diário): LPA = preço do guia ÷ P/L {a0}E e {a0 + 1}E; DPA = DY × preço; EBITDA = valor de mercado ÷ "
                 f"(EV/EBITDA − DL/EBITDA) e DL = DL/EBITDA × EBITDA. EV/EBITDA = EV atual (valor de mercado de tela + dívida líquida de fim de {a0} do BTG) ÷ EBITDA 12m. "
                 f"Lucro, EBITDA e dividendo 12m à frente = {a0} e {a0 + 1} interpolados por dias até 31/12, com o preço de tela (nunca o "
                 f"múltiplo pronto). P/VP = preço ÷ (PL dos controladores do último ITR/DFP na CVM ÷ ações em circulação). Agregados com as quantidades teóricas da "
                 f"carteira atual; fora do guia: {', '.join(V['sem']) or '—'}. * = guia sem lucro {a0} (usa só {a0 + 1}). r = lucro, EBITDA e dívida do relatório de empresa do BTG, mais novo que o guia diário (tabela Financials da capa). Rev. lucro e Δ P/L desde o 1º guia guardado "
                 f"({dd}); Δ negativo (verde) = ficou mais barato. $ = empresa que o BTG modela em dólar: o lucro em reais muda a cada guia com o câmbio, e a "
                 f"revisão desconta esse fator (comum a essas empresas no guia); ~ = lucro marcado a mercado a cada guia (PRIO: câmbio e petróleo). Histórico em data/lucros_casas.json e data/pl_cvm.json. Recalculado a cada build "
                 f"(no pregão, a cada push do vigia ~5 min) com o preço do MT5; o ponto de hoje no gráfico usa esse preço.",
                 canto=f'<span class="mut" style="font-size:12px">{hora}</span>')


def slide_valuation_empresa(M: dict, V: dict | None = None) -> tuple[str, str] | None:
    """Valuation · por empresa: seletor de papel; à esquerda o P/L 12 meses à frente diário (lucro do BTG Stock Guide, desde o
    1º guia guardado, abr/2026) com o Ibovespa como referência; à direita o P/VP diário desde 2020 (fechamento B3 ÷ VPA do
    último balanço JÁ ENTREGUE à CVM, data de recebimento), cada um com a mediana do período. Os cartões seguem o seletor."""
    from statistics import median
    from fontes import b3 as _b3, cvm_pl
    V = V or valuation_memo(M)
    if not V or not V["linhas"]:
        return None
    H = cvm_pl.carrega_hist()
    lin = {r["cod"]: r for r in V["linhas"]}
    S1, S2 = "var(--s1)", "var(--s2)"
    try:
        C = json.loads((config.DATA / "ibov_comp.json").read_text(encoding="utf-8"))
        em_ibov_dados = set(C.get("hist") or {})          # papéis cujo preço já está embutido em #ibov-dados
    except Exception:
        em_ibov_dados = set()
    PR = _b3.series_todas(("fechamento",), desde="2020-01-01")

    def precos(tk):
        return _serie_com_hoje(tk, [(d, v) for d, v in PR.get(tk, []) if v])

    def degraus(tk):      # [[entrega na CVM, VPA, data-base]] crescente: o P/VP de um dia usa o último balanço já público
        st = sorted(((p[1] or p[0]), p[2], p[0], p[3]) for p in H.get(tk, []) if p[2] and p[2] > 0 and p[3])
        out = []
        pr = precos(tk)
        for i, (d, v, base, pl) in enumerate(st):
            out.append([d, v, base])
            if i + 1 >= len(st):
                break
            d2, v2, _, pl2 = st[i + 1]
            r = (pl2 / v2) / (pl / v)                 # ações implícitas do balanço seguinte ÷ deste (desdobramento/grupamento)
            if not (r > 1.5 or r < 1 / 1.5):
                continue
            # o preço da B3 muda no dia do evento, o balanço com o novo nº de ações só chega meses depois: procura entre as duas
            # entregas o pregão em que o preço mudou ~1/r e troca o VPA ali (MGLU3 grupou 10:1 em 27/05/24, ITR de 08/08/24)
            ant = None
            for dp, vp in pr:
                if ant and d <= dp < d2 and vp and ant and abs(math.log((vp / ant) * r)) < math.log(1.25):
                    out.append([dp, v / r, base])
                    break
                ant = vp
        return out

    def pvp_serie(tk):
        pr = precos(tk)
        st = [x for x in degraus(tk) if not pr or x[2] >= pr[0][0]]   # balanço de antes da listagem (IPO) não vale para o preço de depois
        if not st:
            return []
        out, j = [], -1
        for d, v in pr:
            while j + 1 < len(st) and st[j + 1][0] <= d:
                j += 1
            if j >= 0 and v:
                out.append([d, round(v / st[j][1], 4)])
        return out

    extra = set(config.UNIVERSO) | set(getattr(config, "VALUATION_EXTRA", []))
    pl_de = {tk: [[d, round(v, 3)] for d, v in r["serie"]] for tk, r in lin.items() if len(r["serie"]) >= 2}
    # P/VP: papéis do Ibov (preço já embutido) + cobertura/extras (preço embutido aqui); os demais ficariam pesados demais
    pvp_de = {tk: pvp_serie(tk) for tk in sorted(set(H) & (em_ibov_dados | extra))}
    pvp_de = {k: v for k, v in pvp_de.items() if len(v) >= 20}
    ativos = sorted(set(pl_de) | set(pvp_de))
    if not ativos:
        return None
    tk0 = next((t for t in config.UNIVERSO if t in ativos), ativos[0])

    def med(ser):
        return median(v for _, v in ser) if ser else None
    T = {}
    for tk in ativos:
        r = lin.get(tk) or {}
        pl, pv = pl_de.get(tk) or [], pvp_de.get(tk) or []
        vs = sorted(v for _, v in pv)
        pv_at = pv[-1][1] if pv else None
        h = H.get(tk) or []
        T[tk] = {"pl12": r.get("pl12"), "pl_med": med(pl), "pl_ini": pl[0][0] if pl else None, "pl_n": len(pl),
                 "pvp": pv_at, "pvp_med": med(pv), "pvp_min": vs[0] if vs else None, "pvp_max": vs[-1] if vs else None,
                 "pct": (sum(1 for v in vs if v <= pv_at) / len(vs)) if (vs and pv_at) else None, "pvp_ini": pv[0][0] if pv else None,
                 "vpa": h[-1][2] if h else None, "bal": h[-1][0] if h else None, "receb": h[-1][1] if h else None, "pl_bal": h[-1][3] if h else None,
                 "setor": r.get("setor") or "", "preco": (pv and (precos(tk) or [[None, None]])[-1][1]) or r.get("preco"),
                 "ibov": tk in em_ibov_dados}
    def ref_med(ser, dec):
        m = med(ser)
        return [(f"mediana {num(m, dec, suf='x')}", m)] if m else None
    s_pl, s_pv = pl_de.get(tk0) or [], pvp_de.get(tk0) or []
    g1 = svg_linhas("vemp-pl", [(tk0, S1, s_pl), ("Ibovespa", S2, [[d, round(v, 3)] for d, v in V["ibov"]])], 1, suf="x", W=560, H=250,
                    refs=ref_med(s_pl, 1), titulo=f"{tk0} · P/L 12 meses à frente", titulo_base="P/L 12 meses à frente",
                    ativos=ativos, alts={tk: v for tk, v in pl_de.items() if tk != tk0}, medref=True, livre=True)
    g2 = svg_linhas("vemp-pvp", [(tk0, S1, s_pv)], 2, suf="x", W=560, H=250, refs=ref_med(s_pv, 2), titulo=f"{tk0} · P/VP",
                    titulo_base="P/VP", ativos=ativos, alts={tk: precos(tk) for tk in pvp_de if tk not in em_ibov_dados},
                    div={tk: degraus(tk) for tk in pvp_de}, medref=True)
    tiles = "".join(f'<div class="tile"><div class="l" id="vemp-l{i}"></div><div class="v" id="vemp-v{i}"></div><div class="d" id="vemp-d{i}"></div></div>' for i in range(6))
    dados_js = json.dumps(T, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    js = r"""<script>(function(){var A=document.getElementById('vemp-pl'),B=document.getElementById('vemp-pvp');if(!A||!B)return;
var T=JSON.parse(document.getElementById('vemp-dados').textContent),tk0=document.getElementById('vemp-dados').getAttribute('data-tk0');
var dA=JSON.parse(A.querySelector('script.data').textContent),dB=JSON.parse(B.querySelector('script.data').textContent);
var sa=A.parentNode.querySelector('select.ativo'),sb=B.parentNode.querySelector('select.ativo');
function f(v,d,suf){return v==null?'—':v.toLocaleString('pt-BR',{minimumFractionDigits:d,maximumFractionDigits:d})+(suf||'');}
function dt(s){return s?s.slice(8,10)+'/'+s.slice(5,7)+'/'+s.slice(2,4):'—';}
function T6(i,l,v,d){document.getElementById('vemp-l'+i).textContent=l;document.getElementById('vemp-v'+i).innerHTML=v;document.getElementById('vemp-d'+i).textContent=d;}
function tiles(k){var t=T[k]||{};
 T6(0,k+(t.setor?' · '+t.setor:''),f(t.preco,2),'preço de tela');
 T6(1,'P/L 12m à frente',f(t.pl12,1,'x'),t.pl_med?'mediana '+f(t.pl_med,1,'x')+' desde '+dt(t.pl_ini):'sem lucro no guia do BTG');
 T6(2,'P/VP',f(t.pvp,2,'x'),t.pvp_med?'mediana '+f(t.pvp_med,2,'x')+' desde '+dt(t.pvp_ini):'sem balanço na CVM');
 T6(3,'P/VP · onde está na história',t.pct==null?'—':'p'+Math.round(t.pct*100),t.pvp_min?'mín '+f(t.pvp_min,2,'x')+' · máx '+f(t.pvp_max,2,'x'):'');
 T6(4,'VPA',f(t.vpa,2),t.bal?'balanço de '+dt(t.bal)+' · entregue '+dt(t.receb):'');
 T6(5,'PL dos controladores',t.pl_bal?'R$ '+f(t.pl_bal/1000,1,' bi'):'—',t.pct==null?'':(t.pvp>t.pvp_med?'acima':'abaixo')+' da mediana histórica');}
function vazio(svg,on,msg){var p=svg.parentNode,e=p.querySelector('.vemp-vazio');if(!e){e=document.createElement('div');e.className='empty small vemp-vazio';p.appendChild(e);}
 e.textContent=msg;e.style.display=on?'':'none';svg.style.visibility=on?'hidden':'';}
function troca(k){if(sb&&sb.value!==k){sb.value=k;sb.dispatchEvent(new Event('change'));}
 vazio(A,!(k===tk0||dA.alts[k]),k+': sem lucro no guia do BTG');vazio(B,!(dB.div[k]&&dB.div[k].length),k+': sem balanço na CVM');tiles(k);}
if(sa)sa.addEventListener('change',function(){troca(sa.value);});tiles(tk0);
})();</script>"""
    corpo = (f'<div class="tiles strip" style="grid-template-columns:repeat(6,1fr);margin-bottom:10px">{tiles}</div>'
             f'<div class="grid2 vemp" style="align-items:start"><div style="padding:10px 14px 4px"><div class="legend"><span><i style="background:{S1}"></i>papel escolhido</span>'
             f'<span><i style="background:{S2}"></i>Ibovespa (agregado)</span><span><i style="background:var(--mut)"></i>mediana do período</span></div>{g1}</div>'
             f'<div class="semsel" style="padding:10px 14px 4px"><div class="legend"><span><i style="background:{S1}"></i>papel escolhido</span><span><i style="background:var(--mut)"></i>mediana desde 2020</span></div>{g2}</div></div>'
             f'<script type="application/json" id="vemp-dados" data-tk0="{tk0}">{dados_js}</script>{js}')
    ini = V["ini"]
    return slide("Macro", "valuation-empresa", "Valuation · por empresa", corpo,
                 "Escolha o papel: quanto o mercado paga pelo lucro dos próximos 12 meses e pelo patrimônio, dia a dia, contra a própria história.",
                 f"P/L 12m à frente = fechamento ÷ lucro por ação dos próximos 12 meses (lucro {V['ano0']} e {V['ano0'] + 1} do BTG Stock Guide interpolados por dias; "
                 f"série desde o 1º guia guardado, {ini[8:]}/{ini[5:7]}/{ini[:4]}); Ibovespa = agregado da carteira teórica. P/VP = fechamento B3 (sem ajuste) ÷ VPA do último "
                 f"balanço já entregue à CVM (PL dos controladores ÷ ações em circulação do mesmo trimestre, ITR/DFP; a troca de degrau acontece na data de "
                 f"recebimento do documento, não na data-base); desde 1T20, 1º trimestre com a composição do capital nos dados abertos. Mediana do período mostrado. "
                 f"Papéis fora do Ibovespa só os da cobertura e os de config.VALUATION_EXTRA. Histórico em data/pl_cvm_hist.json (mensal) e data/lucros_casas.json.",
                 cls="vemp")


def analise_volume(M: dict) -> dict | None:
    """Volume financeiro dos papéis do Ibovespa (COTAHIST): total diário e média de 21 pregões, e por papel a razão
    volume do dia ÷ média de 21 pregões (excluindo o dia). Base do slide de volume e do sinal no Painel."""
    from fontes import b3 as _b3
    p = config.DATA / "ibov_comp.json"
    if not p.exists():
        return None
    C = json.loads(p.read_text(encoding="utf-8"))
    itens = C.get("itens", [])
    if not itens:
        return None
    S = _b3.series_todas(("fechamento", "quantidade", "volume"), desde="2019-01-01")
    cods = [i["cod"] for i in itens]
    setor = {i["cod"]: i["setor"] for i in itens}
    # total diário dos papéis da carteira atual (proxy do mercado: ~85% do volume de ações da B3)
    tot: dict[str, float] = {}
    for c in cods:
        for d, _, _, v in S.get(c, []):
            tot[d] = tot.get(d, 0.0) + v
    dias = sorted(tot)
    if len(dias) < 30:
        return None
    serie_tot = [[d, tot[d] / 1e9] for d in dias]                     # R$ bi
    mm21 = []
    for i in range(len(serie_tot)):
        jan = [v for _, v in serie_tot[max(0, i - 20):i + 1]]
        mm21.append([serie_tot[i][0], sum(jan) / len(jan)])
    hoje = dias[-1]
    med21 = sum(tot[d] for d in dias[-22:-1]) / 21 / 1e9
    med63 = sum(tot[d] for d in dias[-64:-1]) / 63 / 1e9
    # por papel
    papeis = []
    for c in cods:
        s = S.get(c, [])
        if len(s) < 25 or s[-1][0] != hoje:
            continue
        v_hoje = s[-1][3]
        base = [x[3] for x in s[-22:-1]]
        med = sum(base) / len(base) if base else 0
        var = (s[-1][1] / s[-2][1] - 1) if s[-2][1] else None
        papeis.append({"cod": c, "setor": setor.get(c, ""), "vol": v_hoje / 1e6, "med21": med / 1e6, "razao": (v_hoje / med) if med else None, "var": var})
    papeis.sort(key=lambda r: -(r["razao"] or 0))
    top5 = sorted(papeis, key=lambda r: -r["vol"])[:5]
    conc = sum(r["vol"] for r in top5) / (tot[hoje] / 1e6) if tot.get(hoje) else None
    return {"data": hoje, "hoje": tot[hoje] / 1e9, "med21": med21, "med63": med63, "razao": (tot[hoje] / 1e9 / med21) if med21 else None,
            "serie": serie_tot, "mm21": mm21, "papeis": papeis, "top5": top5, "conc5": conc,
            "anormais": [r for r in papeis if (r["razao"] or 0) >= 1.5], "fracos": [r for r in papeis if r["razao"] is not None and r["razao"] <= 0.5],
            "mercado": _volume_mercado(tot)}


def _volume_mercado(tot_ibov: dict) -> dict | None:
    """Value traded de TODA a B3 à vista (fontes.b3_volume, série diária desde 2019): total, classes, média de 21 pregões,
    ADTV por ano e a fatia dos papéis do Ibovespa no total. None se a série não existe."""
    try:
        from fontes import b3_volume
        B = b3_volume.serie()
    except Exception:
        return None
    if len(B) < 30:
        return None
    # total ex-IBOV11: o exercício das opções de Ibovespa no vencimento (quarta perto do dia 15) entra no COTAHIST como
    # negócio à vista (R$ 35,7 bi em 14/10/2026) e não é negociação do mercado; fica fora do gráfico e da razão sobre a média
    serie = [[d, (r["total"] - r.get("indice", 0)) / 1e9] for d, r in B]
    mm21 = []
    for i in range(len(serie)):
        jan = [v for _, v in serie[max(0, i - 20):i + 1]]
        mm21.append([serie[i][0], sum(jan) / len(jan)])
    fatia = [[d, tot_ibov[d] / (r["total"] - r.get("indice", 0)) * 100] for d, r in B if tot_ibov.get(d) and r["total"] - r.get("indice", 0) > 0]
    por_ano: dict[str, list] = {}
    for d, v in serie:
        por_ano.setdefault(d[:4], []).append(v)
    d_ult, ult = B[-1]
    med21 = sum(v for _, v in serie[-22:-1]) / 21
    return {"data": d_ult, "hoje": serie[-1][1], "indice": ult.get("indice", 0) / 1e9, "acoes": ult["acoes"] / 1e9, "bdr": ult["bdr"] / 1e9, "etf": ult["etf"] / 1e9,
            "fii": ult["fii"] / 1e9, "fracionario": ult["fracionario"] / 1e9, "negocios": int(ult["negocios"]), "papeis": int(ult["papeis"]),
            "med21": med21, "razao": (serie[-1][1] / med21) if med21 else None, "serie": serie, "mm21": mm21, "fatia": fatia,
            "fatia_hoje": fatia[-1][1] if fatia else None, "fatia_data": fatia[-1][0] if fatia else None,
            "adtv_ano": {a: sum(v) / len(v) for a, v in por_ano.items()}}


def slide_volume(M: dict) -> tuple[str, str] | None:
    """Volume: total do Ibovespa contra a média, papéis com volume anormal, concentração."""
    V = analise_volume(M)
    if not V:
        return None
    S1, S2, MUT = "var(--s1)", "var(--s2)", "var(--axis)"
    Mk = V.get("mercado")
    tile_b3 = ((f"Toda a B3 à vista ({Mk['data'][8:]}/{Mk['data'][5:7]})", f"R$ {num(Mk['hoje'], 1)} bi",
                f"{num(Mk['razao'], 2, suf='x')} a média 21 · Ibov = {num(Mk['fatia_hoje'], 0, suf='%')} do total"
                + (f" ({Mk['fatia_data'][8:]}/{Mk['fatia_data'][5:7]})" if Mk.get("fatia_data") and Mk["fatia_data"] != Mk["data"] else "")),) if Mk else ()
    tiles = "".join(f'<div class="tile"><div class="l">{l}</div><div class="v">{v}</div><div class="d">{s}</div></div>' for l, v, s in tile_b3 + (
        (f"Volume hoje ({V['data'][8:]}/{V['data'][5:7]})", f"R$ {num(V['hoje'], 1)} bi", f"papéis do Ibovespa, {len(V['papeis'])} negociados"),
        ("× média 21 pregões", num(V["razao"], 2, suf="x"), f"média R$ {num(V['med21'], 1)} bi · 63 pregões R$ {num(V['med63'], 1)} bi"),
        ("Papéis com volume anormal", str(len(V["anormais"])), "≥ 1,5× a própria média de 21 pregões"),
        ("Concentração", num((V["conc5"] or 0) * 100, 0, suf="%"), "5 papéis mais negociados no volume do dia")))
    g = svg_linhas("volume-ibov", [("Volume diário", MUT, [[d, v] for d, v in V["serie"]]), ("Média 21 pregões", S1, [[d, v] for d, v in V["mm21"]])],
                   1, pref="R$ ", suf=" bi", W=1080, H=165, ini=2, titulo="Volume financeiro diário dos papéis do Ibovespa (R$ bi) e média móvel de 21 pregões")
    def tab(lst, tit):
        tr = "".join(f'<tr><td class="tk">{r["cod"]}<small>{r["setor"][:14]}</small></td><td>{num(r["vol"], 0)}</td><td>{num(r["razao"], 1, suf="x")}</td><td class="{dlt_cls(r["var"])}">{pct(r["var"])}</td></tr>' for r in lst)
        return f'<table class="mini" style="width:100%"><thead><tr><th>{tit}</th><th>R$ mi</th><th>× méd. 21</th><th>Dia</th></tr></thead><tbody>{tr}</tbody></table>'
    g_b3 = ""
    if Mk:
        adtv = " · ".join(f"{a}: R$ {num(v, 1)} bi" for a, v in sorted(Mk["adtv_ano"].items()))
        g2 = svg_linhas("volume-b3", [("Volume diário", MUT, [[d, v] for d, v in Mk["serie"]]), ("Média 21 pregões", S2, [[d, v] for d, v in Mk["mm21"]])],
                        1, pref="R$ ", suf=" bi", W=1080, H=165, ini=2, titulo="Volume financeiro diário de toda a B3 à vista (R$ bi) e média móvel de 21 pregões")
        g3 = svg_linhas("volume-fatia", [("Fatia do Ibovespa", S1, [[d, v] for d, v in Mk["fatia"]])], 0, suf="%", W=1080, H=110, ini=2,
                        titulo="Fatia dos papéis do Ibovespa no volume à vista da B3 (%)")
        g_b3 = (f'<div class="panel" style="padding:10px 14px 4px;margin-top:10px"><div class="legend"><span><i style="background:{MUT}"></i>toda a B3 à vista</span>'
                f'<span><i style="background:{S2}"></i>média 21 pregões</span><span style="margin-left:auto;color:var(--muted)">média diária por ano — {adtv}</span></div>{g2}'
                f'<div class="legend" style="margin-top:6px"><span><i style="background:{S1}"></i>fatia dos papéis do Ibovespa</span>'
                f'<span style="margin-left:auto;color:var(--muted)">hoje: ações R$ {num(Mk["acoes"], 1)} bi · BDR {num(Mk["bdr"], 2)} · ETF {num(Mk["etf"], 2)} · FII {num(Mk["fii"], 2)} · {num(Mk["negocios"] / 1e6, 2)} mi negócios · {Mk["papeis"]} códigos</span></div>{g3}</div>')
    corpo = (f'<div class="tiles strip" style="grid-template-columns:repeat({5 if Mk else 4},1fr);margin-bottom:10px">{tiles}</div>'
             f'<div class="panel" style="padding:10px 14px 4px"><div class="legend"><span><i style="background:{MUT}"></i>volume diário</span><span><i style="background:{S1}"></i>média 21 pregões</span></div>{g}</div>{g_b3}'
             f'<div class="grid3" style="margin-top:10px;align-items:start"><div><h2 style="font-size:13px;margin:0 0 4px">Volume mais forte que o normal</h2>{tab(V["papeis"][:7], "Papel")}</div>'
             f'<div><h2 style="font-size:13px;margin:0 0 4px">Volume mais fraco que o normal</h2>{tab(V["papeis"][-7:][::-1], "Papel")}</div>'
             f'<div><h2 style="font-size:13px;margin:0 0 4px">Mais negociados hoje</h2>{tab(V["top5"] + sorted(V["papeis"], key=lambda r: -r["vol"])[5:7], "Papel")}</div></div>')
    return slide("Macro", "volume", "Volume · quem está sendo negociado", corpo,
                 "O mercado está mais líquido ou mais parado que o normal, e em quais papéis o volume destoa da média própria.",
                 "B3 COTAHIST (volume financeiro do mercado à vista, tipo 010) dos papéis da carteira atual do Ibovespa, desde 2019. A média de 21 pregões exclui o dia. "
                 "Toda a B3 = soma de todos os registros à vista do COTAHIST (lote-padrão + fracionário: ações, units, BDRs, ETFs, FIIs), série diária em data/b3_volume_diario.csv, "
                 "sem o IBOV11: no vencimento de opções de Ibovespa (quarta perto do dia 15) o exercício é registrado como negócio à vista do índice e chega a R$ 35 bi num dia.")


def fluxo_tiles(M: dict) -> tuple[str, str] | None:
    """Tiles do fluxo por tipo de investidor (saldo 1 d, 5 d, 21 d, mês, ano, 12 m), usados no Painel e no slide próprio.
    Devolve (html, data da última referência) ou None se a série do BDI não existe."""
    from fontes import b3_bdi
    if not b3_bdi.ARQ.exists():
        return None
    O = json.loads(b3_bdi.ARQ.read_text(encoding="utf-8"))
    serie = b3_bdi.serie_diaria(O)
    if not serie:
        return None
    S1, S2, S3, S4 = "var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)"
    # as 5 categorias da B3 somam zero (todo negócio tem comprador e vendedor); "outros" = empresas, governo, clubes etc.
    tipos = [("estrangeiro", "Estrangeiro", S1), ("institucional", "Institucional", S2), ("pessoa física", "Pessoa física", S3), ("inst. financeira", "Inst. financeira", S4), ("outros", "Outros", "var(--axis)")]
    ult = serie[-1]["data"]
    acum = O["diario"][ult]
    ano = ult[:4]
    def saldo_mes(t):
        return (acum[t][0] - acum[t][1]) / 1000.0 if t in acum else None
    def soma(t, desde):
        return sum(r.get(t) or 0 for r in serie if r["data"] >= desde)
    def soma_n(t, n):
        return sum(r.get(t) or 0 for r in serie[-n:])
    def sfmt(v, dec=0, suf=" mi"):
        return num(v, dec, "+" if v > 0 else "", suf)
    def it(rot, v):
        return f'<span class="it">{rot} {v}</span>'                   # rótulo + valor nunca se separam na quebra de linha
    # gráfico: saldo acumulado por tipo desde o início da série (R$ mi); modo nominal = a janela mostra o movimento do período
    series = []
    for t, lab, cor in tipos:
        acc, pts = 0.0, []
        for r in serie:
            acc += r.get(t) or 0
            pts.append([r["data"], round(acc, 1)])
        series.append((lab, cor, pts))
    grafico = svg_linhas("painel-fluxo", series, 0, suf=" mi", W=340, H=150, curtas=True, nominal=True, coluna=True,
                         titulo="Fluxo por investidor na janela (R$ mi; parte de zero)")
    tiles = "".join(f'<div class="tile"><div class="l">{lab} · 1 d / 5 d / 21 d</div><div class="v {dlt_cls(soma_n(t, 1))}">{sfmt(soma_n(t, 1))}</div>'
                    f'<div class="d">{it("5 d", sfmt(soma_n(t, 5)))} · {it("21 d", sfmt(soma_n(t, 21)))} · {it("mês", sfmt(saldo_mes(t) or 0))} · '
                    f'{it("ano", sfmt(soma(t, ano + "-01-01") / 1000, 1, " bi"))} · {it("12 m", sfmt(soma(t, serie[0]["data"]) / 1000, 1, " bi"))}</div></div>'
                    for t, lab, _ in tipos)
    return tiles, ult, grafico


def slide_fluxo_investidores(M: dict) -> tuple[str, str] | None:
    """Fluxo por tipo de investidor no mercado de ações (B3/BDI): saldo diário, acumulado no mês e participação no volume."""
    from fontes import b3_bdi
    if not b3_bdi.ARQ.exists():
        return None
    O = json.loads(b3_bdi.ARQ.read_text(encoding="utf-8"))
    serie = b3_bdi.serie_diaria(O)
    if not serie:
        return None
    S1, S2, S3, S4 = "var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)"
    # as 5 categorias da B3 somam zero (todo negócio tem comprador e vendedor); "outros" = empresas, governo, clubes etc.
    tipos = [("estrangeiro", "Estrangeiro", S1), ("institucional", "Institucional", S2), ("pessoa física", "Pessoa física", S3), ("inst. financeira", "Inst. financeira", S4), ("outros", "Outros", "var(--axis)")]
    ult = serie[-1]["data"]
    mes = ult[:7]
    acum = O["diario"][ult]                                   # acumulado do mês na última data de referência
    tot_c = sum(v[0] for v in acum.values()); tot_v = sum(v[1] for v in acum.values())
    def saldo_mes(t):
        return (acum[t][0] - acum[t][1]) / 1000.0 if t in acum else None
    ano = ult[:4]
    def soma(t, desde):
        return sum(r.get(t) or 0 for r in serie if r["data"] >= desde)
    def soma_n(t, n):
        return sum(r.get(t) or 0 for r in serie[-n:])
    tiles, _, _ = fluxo_tiles(M)
    # saldo diário do estrangeiro (colunas, últimos 40 pregões) e acumulado por tipo desde o início da série (linhas)
    dias = serie[-40:]
    g_dia = svg_colunas(f"Estrangeiro · saldo diário no mercado de ações (R$ mi), últimos 40 pregões", [r["data"][8:] + "/" + r["data"][5:7] if i % 4 == 0 else "" for i, r in enumerate(dias)],
                        [r.get("estrangeiro") for r in dias], [S1 if (r.get("estrangeiro") or 0) >= 0 else "var(--dn)" for r in dias], 0, "", W=560, H=175, rotulos=False, passo_rotulo_x=1)
    series = []
    for t, lab, cor in tipos:
        acc, pts = 0.0, []
        for r in serie:
            acc += r.get(t) or 0
            pts.append([r["data"], acc / 1000])
        if pts:
            series.append((lab, cor, pts))
    g_acum = svg_linhas("fluxo-acum", series, 1, suf=" bi", W=520, H=175, titulo=f"Acumulado por tipo desde {serie[0]['data'][8:]}/{serie[0]['data'][5:7]}/{serie[0]['data'][2:4]} (R$ bi)")
    leg = "".join(f'<span><i style="background:{c}"></i>{l}</span>' for _, l, c in tipos)
    tr = "".join(f'<tr><td class="tk">{lab}</td><td>{num(acum[t][0] / 1000, 0)}</td><td>{num(acum[t][1] / 1000, 0)}</td><td class="{dlt_cls(saldo_mes(t))}">{num(saldo_mes(t), 0, "+" if (saldo_mes(t) or 0) > 0 else "")}</td>'
                 f'<td>{num((acum[t][0] + acum[t][1]) / (tot_c + tot_v) * 100, 1, suf="%") if (tot_c + tot_v) else "—"}</td></tr>' for t, lab, _ in tipos if t in acum)
    tab = f'<table class="mini" style="width:100%"><thead><tr><th>Investidor</th><th>Compras R$ mi</th><th>Vendas R$ mi</th><th>Saldo</th><th>% do volume</th></tr></thead><tbody>{tr}</tbody></table>'
    # participação mensal por segmento (último mês fechado)
    men = O.get("mensal") or {}
    tab_m = ""
    if men:
        km = sorted(men)[-1]; m = men[km]
        segs = ["À vista", "A termo", "Opções", "Exercícios de opções", "Blocos", "Total geral"]
        segs = [s for s in segs if any(s in v for v in m.values())]
        trm = "".join(f'<tr><td class="tk">{lab}</td>' + "".join(f'<td>{num(m[t][s][1], 0, suf="%") if s in m.get(t, {}) else "—"}</td>' for s in segs) + "</tr>" for t, lab, _ in tipos if t in m)
        tab_m = (f'<h2 style="font-size:13px;margin:10px 0 4px">Participação no volume por segmento, {km[5:]}/{km[:4]} (compras + vendas, %)</h2>'
                 f'<table class="mini" style="width:100%"><thead><tr><th>Investidor</th>{"".join(f"<th>{s}</th>" for s in segs)}</tr></thead><tbody>{trm}</tbody></table>')
    corpo = (f'<div class="tiles strip" style="grid-template-columns:repeat(5,1fr);margin-bottom:10px">{tiles}</div>'
             f'<div class="grid2" style="grid-template-columns:1.1fr 1fr;align-items:start"><div>{g_dia}</div><div><div class="legend" style="margin-bottom:4px">{leg}</div>{g_acum}</div></div>'
             f'<div class="grid2" style="grid-template-columns:1fr 1.2fr;align-items:start;margin-top:10px"><div><h2 style="font-size:13px;margin:0 0 4px">Acumulado do mês até {ult[8:]}/{ult[5:7]} (R$ mi)</h2>{tab}</div><div>{tab_m}</div></div>')
    return slide("Macro", "fluxo-investidores", "Fluxo por tipo de investidor", corpo,
                 "Quem está comprando e quem está vendendo ações na B3: saldo diário, acumulado do mês e fatia de cada investidor no volume. Só o mercado de ações; futuros de índice não entram.",
                 f"B3, Boletim Diário (tabela 'Participação dos investidores'): compras e vendas por tipo, acumuladas no mês até D-2; o saldo diário é a diferença entre dois acumulados. "
                 f"A B3 só serve os últimos ~20 dias: a série é acumulada aqui desde {sorted(O['diario'])[0][8:]}/{sorted(O['diario'])[0][5:7]}/{sorted(O['diario'])[0][:4]}; antes disso, histórico compilado pelo Dados de Mercado a partir da mesma tabela (bate ao centavo na sobreposição). Mensal por segmento: tabela 'Participação dos investidores mensal'.")


def slide_ibov_dy(M: dict) -> tuple[str, str] | None:
    """Dividend yield 12 m do Ibovespa: exato hoje (B3), histórico aproximado (Yahoo) e comparação com o juro real."""
    D = dy_ibov()
    ex, apx = D.get("exato") or [], D.get("aprox_mensal") or []
    if not ex and not apx:
        return None
    S1, S2, MUT = "var(--s1)", "var(--s2)", "var(--axis)"
    dy = ex[-1][1] if ex else None
    n35 = M.get("ntnb_2035", [])
    ntnb = n35[-1][1] if n35 else None
    apx_v = [v for _, v, *_ in apx]
    med = sum(apx_v) / len(apx_v) if apx_v else None
    tiles = "".join(f'<div class="tile"><div class="l">{l}</div><div class="v">{v}</div><div class="d">{s}</div></div>' for l, v, s in (
        ("DY 12 m hoje (exato)", num(dy, 2, suf="%"), f'B3, data-com até {D.get("data", "—")}'),
        ("Média desde " + (apx[0][0][:4] if apx else "—"), num(med, 2, suf="%"), f'mín {num(min(apx_v), 2, suf="%") if apx_v else "—"} · máx {num(max(apx_v), 2, suf="%") if apx_v else "—"} (aprox.)'),
        ("NTN-B 2035 (real)", num(ntnb, 2, suf="%"), "Tesouro Direto"),
        ("DY − juro real", num(dy - ntnb, 2, "+" if dy and ntnb and dy > ntnb else "", " p.p.") if (dy is not None and ntnb is not None) else "—", "caixa da bolsa acima da NTN-B")))
    series = [("DY 12 m aprox. (Yahoo, carteira atual)", S2, [[d, v] for d, v, *_ in apx])]
    if len(ex) > 1:
        series.append(("DY 12 m exato (B3)", S1, [[d, v] for d, v in ex]))
    if n35:
        d0 = apx[0][0] if apx else ex[0][0]
        series.append(("NTN-B 2035", MUT, [[d, v] for d, v in n35 if d >= d0]))
    g = svg_linhas("ibov-dy", series, 2, suf="%", W=1080, H=190, titulo="Dividend yield 12 m do Ibovespa × juro real")
    leg = f'<div class="legend"><span><i style="background:{S2}"></i>DY aprox. mensal</span><span><i style="background:{S1}"></i>DY exato diário (acumula a partir de {ex[0][0][8:] + "/" + ex[0][0][5:7] + "/" + ex[0][0][:4] if ex else "—"})</span><span><i style="background:{MUT}"></i>NTN-B 2035</span></div>'
    pap = D.get("papeis") or []
    tr = "".join(f'<tr><td class="tk">{c}<small>{s[:14]}</small></td><td>{num(w, 2, suf="%")}</td><td>{num(y, 2, suf="%")}</td><td>{num(x, 2)}</td></tr>' for c, s, w, y, x in pap[:7])
    tab = f'<table class="mini" style="width:100%"><thead><tr><th>Papel</th><th>Peso</th><th>DY 12 m</th><th>p.p. do índice</th></tr></thead><tbody>{tr}</tbody></table>'
    set_: dict[str, float] = {}
    for c, s, w, y, x in pap:
        set_[s] = set_.get(s, 0.0) + (x or 0)
    g_set = svg_hbar(sorted(set_.items(), key=lambda kv: -kv[1]), W=470, RH=12, ML=120, MR=50, dec=2, suf=" p.p.")
    corpo = (f'<div class="tiles strip" style="grid-template-columns:repeat(4,1fr);margin-bottom:10px">{tiles}</div>'
             f'<div class="panel" style="padding:12px 16px 6px">{leg}{g}</div>'
             f'<div class="grid2" style="grid-template-columns:1fr 1.1fr;align-items:start;margin-top:10px">'
             f'<div><h2 style="font-size:13px;margin:0 0 4px">Quem paga o DY, por setor (p.p. do índice)</h2>{g_set}</div><div><h2 style="font-size:13px;margin:0 0 4px">Maiores contribuições ao DY</h2>{tab}</div></div>')
    return slide("Macro", "ibov-dy", "Ibovespa · dividend yield", corpo,
                 "Quanto o índice paga em caixa em 12 meses, quem paga, e como se compara com o juro real.",
                 "Exato: B3, carteira teórica (quantidade × proventos com data-com em 12 meses ÷ quantidade × preço), canal de listadas, dividendos e JCP brutos. "
                 "Aproximado: Yahoo (dividendos e fechamentos de cada papel), carteira e quantidades de hoje aplicadas ao passado; JCP e dividendos misturados; papéis sem 12 meses de história ficam de fora do mês. Sem recompras.")


def _tri_data(t: str) -> str:
    """'4T26' -> '2026-12-31' (fim do trimestre)."""
    q, yy = int(t[0]), int(t[2:])
    m = q * 3
    return f"{2000 + yy}-{m:02d}-{31 if m in (3, 12) else 30}"


def bloco_rpm_painel() -> str:
    """Bloco do Painel: cenário de referência do Copom, RPM a RPM (macro_bcb/rpm_hist.json) — trajetória do IPCA projetada
    em cada relatório e a tabela de como os condicionantes e os horizontes mudaram de um RPM para o outro."""
    p = config.RAIZ / "macro_bcb" / "rpm_hist.json"
    if not p.exists():
        return ""
    todos = json.loads(p.read_text(encoding="utf-8")).get("rpms", [])
    rpms = todos[-4:]                                    # o Painel mostra os 4 últimos; o histórico completo fica no slide rpm-historico
    if not rpms:
        return ""
    cores = ["var(--axis)", "var(--s3)", "var(--s2)", "var(--s1)"][-len(rpms):]
    series = [(r["data"], c, [[_tri_data(t), v] for t, v in r["ipca"] if v is not None]) for r, c in zip(rpms, cores)]
    g = svg_linhas("painel-rpm", series, 1, suf="%", W=440, H=190, refs=[("meta 3%", 3.0), ("teto 4,5%", 4.5)], gap=120, livre=True,
                   titulo="IPCA acumulado em 4 trimestres projetado em cada RPM (%)")
    g = g.replace('<div class="janela" data-for="painel-rpm">', '<div class="janela" data-for="painel-rpm" style="display:none">').replace('id="painel-rpm"', 'id="painel-rpm" data-nosel="1"')
    leg = "".join(f'<span><i style="background:{c}"></i>{r["data"]}</span>' for r, c in zip(rpms, cores))
    ult, ant = rpms[-1], rpms[-2] if len(rpms) > 1 else None
    def v_ipca(r, t):
        return next((v for k, v in r["ipca"] if k == t), None)
    linhas = []
    def linha(rot, vals, dec=1, suf="%", pp=True):
        cels = "".join(f"<td>{num(v, dec, suf=suf) if v is not None else '—'}</td>" for v in vals)
        d = (vals[-1] - vals[-2]) if len(vals) > 1 and vals[-1] is not None and vals[-2] is not None else None
        dtxt = num(d, dec, "+" if d and d > 0 else "", " p.p." if pp else "") if d is not None else "—"
        linhas.append(f'<tr><td class="tk">{rot}</td>{cels}<td class="{dlt_cls(d)}">{dtxt}</td></tr>')
    horiz = [t for t in ("4T26", "4T27", "1T28", "4T28") if v_ipca(ult, t) is not None]
    for t in horiz:
        linha(f"IPCA {t}" + (' <small style="font-size:10.5px">(horizonte relevante)</small>' if t == "1T28" else ""), [v_ipca(r, t) for r in rpms])
    linha("Prob. IPCA acima do teto em 4T26", [(r.get("prob_teto") or {}).get("2026", r.get("prob_teto_4T26")) for r in rpms], 0, "%", pp=True)
    for ano in ("2026", "2027"):
        linha(f"Selic fim-{ano[2:]} usada (Focus)", [(r.get("selic_fim") or {}).get(ano) for r in rpms], 2, "%")
    linha("Câmbio de partida (R$/US$)", [r.get("cambio_partida") for r in rpms], 2, "", pp=False)
    linha("PIB 2026", [(r.get("pib") or {}).get("2026") for r in rpms], 1, "%")
    cab = "".join(f"<th>{r['data']}</th>" for r in rpms)
    tab = f'<table class="mini" style="width:100%"><thead><tr><th>Cenário de referência</th>{cab}<th>Δ último</th></tr></thead><tbody>{"".join(linhas)}</tbody></table>'
    nota = f'<div class="mut" style="font-size:10.5px;margin-top:4px">{ult.get("nota", "")} Histórico desde {todos[0]["data"]} em <a href="#rpm-historico">BCB · cenário RPM a RPM</a>.</div>'
    return (f'<div class="pbox"><h2>BCB · cenário de referência, RPM a RPM (até {ult["data"]})</h2>'
            f'<div class="legend" style="margin-bottom:2px">{leg}</div>{g}{tab}{nota}</div>')


def slide_rpm_historico(M: dict, sgs: dict) -> tuple[str, str] | None:
    """Cenário de referência do Copom desde jun/22: como a projeção para o 4T de cada ano andou a cada RPM, contra o realizado;
    probabilidade de estourar o teto por ano; e o erro por antecedência (o que se aprende sobre o viés do BCB)."""
    p = config.RAIZ / "macro_bcb" / "rpm_hist.json"
    if not p.exists():
        return None
    rpms = json.loads(p.read_text(encoding="utf-8")).get("rpms", [])
    if len(rpms) < 4:
        return None
    S1, S2, S3, S4, MUT = "var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)", "var(--axis)"
    def v(r, t):
        return next((x for k, x in r["ipca"] if k == t), None)
    # realizado: IPCA dez/dez por ano (SGS 433 mensal)
    ipca_m = (sgs.get("433") or {}).get("serie") or []
    real = {}
    for ano in range(2022, date.today().year + 1):
        ms = [x for d, x in ipca_m if d.startswith(str(ano))]
        if len(ms) == 12:
            acc = 1.0
            for x in ms:
                acc *= 1 + x / 100
            real[str(ano)] = (acc - 1) * 100
    # gráfico A: projeção para o 4T de cada ano, RPM a RPM
    anos = [a for a in range(2022, 2030) if sum(1 for r in rpms if v(r, f"4T{str(a)[2:]}") is not None) >= 3]
    pal = [S1, S2, S3, S4, MUT, "var(--mut)", "var(--ink)"]
    def serie_ano(a, cor):
        return (f"4T{str(a)[2:]}" + (f" (real. {num(real[str(a)], 1)}%)" if str(a) in real else ""), cor, [[r["corte"], v(r, f"4T{str(a)[2:]}")] for r in rpms if v(r, f"4T{str(a)[2:]}") is not None])
    fechados = [a for a in anos if str(a) in real]; abertos = [a for a in anos if str(a) not in real]
    def legenda(series):
        return ('<div class="legend" style="margin:0 0 2px;flex-wrap:wrap;gap:2px 14px">'   # quebra entre itens, nunca dentro do item
                + "".join(f'<span style="white-space:nowrap"><i style="background:{c}"></i>{n}</span>' for n, c, _ in series) + "</div>")
    sA = [serie_ano(a, pal[i % len(pal)]) for i, a in enumerate(fechados)]
    sB = [serie_ano(a, pal[i % len(pal)]) for i, a in enumerate(abertos)]
    gA = (legenda(sA) + svg_linhas("rpm-hist-fechados", sA, 1, suf="%", W=400, H=205, gap=130, livre=True, refs=[("teto 4,5%", 4.5), ("meta 3%", 3.0)],   # W ≈ largura da coluna: fontes reais ≥ 10,5 px
                                   titulo="Anos fechados: projeção do BCB para o 4T a cada relatório (%)")) if sA else ""
    gB = (legenda(sB) + svg_linhas("rpm-hist-abertos", sB, 1, suf="%", W=400, H=205, gap=130, livre=True, refs=[("teto 4,5%", 4.5), ("meta 3%", 3.0)],
                                   titulo="Anos em aberto: projeção para o 4T a cada relatório (%)")) if sB else ""
    # gráfico C: probabilidade de o IPCA do ano superar o teto, por ano, RPM a RPM
    anos_p = sorted({a for r in rpms for a in (r.get("prob_teto") or {})})
    sp = [(f"IPCA {a}", pal[i % len(pal)], [[r["corte"], r["prob_teto"][a]] for r in rpms if (r.get("prob_teto") or {}).get(a) is not None]) for i, a in enumerate(anos_p)]
    sp = [s for s in sp if len(s[2]) >= 2]
    gC = (legenda(sp) + svg_linhas("rpm-hist-prob", sp, 0, suf="%", W=380, H=185, gap=130, livre=True, titulo="Probabilidade (BCB) de o IPCA do ano superar o teto (%)")) if sp else ""
    # tabela: erro por antecedência (projeção feita N trimestres antes do fim do ano vs realizado)
    idx = {r["data"]: r for r in rpms}
    def proj(rot, a):
        r = idx.get(rot)
        return v(r, f"4T{str(a)[2:]}") if r else None
    tr, E = [], []
    for a in [a for a in anos if str(a) in real] + abertos:
        s = str(a)[2:]
        cols = [proj(f"dez/{int(s) - 2:02d}", a), proj(f"dez/{int(s) - 1:02d}", a), proj(f"jun/{s}", a), proj(f"set/{s}", a), proj(f"dez/{s}", a)]
        rv = real.get(str(a))
        err = (cols[1] - rv) if (cols[1] is not None and rv is not None) else None
        if err is not None:
            E.append(err)
        tr.append(f'<tr><td class="tk">{a}</td>' + "".join(f"<td>{num(c, 1, suf='%') if c is not None else '—'}</td>" for c in cols)
                  + f'<td style="font-weight:600">{num(rv, 1, suf="%") if rv is not None else "—"}</td><td class="{dlt_cls(err)}">{num(err, 1, "+" if err and err > 0 else "", " p.p.") if err is not None else "—"}</td></tr>')
    tab = ('<table class="mini"><thead><tr><th>Ano</th><th>8 tri antes</th><th>4 tri antes</th><th>2 tri</th><th>1 tri</th><th>no fim</th><th>Realizado</th><th>Erro a 4 tri</th></tr></thead>'
           f'<tbody>{"".join(tr)}</tbody></table>')
    resumo = ""
    if E:
        vies = sum(E) / len(E); mae = sum(abs(e) for e in E) / len(E)
        resumo = f'<p class="note" style="margin:6px 0 0">Com 4 trimestres de antecedência, o cenário de referência errou em média {num(mae, 1)} p.p. (viés {num(vies, 1, "+" if vies > 0 else "")} p.p.: {"subestimou" if vies < 0 else "superestimou"} a inflação) nos anos fechados. Compare com o Focus a 12 meses no slide de assertividade.</p>'
    corpo = (f'<div class="grid2">{"<div>" + gA + "</div>" if gA else ""}{"<div>" + gB + "</div>" if gB else ""}</div>'
             f'<div class="grid2" style="margin-top:10px;align-items:start"><div>{gC}</div><div><h2 style="font-size:13px;margin:0 0 4px">Projeção para o 4T de cada ano por antecedência (RPM de dezembro, junho e setembro)</h2>{tab}{resumo}</div></div>')
    return slide("Macro", "rpm-historico", "BCB · cenário RPM a RPM",
                 corpo, f"Desde {rpms[0]['data']}: como a projeção do Copom para o fim de cada ano foi mudando de relatório em relatório, e quanto errou. Referência para ler o relatório novo.",
                 f"BCB, Relatórios de Inflação/Política Monetária ({rpms[0]['data']} a {rpms[-1]['data']}), Tabela 2.2.1 (cenário com Selic do Focus e câmbio PPC, IPCA acumulado em 4 trimestres) e probabilidades do capítulo 2. Realizado: IPCA dez/dez (SGS 433). Arquivo manual macro_bcb/rpm_hist.json.")


def slide_painel(M: dict, sgs: dict, mercado_micro: dict, minhas: list[dict], cons: list[dict], est: dict) -> tuple[str, str]:
    """Painel de uma tela: mercado, macro (realizado × Focus × BCB), sinais, opinião, cobertura, movimentos, sparklines."""
    from fontes import b3 as _b3
    S1, S2 = "var(--s1)", "var(--s2)"
    a0, a1 = M.get("anos", [date.today().year, date.today().year + 1])
    focus, mk = M.get("focus", {}), M.get("mercado", {})
    hoje = date.today().isoformat()
    def foc(ind, ano):
        return focus.get(ind, {}).get(str(ano)) or []
    def delta(s, dias):
        if not s:
            return None
        alvo = date.fromisoformat(s[-1][0]).toordinal() - dias
        base = next((r[1] for r in reversed(s) if date.fromisoformat(r[0]).toordinal() <= alvo), None)
        return s[-1][1] - base if base is not None else None
    def ult(cod):
        s = sgs.get(str(cod), {}).get("serie") or []
        return s[-1] if s else None
    ipca_m = sgs.get("433", {}).get("serie") or []
    ipca12 = None
    if len(ipca_m) >= 12:
        acc = 1.0
        for _, v in ipca_m[-12:]:
            acc *= 1 + v / 100
        ipca12 = (acc - 1) * 100
    selic, cambio, pib = ult(432), ult(1), ult(7326)
    n35 = M.get("ntnb_2035", []); ntnb35 = n35[-1][1] if n35 else None
    prpm = config.RAIZ / "macro_bcb" / "rpm.json"
    R = json.loads(prpm.read_text(encoding="utf-8")) if prpm.exists() else {}
    bcb = {(c["indicador"], c["horizonte"][:4]): c for c in R.get("comparaveis", [])}
    def bcb_v(ind, ano):
        for (i, h), c in bcb.items():
            if i.startswith(ind) and h.startswith(str(ano)):
                return c["bcb"]
        return None

    # --- tabela de mercado: último valor e variações 1 d / 5 d / MTD / YTD / 12 m (preços em %, juros em p.p.)
    dyx = (dy_ibov().get("exato") or [])
    hist = M.get("hist", {})
    pc = config.DATA / "curva_tesouro.json"
    CT = json.loads(pc.read_text(encoding="utf-8")) if pc.exists() else {}
    pre10 = [[r[0], r[CT["prazos_pre"].index(10) + 1]] for r in CT.get("pre", []) if 10 in CT.get("prazos_pre", []) and r[CT["prazos_pre"].index(10) + 1] is not None]
    def variacoes(serie, ultimo=None, taxa=False):
        """[1 d, 5 d, MTD, YTD, 12 m] contra fechamentos anteriores: % (preço) ou p.p. (taxa)."""
        s = [[d, v] for d, v in serie if v is not None]
        if not s:
            return [None] * 5, None
        if ultimo and ultimo[0] > s[-1][0]:
            s = s + [list(ultimo)]
        d, v = s[-1]
        def em(pred):
            return next((x[1] for x in reversed(s[:-1]) if pred(x[0])), None)
        ano, mes = d[:4], d[:7]
        bases = [s[-2][1] if len(s) > 1 else None, s[-6][1] if len(s) > 5 else None, em(lambda x: x[:7] < mes), em(lambda x: x[:4] < ano),
                 em(lambda x: x <= (date.fromisoformat(d) - timedelta(days=365)).isoformat())]
        out = []
        for b in bases:
            if b is None:
                out.append(None)
            else:
                out.append((v - b) if taxa else (v / b - 1) * 100)
        return out, v
    linhas_m = []
    def linha(nome, serie, ultimo=None, taxa=False, dec=2, suf="", obs="", var1d=None, svg=""):
        """Uma linha da tabela de variáveis. `svg` = id do gráfico de linha (no detalhe) que já embute a série completa:
        a coluna "Janela" é calculada no navegador a partir dele, com a janela escolhida no gráfico do Ibovespa do Painel."""
        var, v = variacoes(serie, ultimo, taxa)
        if var1d is not None:
            var[0] = var1d                                    # 1 d pela cotação intraday (fechamento anterior do mesmo contrato/instrumento)
        cels = "".join(f'<td class="{dlt_cls(x)}">{num(x, 2, "+" if x and x > 0 else "", " p.p." if taxa else "%") if x is not None else "—"}</td>' for x in var)
        jan = f'<td class="varjan" data-svg="{svg}" data-v="{v if v is not None else ""}" data-taxa="{1 if taxa else 0}">—</td>'
        # mínimo e máximo dos últimos 12 meses (níveis), incluindo o último ponto intraday
        s12 = [[d, x] for d, x in serie if x is not None]
        if ultimo and s12 and ultimo[0] > s12[-1][0]:
            s12 = s12 + [list(ultimo)]
        if s12:
            corte = (date.fromisoformat(s12[-1][0]) - timedelta(days=365)).isoformat()
            vals = [x for d, x in s12 if d >= corte]
            mn, mx = (min(vals), max(vals)) if vals else (None, None)
        else:
            mn = mx = None
        mm = f'<td class="mut">{num(mn, dec, suf=suf) if mn is not None else "—"}</td><td class="mut">{num(mx, dec, suf=suf) if mx is not None else "—"}</td>'
        linhas_m.append(f'<tr><td class="tk">{nome}</td><td style="font-weight:600">{num(v, dec, suf=suf)}</td>{mm}{cels}{jan}</tr>')
    for nome, rot, dec in (("Ibovespa", "Ibovespa", 0), ("S&P 500", "S&P 500", 0), ("USD/BRL", "USD/BRL", 2), ("Brent (US$)", "Brent (US$/bbl)", 2),
                           ("VIX", "VIX (CBOE, S&P 500 30 d)", 2)):
        q = mk.get(nome) or {}
        ult = [q["hora"][:10], q["preco"]] if q.get("preco") and q.get("hora") else None
        linha(rot, hist.get(nome, []), ult, dec=dec, obs=(f'DY 12 m {num(dyx[-1][1], 1, suf="%")}' if nome == "Ibovespa" and dyx else ""),
              var1d=(q["var_dia"] * 100) if q.get("var_dia") is not None else None, svg="h-" + nome.replace(" ", "").replace("/", ""))
    qt = mk.get("Treasury 10a (%)") or {}
    linha("Treasury 10 anos", hist.get("Treasury 10a (%)", []), [qt["hora"][:10], qt["preco"]] if qt.get("preco") and qt.get("hora") else None, taxa=True, suf="%", svg="painel-tnx")
    linha("Pré 10 anos (Tesouro)", pre10, taxa=True, suf="%", svg="painel-pre10")
    try:                                                     # DI (MT5): vértices interpolados; "Último" = fotografia do vigia
        DI = _di_dados()
        for rot, k, s in (("DI 10 anos (MT5)", "10a", DI["s10"]), ("DI 1 ano (MT5)", "1a", DI["s1"])):
            if s:
                hoje = (DI["snap"].get("hora") or "")[:10]
                ult = [hoje, DI["v"][k]["taxa"]] if DI["v"].get(k) and hoje else None
                base = [p for p in s if p[0] != hoje] if ult else s
                linha(rot, base, ult, taxa=True, suf="%", svg="painel-di10")
    except Exception as e:
        print(f"  DI na tabela: {e}", file=sys.stderr)
    try:                                                     # juro real (DAP, MT5): mesma lógica do DI
        DP = _dap_dados()
        for rot, k, s in (("Juro real 10 anos (DAP)", "10a", DP["s10"]), ("Juro real 5 anos (DAP)", "5a", DP["s5"])):
            if s:
                hoje = (DP["snap"].get("hora") or "")[:10]
                ult = [hoje, DP["v"][k]["taxa"]] if DP["v"].get(k) and hoje else None
                base = [p for p in s if p[0] != hoje] if ult else s
                linha(rot, base, ult, taxa=True, suf="%", svg="painel-dap10")
    except Exception as e:
        print(f"  DAP na tabela: {e}", file=sys.stderr)
    med35 = (sum(v for _, v in n35) / len(n35)) if n35 else None
    linha("NTN-B 2035 (real)", n35, taxa=True, suf="%", obs=f"média hist. {num(med35, 2, suf='%')}", svg="ntnb35")
    cab_m = ('<thead><tr><th>Variável</th><th>Último</th><th>Mín 12 m</th><th>Máx 12 m</th><th>1 d</th><th>5 d</th><th>MTD</th><th>YTD</th><th>12 m</th>'
             '<th class="varjan-h" title="Variação na janela escolhida nos chips do gráfico do Ibovespa (abaixo)">Janela</th></tr></thead>')
    tab_var = f'<div class="pbox tabvar" style="padding:6px 10px"><table class="mini" style="width:100%">{cab_m}<tbody>{"".join(linhas_m)}</tbody></table></div>'
    # à direita: variação dos setores do Ibovespa nas mesmas janelas (calculada no navegador com #ibov-dados; clique = papéis do setor)
    box_set = ('<div class="pbox tabvar" id="setores-perf" style="padding:6px 10px"><div style="display:flex;justify-content:space-between;align-items:baseline"><h2 style="margin:0 0 4px">Setores do Ibovespa · variação (peso atual)</h2>'
               '<span class="mut" style="font-size:10.5px">clique no setor para ver os papéis</span></div><div class="cont"><div class="empty small">calculando…</div></div></div>')
    fl = fluxo_tiles(M)
    if fl:
        tiles_fl, ult_fl, graf_fl = fl
        leg_fl = '<div class="legend" style="margin:6px 0 0"><span><i style="background:var(--s1)"></i>Estrangeiro</span><span><i style="background:var(--s2)"></i>Institucional</span><span><i style="background:var(--s3)"></i>Pessoa física</span><span><i style="background:var(--s4)"></i>Inst. financeira</span><span><i style="background:var(--axis)"></i>Outros</span></div>'
        box_fl = (f'<div class="pbox" style="padding:6px 10px"><h2 style="margin:0 0 4px">Fluxo por tipo de investidor · ações B3, saldo até {ult_fl[8:]}/{ult_fl[5:7]} (R$ mi)</h2>'
                  f'<div class="tiles fltiles">{tiles_fl}</div></div>')
        strip = f'<div class="grid2" style="grid-template-columns:1fr 1fr;gap:10px;align-items:start">{tab_var}{box_set}</div>'   # tiles do fluxo saíram (pedido 26/09): só o gráfico da grade
    else:
        strip = f'<div class="grid2" style="grid-template-columns:1fr 1fr;gap:10px;align-items:start">{tab_var}{box_set}</div>'

    # --- macro: realizado × Focus × BCB
    linhas = []
    for ind, real, dec, suf, chave in (("IPCA", ipca12, 2, "%", "IPCA"), ("Selic", selic and selic[1], 2, "%", "Selic"),
                                        ("PIB", pib and pib[1], 1, "%", "PIB Total"), ("Câmbio", cambio and cambio[1], 2, "", "Câmbio")):
        for ano in (a0, a1):
            s = foc(chave, ano)
            d4 = delta(s, 28)
            b = bcb_v(ind, ano)
            linhas.append(f'<tr><td class="tk">{ind} <small>{ano}</small></td><td class="mut">{num(real, dec, suf=suf) if ano == a0 else ""}</td>'
                          f'<td style="font-weight:600">{num(s[-1][1], dec, suf=suf) if s else "—"}</td><td class="{dlt_cls(d4)}">{num(d4, 2, "+" if d4 and d4 > 0 else "") if d4 is not None else "—"}</td>'
                          f'<td>{num(b, dec, suf=suf) if b is not None else "—"}</td></tr>')
    tab_macro = f'<table class="mini"><thead><tr><th>Indicador</th><th>Realizado</th><th>Focus</th><th>Δ 4 sem</th><th>BCB</th></tr></thead><tbody>{"".join(linhas)}</tbody></table>'
    fs = M.get("focus_selic", [])
    selic_path = " · ".join(f'{r["reuniao"].split("/")[0]}/{r["reuniao"][-2:]} {num(r["mediana"], 2)}' for r in fs[:6])

    # --- assertividade em uma linha (recalcula só EAM 12 m e viés a partir do cache)
    assert_txt = ""
    preal = config.DATA / "realizado.json"; dirp = config.DATA / "focus_longo"
    if preal.exists() and dirp.exists():
        real = json.loads(preal.read_text(encoding="utf-8")); partes = []
        for ind, (cod, chave) in config.FOCUS_ASSERT_INDICADORES.items():
            E = []
            for ano in range(config.FOCUS_ASSERT_ANO_INI, date.today().year):
                r = real.get(chave, {}).get(str(ano)); f = dirp / f"{ind.replace(' ', '_')}_{ano}.json"
                if r is None or not f.exists():
                    continue
                srs = json.loads(f.read_text(encoding="utf-8")); alvo = date(ano, 12, 31).toordinal() - 365
                obs = None
                for row in srs:
                    if date.fromisoformat(row[0]).toordinal() <= alvo:
                        obs = row
                    else:
                        break
                if obs and date.fromisoformat(obs[0]).toordinal() >= alvo - 45:
                    E.append(obs[1] - r)
            if E:
                mae = sum(abs(e) for e in E) / len(E); vies = sum(E) / len(E)
                partes.append(f"{ind.replace(' Total', '')} {num(mae, 1)}{'' if ind == 'Câmbio' else ' p.p.'} ({'viés ' + num(vies, 1, '+' if vies > 0 else '')})")
        assert_txt = "Erro médio do Focus a 12 meses, 2002–2025: " + "; ".join(partes) + "."

    # --- cobertura + movimentos
    linhas_cob, sinais_cob = [], []
    for tk, v in config.UNIVERSO.items():
        m = mercado_micro.get(tk, {}); intr = m.get("intraday") or {}; acoes = m.get("acoes")
        serie = _b3.serie(tk); preco = intr.get("preco") or (serie[-1][1] if serie else None)
        fa = intr.get("fech_anterior"); var_dia = (preco / fa - 1) if (preco and fa) else None
        c = ultima(cons, tk, a0, prefer=("bloomberg", "yahoo")); mm = ultima(minhas, tk, a0)
        def pl(r):
            if not r or not preco or not acoes:
                return None
            eps = r["eps"] or (r["lucro"] * 1e6 / acoes if r["lucro"] else None)
            return preco / eps if eps and eps > 0 else None
        tgt_c = c["target"] if c else None; up_c = (tgt_c / preco - 1) if (tgt_c and preco) else None
        tgt_m = mm["target"] if mm else None; up_m = (tgt_m / preco - 1) if (tgt_m and preco) else None
        # revisão do consenso: 1ª vs última coleta do lucro do ano corrente
        hist_c = sorted([r for r in cons if r["ticker"] == tk and r["ano"] == a0 and r["lucro"]], key=lambda r: r["data"])
        rev = (hist_c[-1]["lucro"] / hist_c[0]["lucro"] - 1) if len(hist_c) >= 2 and hist_c[0]["lucro"] else None
        h = [[d, p] for d, p in serie]
        r20 = _ret(h, preco, 20)
        sv = _b3.serie(tk, ("fechamento", "quantidade", "volume"))          # volume financeiro do dia vs média de 20 pregões
        vol_rel = (sv[-1][3] / (sum(x[3] for x in sv[-21:-1]) / 20)) if len(sv) > 21 and sum(x[3] for x in sv[-21:-1]) > 0 else None
        vol_txt = f'{num(sv[-1][3] / 1e6, 0)} mi <span class="mut">({num(vol_rel, 1, suf="x")})</span>' if sv and vol_rel else "—"
        linhas_cob.append(f'<tr><td class="tk">{tk}</td><td>{num(preco, 2)}</td><td class="{dlt_cls(var_dia)}">{pct(var_dia)}</td><td class="{dlt_cls(r20)}">{pct(r20)}</td><td>{vol_txt}</td>'
                          f'<td>{num(pl(mm), 1, suf="x")}<span class="mut"> / </span>{num(pl(c), 1, suf="x")}</td><td class="{dlt_cls(up_c)}">{pct(up_m)}<span class="mut"> / </span>{pct(up_c)}</td></tr>')
        if c:
            sinais_cob.append(f"<b>{tk}</b> a {num(pl(c), 1, suf='x')} P/L {a0} do consenso ({c.get('n_analistas') or '—'} analistas), upside {pct(up_c)} para R$ {num(tgt_c, 2)}"
                              + (f"; consenso de lucro {pct(rev)} desde {hist_c[0]['data'][5:].replace('-', '/')}" if rev is not None and abs(rev) > 0.002 else "") + ".")
    tab_cob = f'<table class="mini"><thead><tr><th>Papel</th><th>Preço</th><th>Dia</th><th>20 d</th><th>Vol. R$ (× méd. 20 d)</th><th>P/L {a0} meu / cons.</th><th>Upside meu / cons.</th></tr></thead><tbody>{"".join(linhas_cob)}</tbody></table>'
    mov = []
    for tk, q in M.get("movimentos", {}).items():
        h = M.get("mov_hist", {}).get(tk, [])
        mov.append((tk, q["preco"], q["var_dia"], _ret(h, q["preco"], 5), _ret(h, q["preco"], 20)))
    tab_mov = f'<table class="mini"><thead><tr><th>Papel</th><th>Preço</th><th>Dia</th><th>5 d</th><th>20 d</th></tr></thead><tbody>' + "".join(
        f'<tr><td class="tk">{t}</td><td>{num(p, 2)}</td><td class="{dlt_cls(d1)}">{pct(d1)}</td><td class="{dlt_cls(d5)}">{pct(d5)}</td><td class="{dlt_cls(d20)}">{pct(d20)}</td></tr>' for t, p, d1, d5, d20 in mov) + "</tbody></table>"

    # --- sinais automáticos (regras simples sobre os dados)
    sinais = []
    s26, s27 = foc("IPCA", a0), foc("IPCA", a1)
    d4 = delta(s26, 28)
    if s26 and d4 is not None:
        sinais.append(f"<b>Inflação:</b> Focus {a0} em {num(s26[-1][1], 2, suf='%')} ({num(d4, 2, '+' if d4 > 0 else '')} em 4 sem); {a1} em {num(s27[-1][1], 2, suf='%') if s27 else '—'}, acima da meta de 3%.")
    b27, f27 = bcb_v("IPCA", a1), (s27[-1][1] if s27 else None)
    if b27 is not None and f27 is not None:
        sinais.append(f"<b>BCB vs mercado:</b> Copom projeta IPCA {a1} em {num(b27, 1, suf='%')} contra {num(f27, 2, suf='%')} do Focus: {'aposta em devolução dos choques que o mercado não compra' if b27 < f27 else 'BCB mais pessimista que o mercado'}.")
    sl0 = foc("Selic", a0); sl1 = foc("Selic", a1)
    if selic and sl0 and sl1:
        sinais.append(f"<b>Juros:</b> Selic {num(selic[1], 2, suf='%')}; Focus vê {num(sl0[-1][1], 2, suf='%')} no fim de {a0} e {num(sl1[-1][1], 2, suf='%')} em {a1}. Trajetória: {selic_path}.")
    if ntnb35 and med35:
        prem_s, prem_m = premio_real(M)
        sinais.append(f"<b>Juro real:</b> NTN-B 2035 a {num(ntnb35, 2, suf='%')}, {num(ntnb35 - med35, 2, '+' if ntnb35 > med35 else '')} p.p. contra a média desde {n35[0][0][:4]}."
                      + (f" Prêmio sobre o TIPS de 10 anos: {num(prem_s[-1][1], 1)} p.p. ({num(prem_s[-1][1] - prem_m, 1, '+' if prem_s[-1][1] > prem_m else '')} vs média de {num(prem_m, 1)})." if prem_s else ""))
    ib = M.get("hist", {}).get("Ibovespa", [])
    if ib and mk.get("Ibovespa"):
        px = mk["Ibovespa"]["preco"]; mx = max(v for _, v in ib); r12 = _ret(ib, px, 252); r1 = _ret(ib, px, 21)
        sinais.append(f"<b>Bolsa:</b> Ibovespa {pct(r1)} em 1 mês e {pct(r12)} em 12 meses, {pct(px / mx - 1)} do máximo histórico.")
    cf = foc("Câmbio", a0)
    if cambio and cf:
        sinais.append(f"<b>Câmbio:</b> PTAX {num(cambio[1], 2)} contra {num(cf[-1][1], 2)} esperado para o fim de {a0} pelo Focus.")
    V = analise_volume(M)
    if V and V.get("razao"):
        an = ", ".join(f'{r["cod"]} ({num(r["razao"], 1)}x)' for r in V["anormais"][:5])
        sinais.append(f"<b>Volume:</b> R$ {num(V['hoje'], 1)} bi nos papéis do Ibovespa, {num(V['razao'], 2)}x a média de 21 pregões"
                      + (f"; anormal em {an}" if an else "; nenhum papel acima de 1,5x a própria média") + ".")
    PP = analise_papeis(M)
    if PP and PP.get("alertas"):
        top = PP["alertas"][:6]
        sinais.append(f"<b>Fora do padrão{' (' + PP['tempo_real'][11:] + ')' if PP.get('tempo_real') else ''}:</b> " + "; ".join(f'<b>{a["cod"]}</b> {a["txt"]}' for a in top) + f'. <a href="#papeis-ibov">ver todos</a>')
    VV = valuation_memo(M)
    if VV and VV.get("ibov_hoje"):
        ib0 = VV["ibov"][0] if VV.get("ibov") else None
        RV = VV.get("revisoes") or {}
        jan = "1 mês" if any(m["cel"].get("1 mês") for m in RV.get("mapa", [])) else "1 sem"
        destaques = sorted([(m["setor"], m["cel"][jan]) for m in RV.get("mapa", []) if m["cel"].get(jan) and m["cel"][jan]["rot"] != "estável"],
                           key=lambda x: -abs(x[1]["inten"]))[:3]
        txt_rev = "; ".join(f'{st} {c["rot"]} ({pct(c["inten"])}, ↓{len(c["dn"])} ↑{len(c["up"])} de {c["n"]})' for st, c in destaques)
        sinais.append(f'<b>Valuation:</b> Ibovespa a {num(VV["ibov_hoje"], 1, suf="x")} P/L 12m à frente (ex-Petro e Vale {num(VV["ibov_ex_hoje"], 1, suf="x")})'
                      + (f', {num(VV["ibov_hoje"] - ib0[1], 1, "+" if VV["ibov_hoje"] > ib0[1] else "", "x")} desde {ib0[0][8:]}/{ib0[0][5:7]}' if ib0 else "")
                      + (f"; revisões de lucro ({jan}): {txt_rev}" if txt_rev else f"; revisões de lucro ({jan}): nenhum setor com revisão relevante")
                      + '. <a href="#valuation">ver valuation</a>')
    sinais += sinais_cob                                     # assertividade do Focus fica no slide próprio (Painel precisa caber numa tela)
    CB = carteira_btg()                                       # carteira recomendada do BTG: só o que toca a cobertura (entrada, saída, peso)
    if CB:
        at, ant = CB["atual"], CB["anterior"]
        pa = {_tk_atual(r["ticker"]): r["peso"] for r in (ant or {}).get("carteira", [])}
        for r in at["carteira"]:
            if r["ticker"] in config.UNIVERSO:
                novo = _tk_atual(r["ticker"]) not in pa
                sinais.append(f'<b>{r["ticker"]}:</b> {"entrou no" if novo else "segue no"} {CB["produto"]} do {CB["casa"]} ({at["mes"][5:]}/{at["mes"][2:4]}) com {num(r["peso"], 0, suf="%")}'
                              + (f', upside {num(r["upside"], 0, suf="%")} e P/L {num(r["pl26"], 1, suf="x")} {a0}E' if r.get("upside") is not None and r.get("pl26") else "") + '. <a href="#carteira-btg-10sim">ver carteira</a>')
        for t in pa:
            if t in config.UNIVERSO and t not in {_tk_atual(r["ticker"]) for r in at["carteira"]}:
                sinais.append(f'<b>{t}:</b> saiu do {CB["produto"]} do {CB["casa"]} em {at["mes"][5:]}/{at["mes"][2:4]}.')

    # --- opinião do usuário
    pop = config.RAIZ / "opiniao.json"
    O = json.loads(pop.read_text(encoding="utf-8")) if pop.exists() else {}
    campos = [("macro", "Macro"), ("juros", "Juros"), ("cambio", "Câmbio"), ("bolsa", "Bolsa")] + [(tk, tk) for tk in config.UNIVERSO]
    op = "".join(f'<p><b>{lab}:</b> {O[k]}</p>' for k, lab in campos if O.get(k))
    if not op:
        op = '<p class="vazio">Escreva em <code>opiniao.json</code> (macro, juros, câmbio, bolsa e um campo por papel). Aparece aqui, datado.</p>'

    # --- sparklines de 1 ano
    def ult_ano(pts):
        if not pts:
            return []
        corte = date.fromisoformat(pts[-1][0]).toordinal() - 365
        return [p for p in pts if date.fromisoformat(p[0]).toordinal() >= corte]
    sparks = [svg_spark("Ibovespa, 1 ano", ult_ano(ib), S1, 0), svg_spark("USD/BRL, 1 ano", ult_ano(M.get("hist", {}).get("USD/BRL", [])), S1, 2),
              svg_spark("NTN-B 2035, 1 ano (% real)", ult_ano(n35), S1, 2, suf="%", W=480, H=90),
              svg_spark(f"Focus IPCA {a0}, 1 ano (mediana)", ult_ano([[r[0], r[1]] for r in s26]), S2, 2, suf="%")]

    # --- carimbos compactos
    def car(nome, lim):
        e = est.get(nome)
        if not e:
            return ""
        em = e.get("em") or ""
        try:
            idade = (datetime.now() - datetime.strptime(em, "%Y-%m-%d %H:%M")).days
        except ValueError:
            idade = 999
        cor = "var(--dn)" if (not e.get("ok", True) or idade > lim) else "var(--up)"
        return f'<i style="background:{cor}"></i>{nome} {em[5:16].replace("-", "/")}'
    carimbos = '<span class="carimbo">Atualizações:' + "".join(car(n, l) for n, l in (("cotações universo", 1), ("B3 COTAHIST", 4), ("Focus", 9), ("SGS mensais", 40), ("Tesouro NTN-B", 4))) + f'<i style="background:var(--up)"></i>RPM {R.get("data", "—")}</span>'

    D = decomp_ibov(M)
    M["_ibov_decomp"] = D
    corpo = f'''{strip}
{linha_ibov_painel(D, M)}
{linha_variaveis_painel(M)}
<div class="pgrid" style="margin-top:10px">
  <div><div class="pbox"><h2>Macro · realizado × Focus × BCB ({a0} e {a1})</h2>{tab_macro}</div>
       {bloco_rpm_painel()}
       <div class="pbox"><h2>Cobertura</h2>{tab_cob}</div></div>
  <div><div class="pbox"><h2>Sinais</h2><ul class="sinais">{"".join(f"<li>{x}</li>" for x in sinais)}</ul></div></div>
  <div><div class="pbox"><h2>Opinião · {O.get("data", "—")}</h2><div class="opiniao">{op}</div></div>
       <div class="pbox"><h2>Movimentos recentes</h2>{tab_mov}</div>
       <div class="pbox" style="padding:6px 10px 2px">{sparks[2]}</div></div>
</div>'''
    link_mobile = '<a class="btn-mobile" href="m.html" title="Painel resumido para o celular (m.html)">&#128241; Versão celular</a>'
    return slide("Painel", "painel", "Painel", corpo, f"Uma tela para formar opinião. O detalhe de cada bloco está nos slides abaixo. Cotações às {(mk.get('Ibovespa') or {}).get('hora', '—')[11:]}.", carimbos, cls="painel", canto=link_mobile)

def slides_juros(M: dict, sgs: dict) -> list[tuple[str, str]]:
    """Juros nominais: curva ANBIMA de hoje (pré, IPCA, implícita) e histórico de vencimento constante do Tesouro desde 2004."""
    from fontes import anbima
    S1, S2, MUT = "var(--s1)", "var(--s2)", "var(--axis)"
    out = []
    fotos = anbima.fotos()
    pc = config.DATA / "curva_tesouro.json"
    CT = json.loads(pc.read_text(encoding="utf-8")) if pc.exists() else None
    a0 = M.get("anos", [date.today().year])[0]
    focus = M.get("focus", {})
    selic = (sgs.get("432", {}).get("serie") or [])
    selic_v = selic[-1][1] if selic else None

    # --- slide 1: curva de hoje (ANBIMA) + inflação implícita vs Focus
    if fotos:
        datas = sorted(fotos)
        hoje_f = fotos[datas[-1]]
        ant = fotos[datas[0]] if len(datas) > 1 else None
        vert = hoje_f["vertices"]
        anos_v = [v[0] / 252 for v in vert]
        # curva pré hoje vs foto mais antiga disponível; curva IPCA; implícita
        def serie_v(f, idx):
            return [[str(round(v[0] / 252, 3)), v[idx]] for v in f["vertices"] if v[idx] is not None]
        W, H, ML, MR, MT, MB = 470, 250, 56, 16, 22, 30
        vert = [v for v in vert if v[0] / 252 <= 10.05]
        def g_curva(titulo, series, dec, suf, refs=None):
            xs = [x for _, _, pts in series for x, _ in pts]
            ys = [y for _, _, pts in series for _, y in pts] + [r[1] for r in (refs or [])]
            lo, hi = min(ys), max(ys); pad = (hi - lo) * 0.1 or 0.5; lo -= pad; hi += pad
            X = lambda x: ML + (x - 0) / 10.5 * (W - ML - MR); Y = lambda v: MT + (hi - v) / (hi - lo) * (H - MT - MB)
            h = [f'<text class="sub" x="{ML}" y="12">{titulo}</text>']
            for t in ticks(lo, hi, 4):
                if lo <= t <= hi:
                    h.append(f'<line class="grid" x1="{ML}" x2="{W - MR}" y1="{Y(t):.1f}" y2="{Y(t):.1f}"/><text class="tick" x="{ML - 6}" y="{Y(t) + 4:.1f}" text-anchor="end">{num(t, dec)}</text>')
            for a in range(1, 11):
                h.append(f'<text class="tick" x="{X(a):.1f}" y="{H - 10}" text-anchor="middle">{a}a</text>')
            for lab, v, cor in (refs or []):
                h.append(f'<line class="ref" style="stroke:{cor}" x1="{ML}" x2="{W - MR}" y1="{Y(v):.1f}" y2="{Y(v):.1f}"/><text class="reflab" x="{W - MR}" y="{Y(v) - 4:.1f}" text-anchor="end">{lab} {num(v, dec)}{suf}</text>')
            for nome, cor, pts in series:
                h.append('<path class="line" style="stroke:%s" d="%s"/>' % (cor, " ".join(f"{'M' if i == 0 else 'L'}{X(x):.1f},{Y(y):.1f}" for i, (x, y) in enumerate(pts))))
                xl, yl = X(pts[-1][0]), Y(pts[-1][1])
                h.append(f'<circle class="dot" cx="{xl:.1f}" cy="{yl:.1f}" r="4" style="fill:{cor}"/><text class="endlab" x="{xl - 7:.1f}" y="{yl - 8:.1f}" text-anchor="end">{num(pts[-1][1], dec)}{suf}</text>')
                for x, y in pts:
                    h.append(f'<circle data-tip="{nome} {num(x, 1)}a: {num(y, 2)}{suf}" cx="{X(x):.1f}" cy="{Y(y):.1f}" r="7" fill="transparent"/>')
            return f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="{titulo}">{"".join(h)}</svg>'
        pre_h = [(v[0] / 252, v[2]) for v in vert if v[2] is not None]
        ipca_h = [(v[0] / 252, v[1]) for v in vert if v[1] is not None]
        imp_h = [(v[0] / 252, v[3]) for v in vert if v[3] is not None]
        ser_pre = [(f"pré {datas[-1][5:]}", S1, pre_h)]
        if ant:
            ser_pre.append((f"pré {datas[0][5:]}", MUT, [(v[0] / 252, v[2]) for v in ant["vertices"] if v[2] is not None and v[0] / 252 <= 10.05]))
        refs_pre = [("Selic meta", selic_v, "var(--mut)")] if selic_v else []
        g1 = g_curva("Curva prefixada (ANBIMA), % a.a. por prazo em anos", ser_pre, 2, "%", refs_pre)
        f26 = focus.get("IPCA", {}).get(str(a0)) or []; f27 = focus.get("IPCA", {}).get(str(a0 + 1)) or []
        refs_imp = [(f"Focus IPCA {a0 + 1}", f27[-1][1], "var(--mut)")] if f27 else []
        g2 = g_curva("Inflação implícita (pré − IPCA+), % a.a.", [("implícita", S2, imp_h), ("IPCA+ (real)", S1, ipca_h)], 2, "%", refs_imp)
        leg = f'<div class="legend"><span><i style="background:{S1}"></i>hoje</span><span><i style="background:{MUT}"></i>{datas[0][8:]}/{datas[0][5:7]}</span><span><i style="background:{S2}"></i>implícita</span></div>'
        # tabela de vértices-chave
        def at(anos, idx):
            v = min(vert, key=lambda v: abs(v[0] / 252 - anos)); return v[idx]
        tr = "".join(f'<tr><td class="tk">{a} ano{"s" if a > 1 else ""}</td><td>{num(at(a, 2), 2, suf="%")}</td><td>{num(at(a, 1), 2, suf="%")}</td><td>{num(at(a, 3), 2, suf="%")}</td></tr>' for a in (1, 2, 3, 5, 10))
        incl = (at(5, 2) or 0) - (at(1, 2) or 0)
        real_ex = None
        f12 = M.get("focus_horizonte", {}).get("12m", {}).get("IPCA", [])
        if f12 and at(1, 2):
            real_ex = ((1 + at(1, 2) / 100) / (1 + f12[-1][1] / 100) - 1) * 100
        tab = (f'<table class="compact"><thead><tr><th>Prazo</th><th>Pré</th><th>IPCA+</th><th>Implícita</th></tr></thead><tbody>{tr}</tbody></table>'
               f'<p class="note" style="margin-top:8px">Inclinação 5a − 1a: <b>{num(incl, 2, "+" if incl > 0 else "", " p.p.")}</b>. Selic real ex-ante (pré 1a deflacionado pelo Focus 12 m): <b>{num(real_ex, 2, suf="%")}</b>. Focus IPCA {a0}: {num(f26[-1][1], 2, suf="%") if f26 else "—"}.</p>')
        out.append(slide("Macro", "juros-curva", "Juros nominais · curva de hoje",
                         f'{leg}<div class="grid2" style="grid-template-columns:1fr 1fr">{"<div>" + g1 + "</div>"}{"<div>" + g2 + "</div>"}</div><div class="panel" style="margin-top:12px">{tab}</div>',
                         "Estrutura a termo prefixada e IPCA da ANBIMA, e a inflação que o mercado embute entre as duas.",
                         f"ANBIMA, ETTJ de {datas[-1]} (Svensson, vértices em dias úteis ÷ 252). Fotografias diárias desde {datas[0]}."))

    # --- slide 2: histórico de vencimento constante (Tesouro Direto, desde 2004)
    if CT and CT.get("pre"):
        pz = CT["prazos_pre"]
        def col(i):
            return [[r[0], r[1 + i]] for r in CT["pre"] if r[1 + i] is not None]
        cores = [S1, S2, "var(--s3, #1baf7a)", "var(--s4, #eda100)"]
        series = [(f"{pz[i]}a", cores[k], col(i)) for k, i in enumerate([0, 1, 3, 5]) if col(i)]
        g3 = svg_linhas("ct-pre", series, 2, suf="%", W=960, H=400, titulo="Prefixado de vencimento constante (Tesouro Direto), % a.a.", refs=[("Selic meta", selic_v)] if selic_v else None)
        pr = CT["prazos_real"]
        def colr(i):
            return [[r[0], r[1 + i]] for r in CT["real"] if r[1 + i] is not None]
        g4 = svg_linhas("ct-real", [("IPCA+ 5a", S1, colr(1)), ("IPCA+ 10a", S2, colr(2))], 2, suf="%", W=470, H=340, titulo="Juro real de vencimento constante (NTN-B), % a.a.")
        # inclinação 5a-1a e implícita 5a (pré 5a vs IPCA+ 5a)
        m_pre = {r[0]: r for r in CT["pre"]}; m_real = {r[0]: r for r in CT["real"]}
        incl_s = [[d, r[1 + 3] - r[1]] for d, r in m_pre.items() if r[1] is not None and r[1 + 3] is not None]
        imp5 = [[d, ((1 + m_pre[d][1 + 3] / 100) / (1 + m_real[d][1 + 1] / 100) - 1) * 100] for d in m_pre if d in m_real and m_pre[d][1 + 3] is not None and m_real[d][1 + 1] is not None]
        g5 = svg_linhas("ct-incl", [("inclinação 5a − 1a", S1, incl_s)], 2, suf=" p.p.", W=470, H=340, titulo="Inclinação: pré 5a − pré 1a (p.p.)", refs=[("zero", 0.0)])
        g6 = svg_linhas("ct-imp", [("implícita 5a", S2, imp5)], 2, suf="%", W=470, H=340, titulo="Inflação implícita 5 anos (pré 5a vs IPCA+ 5a), %", refs=[("meta 3%", 3.0)])
        leg3 = '<div class="legend">' + "".join(f'<span><i style="background:{c}"></i>{n}</span>' for n, c, _ in series) + "</div>"
        out.append(slide("Macro", "juros-historico", "Juros nominais · histórico da curva",
                         f'<div class="panel">{leg3}{g3}</div>',
                         "Vencimento constante interpolado entre os títulos prefixados de cada dia. O seletor de janela vale aqui.",
                         "Tesouro Transparente, taxa de compra do Tesouro Direto (LTN e NTN-F), desde 2004; sem extrapolação, prazo sem título que o cerque fica vazio."))
        out.append(slide("Macro", "juros-real-implicita", "Juro real, inclinação e implícita",
                         f'<div class="grid3"><div>{g4}</div><div>{g5}</div><div>{g6}</div></div>',
                         "As três leituras que resumem o prêmio da curva: quanto paga o real longo, quanto a curva cobra do prazo, e quanta inflação está embutida.",
                         "Tesouro Direto (NTN-B, LTN, NTN-F), vencimento constante."))
    return out



def _fwd(r1, t1, r2, t2):
    """Taxa a termo entre t1 e t2 (anos), taxas % a.a. capitalizadas 252: ((1+r2)^t2/(1+r1)^t1)^(1/(t2-t1)) - 1."""
    if r1 is None or r2 is None or t2 <= t1:
        return None
    return (((1 + r2 / 100) ** t2 / (1 + r1 / 100) ** t1) ** (1 / (t2 - t1)) - 1) * 100


def _svensson(params: list[float], t: float) -> float:
    """Taxa spot (% a.a.) pela ETTJ da ANBIMA (Svensson, λ·t): β1 + β2·A + β3·(A − e^{−λ1 t}) + β4·(B − e^{−λ2 t}), A=(1−e^{−λ1 t})/(λ1 t), B idem com λ2. t em anos (du/252)."""
    b1, b2, b3, b4, l1, l2 = params
    x1, x2 = t * l1, t * l2
    A = (1 - math.exp(-x1)) / x1
    B = (1 - math.exp(-x2)) / x2
    return (b1 + b2 * A + b3 * (A - math.exp(-x1)) + b4 * (B - math.exp(-x2))) * 100


def _selic_implicita(params: list[float], meses: int = 30) -> list[tuple[float, float]]:
    """Forward de 1 mês ao longo dos próximos `meses` (Selic implícita na curva): [(anos, taxa % a.a.)]."""
    out = []
    for m in range(0, meses):
        t1, t2 = m / 12, (m + 1) / 12
        r2 = _svensson(params, t2)
        f = r2 if m == 0 else _fwd(_svensson(params, t1), t1, r2, t2)
        if f is not None:
            out.append(((t1 + t2) / 2, f))
    return out


def _fra_1a(vert: list) -> list[tuple[float, float, float]]:
    """FRAs de 1 ano ano a ano a partir dos vértices ANBIMA [du, ipca, pre, impl]: [(inicio, fim, taxa)], 0→1 é o próprio pré 1a."""
    pre = {round(v[0] / 252, 2): v[2] for v in vert if v[2] is not None}
    def r(t):
        if t == 0:
            return None
        k = min(pre, key=lambda x: abs(x - t))
        return pre[k] if abs(k - t) < 0.1 else None
    out = []
    for a in range(0, 10):
        if a == 0:
            if r(1) is not None:
                out.append((0, 1, r(1)))
        else:
            f = _fwd(r(a), a, r(a + 1), a + 1)
            if f is not None:
                out.append((a, a + 1, f))
    return out


COPOM_MES = {1: (1, 28), 2: (3, 18), 3: (5, 6), 4: (6, 17), 5: (7, 29), 6: (9, 16), 7: (11, 4), 8: (12, 9)}   # datas típicas das 8 reuniões


def slides_fra(M: dict, sgs: dict) -> list[tuple[str, str]]:
    """FRAs (taxas a termo) da curva de hoje vs Selic esperada pelo Focus, e histórico dos FRAs clássicos desde 2004."""
    from fontes import anbima
    S1, S2, MUT = "var(--s1)", "var(--s2)", "var(--axis)"
    out = []
    fotos = anbima.fotos()
    selic = (sgs.get("432", {}).get("serie") or [])
    selic_v = selic[-1][1] if selic else None
    hoje = date.today()
    if fotos:
        datas = sorted(fotos)
        fra_h = _fra_1a([v for v in fotos[datas[-1]]["vertices"]])
        fra_a = _fra_1a([v for v in fotos[datas[0]]["vertices"]]) if len(datas) > 1 else []
        # Focus por reunião -> (anos à frente, mediana)
        pts_focus = []
        for r in M.get("focus_selic", []):
            try:
                n, ano = r["reuniao"][1:].split("/"); m, d = COPOM_MES[int(n)]
                dt = date(int(ano), m, d)
                pts_focus.append(((dt - hoje).days / 365.25, r["mediana"], r["reuniao"]))
            except (KeyError, ValueError):
                pass
        W, H, ML, MR, MT, MB = 960, 205, 56, 16, 22, 30
        ys = [f for *_, f in fra_h + fra_a] + ([selic_v] if selic_v else [])
        lo, hi = min(ys), max(ys); pad = (hi - lo) * 0.15 or 0.5; lo -= pad; hi += pad
        X = lambda t: ML + t / 10.2 * (W - ML - MR); Y = lambda v: MT + (hi - v) / (hi - lo) * (H - MT - MB)
        h = [f'<text class="sub" x="{ML}" y="12">FRAs de 1 ano, ano a ano (% a.a.): o que a curva cobra para cada ano à frente</text>']
        for t in ticks(lo, hi, 4):
            if lo <= t <= hi:
                h.append(f'<line class="grid" x1="{ML}" x2="{W - MR}" y1="{Y(t):.1f}" y2="{Y(t):.1f}"/><text class="tick" x="{ML - 6}" y="{Y(t) + 4:.1f}" text-anchor="end">{num(t, 2)}</text>')
        for a in range(0, 11):
            h.append(f'<text class="tick" x="{X(a):.1f}" y="{H - 10}" text-anchor="middle">{a}a</text>')
        if selic_v:
            h.append(f'<line class="ref" style="stroke:var(--mut)" x1="{ML}" x2="{W - MR}" y1="{Y(selic_v):.1f}" y2="{Y(selic_v):.1f}"/><text class="reflab" x="{W - MR}" y="{Y(selic_v) + 12:.1f}" text-anchor="end">Selic meta {num(selic_v, 2)}%</text>')
        for fra, cor, lab in ((fra_a, MUT, datas[0][5:] if len(datas) > 1 else ""), (fra_h, S1, "hoje")):
            for a, b, f in fra:
                h.append(f'<line data-tip="FRA {a}a→{b}a ({lab}): {num(f, 2)}%" x1="{X(a) + 3:.1f}" x2="{X(b) - 3:.1f}" y1="{Y(f):.1f}" y2="{Y(f):.1f}" style="stroke:{cor};stroke-width:{3 if cor == S1 else 2};stroke-linecap:round"/>')
                if cor == S1:
                    h.append(f'<text class="cap" x="{(X(a) + X(b)) / 2:.1f}" y="{Y(f) - 7:.1f}" text-anchor="middle">{num(f, 2)}</text>')
        g1 = f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="FRAs">{"".join(h)}</svg>'
        # Selic implícita (forward mensal pela Svensson) vs Focus por reunião, próximos 2,5 anos
        sv = fotos[datas[-1]]["svensson"].get("PREFIXADOS")
        sv_a = fotos[datas[0]]["svensson"].get("PREFIXADOS") if len(datas) > 1 else None
        g2 = ""
        if sv:
            imp = _selic_implicita(sv, 30); imp_a = _selic_implicita(sv_a, 30) if sv_a else []
            W2, H2 = 600, 272
            ys2 = [v for _, v in imp + imp_a] + [v for tt, v, _rn in pts_focus if 0 <= tt <= 2.6] + ([selic_v] if selic_v else [])
            lo2, hi2 = min(ys2), max(ys2); pad2 = (hi2 - lo2) * 0.12 or 0.5; lo2 -= pad2; hi2 += pad2
            X2 = lambda t: ML + t / 2.6 * (W2 - ML - MR); Y2 = lambda v: MT + (hi2 - v) / (hi2 - lo2) * (H2 - MT - MB)
            h2 = [f'<text class="sub" x="{ML}" y="12">Selic implícita na curva (forward de 1 mês) vs Focus por reunião, % a.a.</text>']
            for t in ticks(lo2, hi2, 5):
                if lo2 <= t <= hi2:
                    h2.append(f'<line class="grid" x1="{ML}" x2="{W2 - MR}" y1="{Y2(t):.1f}" y2="{Y2(t):.1f}"/><text class="tick" x="{ML - 6}" y="{Y2(t) + 4:.1f}" text-anchor="end">{num(t, 2)}</text>')
            for m in range(0, 31, 6):
                h2.append(f'<text class="tick" x="{X2(m / 12):.1f}" y="{H2 - 10}" text-anchor="middle">{m}m</text>')
            if selic_v:
                h2.append(f'<line class="ref" style="stroke:var(--mut)" x1="{ML}" x2="{W2 - MR}" y1="{Y2(selic_v):.1f}" y2="{Y2(selic_v):.1f}"/><text class="reflab" x="{W2 - MR}" y="{Y2(selic_v) - 4:.1f}" text-anchor="end">Selic meta</text>')
            if imp_a:
                h2.append('<path class="line" style="stroke:%s;stroke-width:1.5" d="%s"/>' % (MUT, " ".join(f"{'M' if i == 0 else 'L'}{X2(t):.1f},{Y2(v):.1f}" for i, (t, v) in enumerate(imp_a))))
            h2.append('<path class="line" style="stroke:%s" d="%s"/>' % (S1, " ".join(f"{'M' if i == 0 else 'L'}{X2(t):.1f},{Y2(v):.1f}" for i, (t, v) in enumerate(imp))))
            for t, v in imp[::6]:
                h2.append(f'<circle data-tip="curva {num(t * 12, 0)}m: {num(v, 2)}%" cx="{X2(t):.1f}" cy="{Y2(v):.1f}" r="7" fill="transparent"/>')
            for t, v, rn in pts_focus:
                if 0 <= t <= 2.6:
                    h2.append(f'<circle class="dot" data-tip="Focus Selic {rn}: {num(v, 2)}%" cx="{X2(t):.1f}" cy="{Y2(v):.1f}" r="4.5" style="fill:{S2}"/>')
            xl, yl = X2(imp[-1][0]), Y2(imp[-1][1])
            h2.append(f'<text class="endlab" x="{xl - 6:.1f}" y="{yl - 8:.1f}" text-anchor="end">{num(imp[-1][1], 2)}%</text>')
            g2 = f'<svg class="chart" viewBox="0 0 {W2} {H2}" role="img" aria-label="Selic implícita">{"".join(h2)}</svg>'
        leg = (f'<div class="legend"><span><i style="background:{S1}"></i>curva hoje ({datas[-1][8:]}/{datas[-1][5:7]})</span>'
               + (f'<span><i style="background:{MUT}"></i>curva {datas[0][8:]}/{datas[0][5:7]}</span>' if len(datas) > 1 else "")
               + f'<span><i style="background:{S2};border-radius:50%"></i>Selic esperada pelo Focus, por reunião</span></div>')
        # tabela dos FRAs clássicos de hoje + variação vs foto anterior
        def fra(vert, t1, t2):
            pre = {round(v[0] / 252, 2): v[2] for v in vert if v[2] is not None}
            def r(t):
                k = min(pre, key=lambda x: abs(x - t)); return pre[k] if abs(k - t) < 0.1 else None
            return _fwd(r(t1), t1, r(t2), t2)
        vh = fotos[datas[-1]]["vertices"]; va = fotos[datas[0]]["vertices"] if len(datas) > 1 else None
        tr = []
        for nome, t1, t2 in (("1a1a", 1, 2), ("2a1a", 2, 3), ("3a2a", 3, 5), ("5a5a", 5, 10), ("2a3a", 2, 5)):
            fh = fra(vh, t1, t2); fa = fra(va, t1, t2) if va else None
            d = (fh - fa) if (fh is not None and fa is not None) else None
            tr.append(f'<tr><td class="tk">{nome}<small>{t1}a → {t2}a</small></td><td>{num(fh, 2, suf="%")}</td><td class="{dlt_cls(d)}">{num(d, 2, "+" if d and d > 0 else "", " p.p.") if d is not None else "—"}</td></tr>')
        f1a1a = fra(vh, 1, 2)
        fs27 = next((r["mediana"] for r in M.get("focus_selic", []) if r["reuniao"].endswith("/2027") and r["reuniao"].startswith("R8")), None)
        nota = f'FRA 1a1a de {num(f1a1a, 2, suf="%")} contra Selic de {num(fs27, 2, suf="%")} esperada pelo Focus para o fim de 2027: a curva cobra {num(f1a1a - fs27, 2, "+" if f1a1a - fs27 > 0 else "", " p.p.")} acima do consenso.' if (f1a1a and fs27) else ""
        tab = f'<table class="compact"><thead><tr><th>FRA</th><th>Hoje</th><th>Δ vs {datas[0][8:]}/{datas[0][5:7]}</th></tr></thead><tbody>{"".join(tr)}</tbody></table><p class="note" style="margin-top:8px">{nota}</p>'
        out.append(slide("Macro", "juros-fra", "Juros nominais · FRAs",
                         f'{leg}<div class="panel" style="padding:10px 14px 4px">{g1}</div><div class="grid2" style="grid-template-columns:1.5fr 1fr;margin-top:12px"><div>{g2}</div><div>{tab}</div></div>',
                         "Taxas a termo de 1 ano ano a ano, e a Selic mês a mês que a curva embute contra a que o Focus espera. A distância é o prêmio.",
                         f"ANBIMA ETTJ de {datas[-1]}; FRA(t1,t2) = ((1+r2)^t2 / (1+r1)^t1)^(1/(t2−t1)) − 1, base 252. Datas do Copom aproximadas pelo calendário típico."))
    # histórico dos FRAs clássicos (Tesouro Direto, vencimento constante)
    pc = config.DATA / "curva_tesouro.json"
    if pc.exists():
        CT = json.loads(pc.read_text(encoding="utf-8"))
        pz = CT["prazos_pre"]; idx = {p: 1 + i for i, p in enumerate(pz)}
        def serie(t1, t2):
            return [[r[0], _fwd(r[idx[t1]], t1, r[idx[t2]], t2)] for r in CT["pre"] if r[idx[t1]] is not None and r[idx[t2]] is not None]
        ser = [("1a1a", S1, serie(1, 2)), ("2a1a", S2, serie(2, 3)), ("3a2a", "var(--s3)", serie(3, 5)), ("5a5a", "var(--s4)", serie(5, 10))]
        ser = [x for x in ser if x[2]]
        g2 = svg_linhas("fra-hist", ser, 2, suf="%", W=960, H=400, titulo="FRAs de vencimento constante (Tesouro Direto), % a.a.", refs=[("Selic meta", selic_v)] if selic_v else None)
        leg2 = '<div class="legend">' + "".join(f'<span><i style="background:{c}"></i>{n}</span>' for n, c, _ in ser) + "</div>"
        out.append(slide("Macro", "juros-fra-historico", "FRAs · histórico",
                         f'<div class="panel">{leg2}{g2}</div>',
                         "Os mesmos FRAs calculados dia a dia sobre a curva de vencimento constante. O 5a5a só existe quando há título de 10 anos.",
                         "Tesouro Direto (LTN e NTN-F) desde 2004. Linhas interrompidas onde falta título no prazo."))
    return out


def slide_linha_tempo(C: dict, stem: str, M: dict, sgs: dict) -> tuple[str, str] | None:
    """Linha do tempo da visão do gestor: tabela por data + chamada de Selic fim-de-ano vs Focus vs Selic realizada."""
    lt = C.get("linha_do_tempo") or []
    if not lt:
        return None
    S1, S2 = "var(--s1)", "var(--s2)"
    nome = C.get("fundo", stem)
    a0 = M.get("anos", [date.today().year])[0]
    tr = []
    for e in lt:
        tipo = e.get("tipo", "")
        cor = "var(--up)" if tipo.startswith("prim") else "var(--mut)"
        cel = "".join(f'<td style="text-align:left;white-space:normal;font-size:11.6px;line-height:1.28;vertical-align:top;padding:3px 6px">{(e.get(k) or "—")}</td>' for k in ("juros", "inflacao", "posicoes"))
        tr.append(f'<tr><td class="tk" style="vertical-align:top;white-space:nowrap;padding:3px 6px">{e["data"][8:]}/{e["data"][5:7]}/{e["data"][2:4]}<br><small style="color:{cor}">{e.get("fonte", "")}</small></td>{cel}</tr>')
    tab = f'<table class="compact"><thead><tr><th>Data · fonte</th><th style="text-align:left">Juros</th><th style="text-align:left">Inflação</th><th style="text-align:left">Posições</th></tr></thead><tbody>{"".join(tr)}</tbody></table>'
    # gráfico: chamada do gestor para Selic fim-2026 (pontos) vs Focus fim-2026 (linha) vs Selic meta (linha)
    pts_g = [[e["data"], e["selic_fim_2026"]] for e in lt if e.get("selic_fim_2026") is not None]
    focus = (M.get("focus", {}).get("Selic", {}).get(str(a0)) or [])
    d0 = lt[0]["data"]
    f_ser = [[r[0], r[1]] for r in focus if r[0] >= d0]
    selic = [[d, v] for d, v in (sgs.get("432", {}).get("serie") or []) if d >= d0]
    g = svg_linhas(f"lt-{stem}", [(f"Focus Selic fim {a0}", S2, f_ser), ("Selic meta", "var(--axis)", selic)] + ([("chamada do gestor", S1, pts_g)] if pts_g else []),
                   2, suf="%", W=400, H=250, titulo=f"Selic no fim de {a0}: gestor × Focus × realizado")
    leg = (f'<div class="legend"><span><i style="background:{S1}"></i>gestor</span><span><i style="background:{S2}"></i>Focus</span><span><i style="background:var(--axis)"></i>Selic meta</span>'
           f'<span style="color:var(--up)">■ fonte primária</span><span class="mut">■ imprensa</span></div>')
    ipca = [(e["data"], e["ipca_2026"]) for e in lt if e.get("ipca_2026") is not None]
    f_ipca = (M.get("focus", {}).get("IPCA", {}).get(str(a0)) or [])
    nota_ipca = f'Última chamada de IPCA {a0}: {num(ipca[-1][1], 1, suf="%")} ({ipca[-1][0][8:]}/{ipca[-1][0][5:7]}) contra {num(f_ipca[-1][1], 2, suf="%") if f_ipca else "—"} do Focus hoje.' if ipca else ""
    corpo = (f'<div class="grid2" style="grid-template-columns:2.3fr 1fr;align-items:start"><div>{tab}</div>'
             f'<div>{leg}{g}<p class="note" style="margin-top:8px">{nota_ipca}</p></div></div>')
    return slide("Opinião qualificada", f"carta-{stem}-tempo", f"{nome} · evolução da visão", corpo,
                 "O que o gestor disse ao longo do tempo sobre juros, inflação e posições, e como a chamada de Selic caminhou contra o mercado.",
                 "Fontes primárias (cartas, relatórios, evento da gestora) em verde; entrevistas à imprensa em cinza. Ver lista de links no slide anterior.")


def slides_carteiras_cvm(M: dict) -> list[tuple[str, str]]:
    """Carteiras de fundos pela CVM (CDA), com ~6 meses de defasagem: maiores posições e variação contra o mês anterior."""
    from fontes import cvm_cda
    out = []
    for nome, cnpj in getattr(config, "FUNDOS_CVM", {}).items():
        meses = cvm_cda.meses_disponiveis(6)
        carts = [c for c in (cvm_cda.carteira(cnpj, m) for m in meses) if c and c["acoes"]]
        if not carts:
            continue
        atual, ant = carts[-1], (carts[-2] if len(carts) > 1 else None)
        tot = atual["total_acoes"] or 1
        pesos_ant = {a[0]: a[2] / (ant["total_acoes"] or 1) for a in ant["acoes"]} if ant else {}
        tr = []
        for cod, nm, v, q in atual["acoes"][:14]:
            w = v / tot
            d = (w - pesos_ant[cod]) if cod in pesos_ant else None
            tr.append(f'<tr><td class="tk">{cod}<small>{nm[:18]}</small></td><td>{num(v / 1e6, 0)}</td><td>{num(w * 100, 1, suf="%")}</td><td class="{dlt_cls(d)}">{num(d * 100, 1, "+" if d and d > 0 else "", " p.p.") if d is not None else "nova"}</td></tr>')
        saiu = [c for c in pesos_ant if c not in {a[0] for a in atual["acoes"]}] if ant else []
        # barras dos 12 maiores pesos
        g = svg_hbar([(a[0], a[2] / tot * 100) for a in atual["acoes"][:12]], W=470, RH=15, ML=80, MR=60, dec=1, suf="%")
        mes = atual["mes"]
        cab = f'{atual["nome"].title()} · PL R$ {num((atual["pl"] or 0) / 1e9, 1, suf=" bi")} · {len(atual["acoes"])} papéis · ações R$ {num(tot / 1e9, 1, suf=" bi")}'
        out.append(slide("Opinião qualificada", f"cvm-{nome.lower().replace(' ', '-')}", f"{nome} · carteira pela CVM",
                         f'<div class="grid2" style="grid-template-columns:1fr 1.2fr;align-items:start"><div><h2 style="font-size:13px;margin:0 0 6px">Peso das 12 maiores (% da carteira de ações)</h2>{g}'
                         f'<p class="note">{("Saíram desde " + ant["mes"][4:] + "/" + ant["mes"][:4] + ": " + ", ".join(saiu[:8])) if saiu else ""}</p></div>'
                         f'<div><table class="compact"><thead><tr><th>Papel</th><th>R$ mi</th><th>Peso</th><th>Δ vs mês ant.</th></tr></thead><tbody>{"".join(tr)}</tbody></table></div></div>',
                         f'{cab}. Competência {mes[4:]}/{mes[:4]}: a CVM abre as posições quando vence o sigilo de 180 dias.',
                         f"CVM, dados abertos, CDA (cda_fi_{mes}.zip, BLC_4). Defasagem de ~6 meses por sigilo; meses mais recentes só mostram o agregado por tipo de ativo."))
    return out


def carteira_btg() -> dict | None:
    """Última carteira mensal do BTG 10SIM (carteiras/btg_10sim.json) com a anterior, para trocas e comparação."""
    p = config.RAIZ / "carteiras" / "btg_10sim.json"
    if not p.exists():
        return None
    J = json.loads(p.read_text(encoding="utf-8"))
    meses = sorted(J.get("meses", []), key=lambda m: m["mes"])
    if not meses or not meses[-1].get("carteira"):
        return None
    return {"casa": J.get("casa", "BTG Pactual"), "produto": J.get("produto", "10SIM"), "atual": meses[-1], "anterior": meses[-2] if len(meses) > 1 else None}


def _tk_atual(t: str) -> str:
    """Código atual de um papel que mudou de ticker (ELET3→AXIA3, EMBR3→EMBJ3, ARZZ3→AZZA3, CCRO3→MOTV3, STOC31→STOC34,
    CPLE6/CPLE5→CPLE3 após a unificação de classes, JBSS3→JBSS32 após a migração para a NYSE): o histórico do 10SIM é
    contado por empresa, não por código. Mapa local: não altera as séries de preço (classes diferentes não se emendam)."""
    inv = {v: k for k, v in getattr(config, "ALIAS_TICKER", {}).items()}
    extra = {"STOC31": "STOC34", "CPLE6": "CPLE3", "CPLE5": "CPLE3", "JBSS3": "JBSS32", "ELET6": "AXIA3", "AXIA6": "AXIA3"}
    return inv.get(t, extra.get(t, t))


def slide_carteiras_btg() -> tuple[str, str] | None:
    """Carteira recomendada do BTG (10SIM): composição, trocas do mês, múltiplos e tese por papel, desempenho."""
    C = carteira_btg()
    if not C:
        return None
    at, ant = C["atual"], C["anterior"]
    pesos_ant = {_tk_atual(r["ticker"]): r["peso"] for r in (ant or {}).get("carteira", [])}
    cob = set(config.UNIVERSO)
    linhas = []
    for r in sorted(at["carteira"], key=lambda r: (-r["peso"], r["ticker"])):
        pa = pesos_ant.get(_tk_atual(r["ticker"]))
        dp = "novo" if pa is None else (num(r["peso"] - pa, 0, "+" if r["peso"] > pa else "", " p.p.") if r["peso"] != pa else "=")
        tk = f'<b>{r["ticker"]}</b>' if r["ticker"] in cob else r["ticker"]
        linhas.append(f'<tr><td class="tk">{tk}<small>{r.get("empresa", "")} · {r.get("setor", "")}</small></td><td>{num(r["peso"], 0, suf="%")}</td>'
                      f'<td class="{"up" if pa is None or (pa is not None and r["peso"] > pa) else ("dn" if pa is not None and r["peso"] < pa else "mut")}">{dp}</td>'
                      f'<td class="{dlt_cls(r.get("upside"))}">{num(r.get("upside"), 0, suf="%") if r.get("upside") is not None else "—"}</td>'
                      f'<td>{num(r.get("pl26"), 1, suf="x") if r.get("pl26") else "—"}<span class="mut"> / </span>{num(r.get("pl27"), 1, suf="x") if r.get("pl27") else "—"}</td>'
                      f'<td>{num(r.get("ev27"), 1, suf="x") if r.get("ev27") else "—"}</td><td>{num((r.get("mcap") or 0) / 1000, 0)}</td></tr>')
    saidas = [t for t in pesos_ant if t not in {_tk_atual(r["ticker"]) for r in at["carteira"]}]
    tab = (f'<table class="mini"><thead><tr><th>Papel</th><th>Peso</th><th>vs mês ant.</th><th>Upside</th><th>P/L 26 / 27</th><th>EV/EBITDA 27</th><th>Mkt cap R$ bi</th></tr></thead><tbody>{"".join(linhas)}</tbody></table>'
           + (f'<p class="note" style="margin:6px 0 0">Saíram: {", ".join(saidas)}.</p>' if saidas else ""))
    trocas = "".join(f'<li><b>{t["entra"]}</b> entra no lugar de <b>{t["sai"]}</b>: {t.get("motivo", "")}</li>' if "entra" in t else f'<li><b>{t["peso"]}</b> de {t["de"]}% para {t["para"]}%.</li>' for t in at.get("trocas", []))
    teses = "".join(f'<p><b>{r["ticker"]}</b> · {r["tese"]}</p>' for r in at["carteira"] if r.get("tese"))
    d = at.get("desempenho", {})
    mes_ant = ant["mes"] if ant else ""
    desemp = (f'<div class="tiles strip" style="grid-template-columns:repeat(3,1fr);margin-bottom:10px">'
              f'<div class="tile"><div class="l">Mês anterior ({mes_ant[5:]}/{mes_ant[2:4]})</div><div class="v {dlt_cls(d.get("mes_anterior"))}">{num(d.get("mes_anterior"), 1, "+" if (d.get("mes_anterior") or 0) > 0 else "", "%")}</div><div class="d">Ibovespa {num(d.get("ibov_mes_anterior"), 1, "+" if (d.get("ibov_mes_anterior") or 0) > 0 else "", "%")}</div></div>'
              f'<div class="tile"><div class="l">No ano</div><div class="v {dlt_cls(d.get("ytd"))}">{num(d.get("ytd"), 1, "+" if (d.get("ytd") or 0) > 0 else "", "%")}</div><div class="d">Ibovespa {num(d.get("ibov_ytd"), 1, "+" if (d.get("ibov_ytd") or 0) > 0 else "", "%")} · CDI {num(d.get("cdi_ytd"), 1, "+", "%")}</div></div>'
              f'<div class="tile"><div class="l">Desde out/2009</div><div class="v">{num(d.get("desde_out2009"), 0, "+", "%")}</div><div class="d">Ibovespa {num(d.get("ibov_desde_out2009"), 0, "+", "%")} · IBrX-50 {num(d.get("ibrx50_desde_out2009"), 0, "+", "%")}</div></div></div>')
    corpo = (f'<p class="note" style="margin:0 0 8px"><b>{at.get("titulo", "")}.</b> {at.get("tese", "")}</p>{desemp}'
             f'<div class="grid2" style="grid-template-columns:1.25fr 1fr;align-items:start"><div>{tab}<h2 style="font-size:13px;margin:10px 0 4px">Trocas do mês</h2><ul class="sinais">{trocas}</ul></div>'
             f'<div class="opiniao" style="font-size:12.5px">{teses}</div></div>')
    m = at["mes"]
    return slide("Opinião qualificada", "carteira-btg-10sim", f'{C["casa"]} · {C["produto"]} {m[5:]}/{m[:4]}', corpo,
                 "A carteira mensal do sell-side como termômetro do consenso comprador: o que entra, o que sai e a tese de cada nome.",
                 f'{C["casa"]}, Brazil 10SIM de {at.get("data", m)} (Carlos Sequeira e equipe). Múltiplos e upside são estimativas do próprio BTG. Arquivo manual carteiras/btg_10sim.json.')


def slide_carteiras_btg_hist(M: dict | None = None) -> tuple[str, str] | None:
    """Histórico do BTG 10SIM (carteiras/btg_10sim.json → 'historico'): acumulado desde 2009 contra o Ibovespa a cada relatório,
    YTD relativo, matriz de carteiras (papel × mês) e recorrência por papel."""
    p = config.RAIZ / "carteiras" / "btg_10sim.json"
    if not p.exists():
        return None
    J = json.loads(p.read_text(encoding="utf-8"))
    H = sorted(J.get("historico", []), key=lambda h: h["mes"])
    if len(H) < 6:
        return None
    S1, S2, MUT = "var(--s1)", "var(--s2)", "var(--axis)"
    def dref(h):   # data de referência do relatório = 1º dia do mês da carteira
        return h["mes"] + "-01"
    # acumulado desde out/2009 (nível): 10SIM vs Ibovespa vs IBrX-50, um ponto por relatório
    s_a = [[dref(h), h["acum_2009"]] for h in H if h.get("acum_2009") is not None]
    s_b = [[dref(h), h["acum_2009_ibov"]] for h in H if h.get("acum_2009_ibov") is not None]
    s_c = [[dref(h), h["acum_2009_ibrx50"]] for h in H if h.get("acum_2009_ibrx50") is not None]
    g1 = svg_linhas("btg-acum", [("10SIM", S1, s_a), ("Ibovespa", S2, s_b), ("IBrX-50", MUT, s_c)], 0, suf="%", W=620, H=250, gap=70,
                    titulo="Acumulado desde out/2009 informado em cada relatório (%)")
    # razão 10SIM/Ibovespa (base 1 no 1º relatório): sobe = carteira ganhando do índice
    razao = []
    for h in H:
        a, b = h.get("acum_2009"), h.get("acum_2009_ibov")
        if a is not None and b is not None and b > -100:
            razao.append([dref(h), (1 + a / 100) / (1 + b / 100)])
    if razao:
        base = razao[0][1]
        razao = [[d, v / base * 100] for d, v in razao]
    g2 = svg_linhas("btg-razao", [("10SIM ÷ Ibovespa", S1, razao)], 1, W=620, H=250, gap=70, refs=[("início = 100", 100.0)],
                    titulo=f"Retorno relativo ao Ibovespa desde {H[0]['mes'][5:]}/{H[0]['mes'][2:4]} (base 100)") if razao else ""
    # matriz papel × mês (últimos 24 meses): célula = peso
    ult = H[-24:]
    ordem = {}
    ex = {}                                                    # código atual -> códigos antigos vistos (ex-ELET3)
    for h in ult:
        for c in h["carteira"]:
            t = _tk_atual(c["ticker"])
            if t != c["ticker"]:
                ex.setdefault(t, set()).add(c["ticker"])
            ordem.setdefault(t, [0, 0]); ordem[t][0] += 1; ordem[t][1] = h["mes"]
    tks = sorted(ordem, key=lambda t: (-ordem[t][0], t))
    cob = set(config.UNIVERSO)
    def cel(peso):
        if not peso:
            return '<td style="padding:1px 3px"></td>'
        op = 0.25 + 0.75 * min(peso, 15) / 15
        return f'<td style="padding:1px 3px;text-align:center;background:rgba(37,99,235,{op:.2f});color:#fff;font-size:10px">{peso}</td>'
    cab = "".join(f'<th style="padding:1px 2px;font-size:9.5px;writing-mode:vertical-rl;transform:rotate(180deg);text-align:left">{h["mes"][5:]}/{h["mes"][2:4]}</th>' for h in ult)
    linhas = []
    for t in tks:
        pesos = {h["mes"]: next((c["peso"] for c in h["carteira"] if _tk_atual(c["ticker"]) == t), None) for h in ult}
        rot = ("<b>" + t + "</b>" if t in cob else t) + (f'<small>ex-{"/".join(sorted(ex[t]))}</small>' if ex.get(t) else "")
        linhas.append(f'<tr><td class="tk" style="padding:1px 4px;font-size:11px">{rot}<small>{ordem[t][0]} m</small></td>' + "".join(cel(pesos[h["mes"]]) for h in ult) + "</tr>")
    matriz = f'<table class="mini" style="border-collapse:collapse"><thead><tr><th style="text-align:left">Papel · meses</th>{cab}</tr></thead><tbody>{"".join(linhas)}</tbody></table>'
    # recorrência total (todo o histórico) e leitura
    tot, ex_tot = {}, {}
    for h in H:
        for c in h["carteira"]:
            t = _tk_atual(c["ticker"])
            if t != c["ticker"]:
                ex_tot.setdefault(t, set()).add(c["ticker"])
            tot[t] = tot.get(t, 0) + 1
    top = sorted(tot.items(), key=lambda x: (-x[1], x[0]))[:12]
    rec = "".join(f'<tr><td class="tk">{"<b>" + t + "</b>" if t in cob else t}{"<small>ex-" + "/".join(sorted(ex_tot[t])) + "</small>" if ex_tot.get(t) else ""}</td><td>{n}</td><td>{num(n / len(H) * 100, 0, suf="%")}</td></tr>' for t, n in top)
    tab_rec = f'<table class="mini"><thead><tr><th>Papel</th><th>Meses na carteira</th><th>de {len(H)}</th></tr></thead><tbody>{rec}</tbody></table>'
    # YTD relativo por relatório (últimos 12)
    ytd = "".join(f'<tr><td class="tk">{h["mes"][5:]}/{h["mes"][2:4]}</td><td class="{dlt_cls(h.get("ret_mes_anterior"))}">{num(h.get("ret_mes_anterior"), 1, "+" if (h.get("ret_mes_anterior") or 0) > 0 else "", "%") if h.get("ret_mes_anterior") is not None else "—"}</td>'
                  f'<td>{num(h.get("ytd"), 1, suf="%") if h.get("ytd") is not None else "—"}</td><td>{num(h.get("ytd_ibov"), 1, suf="%") if h.get("ytd_ibov") is not None else "—"}</td>'
                  f'<td class="{dlt_cls((h.get("ytd") or 0) - (h.get("ytd_ibov") or 0)) if h.get("ytd") is not None and h.get("ytd_ibov") is not None else ""}">{num(h["ytd"] - h["ytd_ibov"], 1, "+" if h["ytd"] - h["ytd_ibov"] > 0 else "", " p.p.") if h.get("ytd") is not None and h.get("ytd_ibov") is not None else "—"}</td></tr>'
                  for h in H[-12:])
    tab_ytd = f'<table class="mini"><thead><tr><th>Relatório</th><th>Mês anterior</th><th>YTD 10SIM</th><th>YTD Ibov</th><th>Δ</th></tr></thead><tbody>{ytd}</tbody></table>'
    leg = f'<div class="legend"><span><i style="background:{S1}"></i>10SIM</span><span><i style="background:{S2}"></i>Ibovespa</span><span><i style="background:{MUT}"></i>IBrX-50</span></div>'
    corpo = (f'{leg}<div class="grid2"><div>{g1}</div><div>{g2}</div></div>'
             f'<div class="grid2" style="grid-template-columns:1.7fr 1fr;align-items:start;margin-top:10px"><div><h2 style="font-size:13px;margin:0 0 4px">Carteira mês a mês (peso %, últimos {len(ult)} relatórios; negrito = minha cobertura)</h2><div style="overflow-x:auto">{matriz}</div></div>'
             f'<div><h2 style="font-size:13px;margin:0 0 4px">Papéis mais recorrentes desde {H[0]["mes"][5:]}/{H[0]["mes"][2:4]}</h2>{tab_rec}<h2 style="font-size:13px;margin:10px 0 4px">Desempenho citado nos últimos 12 relatórios</h2>{tab_ytd}</div></div>')
    return slide("Opinião qualificada", "carteira-btg-10sim-hist", f'{J.get("casa", "BTG Pactual")} · {J.get("produto", "10SIM")} histórico', corpo,
                 f"{len(H)} relatórios mensais ({H[0]['mes'][5:]}/{H[0]['mes'][2:4]} a {H[-1]['mes'][5:]}/{H[-1]['mes'][2:4]}): o que a carteira do sell-side carregou, por quanto tempo, e como foi contra o índice.",
                 "BTG Pactual, Brazil 10SIM (portal de research, lido no visor). Acumulado desde out/2009 e YTD são os números citados em cada relatório (com o Ibovespa e o IBrX-50 do mesmo texto); a razão 10SIM/Ibovespa é derivada deles. Pesos: Table 1 de cada relatório; meses com tabela em imagem foram reconstruídos pelo texto. Arquivo manual carteiras/btg_10sim.json.")


def slides_opiniao(M: dict | None = None, sgs: dict | None = None) -> list[tuple[str, str]]:
    """Opinião qualificada: cartas de gestão de bons fundos (cartas/*.json) + carteiras pela CVM (config.FUNDOS_CVM)."""
    out = []
    M, sgs = M or {}, sgs or {}
    dirp = config.RAIZ / "cartas"
    if not dirp.exists():
        return out
    cs = slide_consenso_cartas(dirp)
    if cs:
        out.append(cs)
    for f in sorted(dirp.glob("*.json")):
        if f.name.startswith("_"):
            continue
        C = json.loads(f.read_text(encoding="utf-8"))
        nome = C.get("fundo", f.stem)
        d = C.get("desempenho", {})
        def li(xs):
            return "".join(f"<li>{x}</li>" for x in xs)
        cen = C.get("cenario", {})
        pos = C.get("posicoes", {})
        _completa_desempenho_cvm(C, d, sgs)
        # slide 1: cenário e posições (fundos sem carta pública não têm o que mostrar aqui)
        if cen.get("global") or cen.get("brasil") or pos:
            corpo1 = (f'<div class="grid2"><div><h2 style="font-size:14px;margin:0 0 6px">Cenário global</h2><ul class="note" style="font-size:13.5px;padding-left:18px">{li(cen.get("global", []))}</ul>'
                      f'<h2 style="font-size:14px;margin:10px 0 6px">Brasil</h2><ul class="note" style="font-size:13.5px;padding-left:18px">{li(cen.get("brasil", []))}</ul></div>'
                      f'<div><h2 style="font-size:14px;margin:0 0 6px">Posições</h2><table class="compact"><tbody>' +
                      "".join(f'<tr><td class="tk" style="white-space:nowrap">{k.replace("_", " ").capitalize()}</td><td style="text-align:left;white-space:normal;font-size:13px">{v if not isinstance(v, dict) else ", ".join(f"{a} {b}%" for a, b in v.items())}</td></tr>' for k, v in pos.items()) +
                      f'</tbody></table></div></div>')
            out.append(slide("Opinião qualificada", f"carta-{f.stem}", f"{nome} · cenário e posições", corpo1,
                             f'{C.get("gestora", "")} · {C.get("tipo", "")}. Última leitura: {C.get("data", "—")}.',
                             " · ".join(f'<a href="{s["url"]}" style="color:inherit">{s["nome"]}</a>' for s in C.get("fontes", []))))
        # slide 2: tese longa, leitura e desempenho
        anos = d.get("anos", {})
        tr = "".join(f'<tr><td class="tk">{a}</td><td>{num(v["fundo"], 2, suf="%")}</td><td>{num(v["cdi"], 2, suf="%")}</td><td class="{dlt_cls(v["fundo"] - v["cdi"])}">{num(v["fundo"] - v["cdi"], 2, "+" if v["fundo"] > v["cdi"] else "", " p.p.")}</td></tr>' for a, v in anos.items())
        atr = d.get("atribuicao_ano", [])
        g_atr = svg_hbar([(k, v) for k, v in atr if k != "CDI"], W=470, RH=16, ML=150, MR=56, dec=2, suf=" p.p.") if atr else ""
        m26 = d.get("mensal_2026", [])
        g_m = svg_colunas(f"Retorno mensal {date.today().year} (%)", [m for m, _ in m26], [v for _, v in m26], "var(--s1)", 2, "%", W=470, H=170) if m26 else ""
        tiles = "".join(f'<div class="tile"><div class="l">{l}</div><div class="v">{v}</div><div class="d">{s}</div></div>' for l, v, s in (
            ("No ano", num(d.get("ano", {}).get("fundo"), 2, suf="%"), f'{num(d.get("ano", {}).get("pct_cdi"), 0, suf="% do CDI")}'),
            ("12 meses", num(d.get("12m", {}).get("fundo"), 2, suf="%"), f'{num(d.get("12m", {}).get("pct_cdi"), 0, suf="% do CDI")}'),
            ("Desde o início", num(d.get("inicio", {}).get("fundo"), 2, suf="%"), f'{num(d.get("inicio", {}).get("pct_cdi"), 0, suf="% do CDI")} · CDI + {num(d.get("inicio", {}).get("excesso_aa"), 2, suf=" p.p. a.a.")}'),
            ("Sharpe · vol", f'{num(d.get("sharpe"), 2)} · {num(d.get("vol"), 1, suf="%")}', f'PL médio 12 m R$ {num(d.get("pl_medio_12m_mi"), 0, suf=" mi")}')))
        corpo2 = (f'<div class="tiles" style="grid-template-columns:repeat(4,1fr)">{tiles}</div>'
                  f'<div class="grid3"><div><h2 style="font-size:13px;margin:0 0 4px">Atribuição no ano (p.p.), ex-CDI</h2>{g_atr}</div><div>{g_m}<table class="compact" style="margin-top:6px"><thead><tr><th>Ano</th><th>Fundo</th><th>CDI</th><th>Δ</th></tr></thead><tbody>{tr}</tbody></table></div>'
                  f'<div><h2 style="font-size:13px;margin:0 0 4px">Minha leitura</h2><ul class="note" style="font-size:11.8px;line-height:1.35;padding-left:16px">{li(C.get("leitura", []))}</ul></div></div>')
        out.append(slide("Opinião qualificada", f"carta-{f.stem}-desempenho", f"{nome} · desempenho e leitura", corpo2,
                         "O que o fundo entregou, de onde veio o resultado, e o que a carta diz de estrutural.",
                         f"Relatório mensal e carta do gestor, {C.get('gestora', '')}. Atribuição e retornos como publicados; 'Minha leitura' é interpretação nossa."))
        pf = slide_performance_cartas(C, f.stem, sgs)
        if pf:
            out.append(pf)
        ct = slide_cartas_trimestrais(C, f.stem)
        if ct:
            out.append(ct)
        lt = slide_linha_tempo(C, f.stem, M, sgs)
        if lt:
            out.append(lt)
    out += slides_carteiras_cvm(M)
    return out


def _completa_desempenho_cvm(C: dict, d: dict, sgs: dict) -> None:
    """Preenche '12m' e 'inicio' (fundo, CDI, % do CDI) pela cota diária da CVM quando a ficha não traz esses números."""
    if (d.get("12m") and d.get("inicio")) or not C.get("cnpj"):
        return
    from fontes import cvm_inf_diario
    f = cvm_inf_diario.CACHE / f"{cvm_inf_diario._limpo(C['cnpj'])}.json"
    if not f.exists():
        return
    serie = [[dd, v] for dd, v, *_ in json.loads(f.read_text(encoding="utf-8")).get("serie", [])]
    cdi = sgs.get("12", {}).get("serie") or []
    if len(serie) < 30 or not cdi:
        return
    cdi_d = {dd: v for dd, v in cdi}
    def tramo(ini: str):
        pts = [p for p in serie if p[0] >= ini]
        ant = [p for p in serie if p[0] < ini]
        base = ant[-1] if ant else pts[0]
        rf = (pts[-1][1] / base[1] - 1) * 100
        acc = 1.0
        for dd, _ in pts:
            acc *= 1 + cdi_d.get(dd, 0) / 100
        rc = (acc - 1) * 100
        return {"fundo": round(rf, 2), "cdi": round(rc, 2), "pct_cdi": round(rf / rc * 100, 1) if rc else None}
    fim = serie[-1][0]
    um_ano = f"{int(fim[:4]) - 1}{fim[4:]}"
    d.setdefault("12m", tramo(um_ano))
    ini = C.get("inicio") or serie[0][0]
    t0 = tramo(ini)
    anos = max((datetime.fromisoformat(fim) - datetime.fromisoformat(max(ini, serie[0][0]))).days / 365.25, 0.1)
    t0["excesso_aa"] = round(((1 + t0["fundo"] / 100) ** (1 / anos) - (1 + t0["cdi"] / 100) ** (1 / anos)) * 100, 2)
    d.setdefault("inicio", t0)


def slide_consenso_cartas(dirp) -> tuple[str, str] | None:
    """Consenso e discordância entre as casas: matriz tema × casa (sinal + nota curta) a partir de cartas/_consenso.json,
    mais as listas 'onde concordam' e 'onde discordam'."""
    f = dirp / "_consenso.json"
    if not f.exists():
        return None
    K = json.loads(f.read_text(encoding="utf-8"))
    casas = K.get("casas", [])
    temas = K.get("temas", [])
    COR = {"+": ("var(--up)", "comprado / aplicado"), "-": ("var(--dn)", "vendido / tomado"), "0": ("var(--axis)", "zerado / neutro"), "~": ("var(--s2)", "tático / reduzindo")}
    VER = {"consenso": ("var(--up)", "consenso"), "maioria": ("var(--s1)", "maioria"), "dividido": ("var(--s2)", "dividido"), "discordância": ("var(--dn)", "discordância")}
    def badge(txt, cor):
        return f'<span style="display:inline-block;padding:1px 7px;border-radius:9px;background:{cor};color:#fff;font-size:10.5px;font-weight:600;white-space:nowrap">{txt}</span>'
    tr = []
    for t in temas:
        cells = []
        for c in casas:
            s, txt = (t.get("pos", {}).get(c) or ["", ""])[:2]
            cor = COR.get(s, (None, ""))[0]
            dot = f'<span style="display:inline-block;width:9px;height:9px;border-radius:50%;background:{cor};vertical-align:-1px;margin-right:4px"></span>' if cor else ""
            cells.append(f'<td style="text-align:left;white-space:normal;font-size:10.6px;line-height:1.2;padding:3px 5px;vertical-align:top;color:{"var(--ink)" if s else "var(--mut)"}">{dot}{txt or ("" if s else "—")}</td>')
        vc, vt = VER.get(t.get("veredito", ""), ("var(--axis)", t.get("veredito", "")))
        tr.append(f'<tr><td class="tk" style="white-space:nowrap;padding:3px 6px;vertical-align:top;font-size:11.5px"><b>{t["tema"]}</b><br>{badge(vt, vc)}</td>{"".join(cells)}'
                  f'<td style="text-align:left;white-space:normal;font-size:10.6px;line-height:1.22;padding:3px 6px;vertical-align:top;color:var(--mut)">{t.get("nota", "")}</td></tr>')
    cab = "".join(f'<th style="text-align:left;padding:3px 5px">{c}</th>' for c in casas)
    tab = (f'<table class="compact" style="table-layout:fixed;width:100%"><colgroup><col style="width:11%">{"".join("<col style=\"width:11%\">" for _ in casas)}<col></colgroup>'
           f'<thead><tr><th style="text-align:left;padding:3px 6px">Tema</th>{cab}<th style="text-align:left;padding:3px 6px">Leitura</th></tr></thead><tbody>{"".join(tr)}</tbody></table>')
    leg = " · ".join(f'<span style="display:inline-block;width:9px;height:9px;border-radius:50%;background:{c};vertical-align:-1px;margin-right:3px"></span>{l}' for c, l in COR.values())
    n_c = sum(1 for t in temas if t.get("veredito") in ("consenso", "maioria"))
    n_d = sum(1 for t in temas if t.get("veredito") in ("dividido", "discordância"))
    li = lambda xs: "".join(f"<li>{x}</li>" for x in xs)
    baixo = (f'<div class="grid2" style="margin-top:8px"><div><h2 style="font-size:13px;margin:0 0 4px;color:var(--up)">Onde concordam ({n_c} temas)</h2>'
             f'<ul class="note" style="font-size:11.6px;line-height:1.32;padding-left:16px;margin:0">{li(K.get("consensos", []))}</ul></div>'
             f'<div><h2 style="font-size:13px;margin:0 0 4px;color:var(--dn)">Onde discordam ({n_d} temas)</h2>'
             f'<ul class="note" style="font-size:11.6px;line-height:1.32;padding-left:16px;margin:0">{li(K.get("discordancias", []))}</ul></div></div>'
             f'<p class="note" style="font-size:11px;margin:6px 0 0;color:var(--mut)">{K.get("equities", "")}</p>')
    corpo = f'<div style="font-size:10.5px;color:var(--mut);margin-bottom:4px">{leg}</div>{tab}{baixo}'
    return slide("Opinião qualificada", "cartas-consenso", "Consenso e discordância entre as casas", corpo,
                 f'O que as cartas mais recentes dizem sobre os mesmos temas, lado a lado. {K.get("ref", "")}.',
                 f'Montado a partir das fichas em cartas/*.json (última atualização {K.get("data", "—")}). Sinal e nota são a posição ou a visão declarada na última carta; vazio = a carta não trata do tema.')


def svg_perf_periodos(cid: str, fundo: list[list], cdi: list[list], periodos: list[dict], W=1080, H=300) -> str:
    """Retorno acumulado diário do fundo (linha colorida pelo período/carta) e do CDI (cinza), faixas de fundo por período.
    fundo = [[data, cota]], cdi = [[data, % a.d.]] (SGS 12). Escreve dentro de cada faixa o retorno do fundo e do CDI no período."""
    ML, MR, MT, MB = 50, 16, 40, 26
    if len(fundo) < 2:
        return '<div class="empty small">Cota diária do fundo ausente: rode <code>python coletar.py diario</code>.</div>'
    c0 = fundo[0][1]
    f_pts = [[d, (v / c0 - 1) * 100] for d, v in fundo]
    acc, c_pts = 1.0, []
    cdi_d = {d: v for d, v in cdi}
    for d, _ in fundo:
        acc *= 1 + cdi_d.get(d, 0) / 100
        c_pts.append([d, (acc - 1) * 100])
    c_idx = {d: v for d, v in c_pts}
    f_idx = {d: v for d, v in f_pts}
    d0, d1 = datetime.fromisoformat(f_pts[0][0]).toordinal(), datetime.fromisoformat(f_pts[-1][0]).toordinal()
    span = max(d1 - d0, 30)
    ys = [p[1] for p in f_pts] + [p[1] for p in c_pts]
    lo, hi = min(ys + [0]), max(ys)
    pad = (hi - lo) * 0.06
    lo, hi = lo - pad, hi + pad
    X = lambda o: ML + (o - d0) / span * (W - ML - MR)
    Y = lambda v: MT + (hi - v) / (hi - lo) * (H - MT - MB)
    out = []
    # faixas por período, com rótulo e retorno do fundo × CDI no período
    for p in periodos:
        a = max(datetime.fromisoformat(p["ini"]).toordinal(), d0)
        b = min(datetime.fromisoformat(p["fim"]).toordinal(), d1)
        if b <= a:
            continue
        cor = p.get("cor", "var(--mut)")
        out.append(f'<rect x="{X(a):.1f}" y="{MT}" width="{X(b) - X(a):.1f}" height="{H - MT - MB}" style="fill:{cor};opacity:.10"/>')
        out.append(f'<line x1="{X(a):.1f}" x2="{X(a):.1f}" y1="{MT}" y2="{H - MB}" style="stroke:{cor};stroke-width:1;opacity:.5"/>')
        # retorno no período: cota do último dia anterior ao início (ou primeiro dia) até o fim
        dias = [q[0] for q in f_pts if p["ini"] <= q[0] <= p["fim"]]
        if dias:
            ant = [q[0] for q in f_pts if q[0] < p["ini"]]
            base = ant[-1] if ant else dias[0]
            rf = (1 + f_idx[dias[-1]] / 100) / (1 + f_idx[base] / 100) - 1
            rc = (1 + c_idx[dias[-1]] / 100) / (1 + c_idx[base] / 100) - 1
            xm = (X(a) + X(b)) / 2
            out.append(f'<text x="{xm:.1f}" y="{MT - 24}" text-anchor="middle" style="fill:{cor};font-size:11.5px;font-weight:600">{p["rotulo"]}</text>'
                       f'<text class="tick" x="{xm:.1f}" y="{MT - 10}" text-anchor="middle">{num(rf * 100, 1, "+" if rf > 0 else "", "%")} · CDI {num(rc * 100, 1, suf="%")}</text>')
    for t in ticks(lo, hi, 4):
        if lo <= t <= hi:
            out.append(f'<line class="grid" x1="{ML}" x2="{W - MR}" y1="{Y(t):.1f}" y2="{Y(t):.1f}"/>'
                       f'<text class="tick" x="{ML - 6}" y="{Y(t) + 4:.1f}" text-anchor="end">{num(t, 0, suf="%")}</text>')
    out += _xticks(d0, d1, X, H - 8, W - ML - MR)
    # CDI: linha cinza única
    out.append('<path class="line" style="stroke:var(--axis);stroke-width:1.8" d="%s"/>' % " ".join(f"{'M' if i == 0 else 'L'}{X(datetime.fromisoformat(d).toordinal()):.1f},{Y(v):.1f}" for i, (d, v) in enumerate(c_pts)))
    # fundo: um segmento por período, na cor do período (o ponto anterior ao início liga os segmentos)
    for p in periodos:
        seg = [q for q in f_pts if p["ini"] <= q[0] <= p["fim"]]
        if not seg:
            continue
        ant = [q for q in f_pts if q[0] < p["ini"]]
        if ant:
            seg = [ant[-1]] + seg
        out.append('<path class="line" style="stroke:%s;stroke-width:2.2" d="%s"/>' % (p.get("cor", "var(--s1)"), " ".join(f"{'M' if i == 0 else 'L'}{X(datetime.fromisoformat(d).toordinal()):.1f},{Y(v):.1f}" for i, (d, v) in enumerate(seg))))
    xf, yf, yc = X(d1), Y(f_pts[-1][1]), Y(c_pts[-1][1])
    out.append(f'<circle class="dot" cx="{xf:.1f}" cy="{yf:.1f}" r="4" style="fill:var(--ink)"/><text class="endlab" x="{xf - 7:.1f}" y="{yf - 8:.1f}" text-anchor="end">fundo {num(f_pts[-1][1], 1, "+", "%")}</text>'
               f'<text class="endlab" x="{xf - 7:.1f}" y="{yc + 15:.1f}" text-anchor="end">CDI {num(c_pts[-1][1], 1, "+", "%")}</text>')
    return f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="Retorno acumulado do fundo e do CDI por período de carta">{"".join(out)}</svg>'


def slide_performance_cartas(C: dict, stem: str, sgs: dict) -> tuple[str, str] | None:
    """Performance diária do fundo (cota CVM) × CDI, pintada pela carta que explica cada período + tabela cenário/resultado."""
    per = C.get("periodos_cartas") or []
    if not per or not C.get("cnpj"):
        return None
    from fontes import cvm_inf_diario
    f = cvm_inf_diario.CACHE / f"{cvm_inf_diario._limpo(C['cnpj'])}.json"
    fundo = [[d, v] for d, v, *_ in json.loads(f.read_text(encoding="utf-8")).get("serie", [])] if f.exists() else []
    cdi = sgs.get("12", {}).get("serie") or []
    nome = C.get("fundo", stem)
    hoje = date.today().isoformat()
    per = [p for p in per if p["ini"] <= hoje]
    g = svg_perf_periodos(f"perf-{stem}", fundo, cdi, per, H=222)
    tr = []
    for p in per:
        cor = p.get("cor", "var(--mut)")
        a, b = p["ini"], p["fim"]
        fonte_cor = "var(--up)" if p.get("tipo") == "primária" else "var(--mut)"
        tr.append(f'<tr><td style="vertical-align:top;white-space:nowrap;padding:3px 6px;font-size:12px;line-height:1.25"><span style="display:inline-block;width:10px;height:10px;border-radius:3px;background:{cor};vertical-align:-1px;margin-right:6px"></span><b>{p["rotulo"]}</b><br>'
                  f'<small style="color:{fonte_cor};font-size:10.5px">{p.get("carta", "")}</small></td>'
                  f'<td style="text-align:left;white-space:normal;font-size:11.2px;line-height:1.25;vertical-align:top;padding:3px 6px">{p.get("cenario", "")}</td>'
                  f'<td style="text-align:left;white-space:normal;font-size:11.2px;line-height:1.25;vertical-align:top;padding:3px 6px">{p.get("resultado", "")}</td></tr>')
    tab = (f'<table class="compact" style="margin-top:6px"><thead><tr><th style="text-align:left;padding:3px 6px">Período · carta</th><th style="text-align:left;padding:3px 6px">Cenário que a carta descreve</th>'
           f'<th style="text-align:left;padding:3px 6px">O que explicou o resultado</th></tr></thead><tbody>{"".join(tr)}</tbody></table>')
    corpo = f'<div class="panel" style="padding:10px 14px 4px">{g}</div>{tab}'
    return slide("Opinião qualificada", f"carta-{stem}-performance", f"{nome} · performance explicada pelas cartas", corpo,
                 "Retorno acumulado desde o início; fundo colorido pela carta de cada trimestre, CDI em cinza.",
                 "Cota diária: CVM, informe diário (dados abertos), CNPJ do FICFI. CDI: BCB/SGS 12, capitalizado dia a dia. Cartas: LinkedIn do gestor; retrospectiva do primeiro ano vem da carta de 1 ano; períodos em cinza não têm carta.")


def slide_cartas_trimestrais(C: dict, stem: str) -> tuple[str, str] | None:
    """Cartas trimestrais do gestor (lidas na íntegra): uma coluna por carta, da mais recente para a mais antiga."""
    cartas = C.get("cartas_trimestrais") or []
    if not cartas:
        return None
    nome = C.get("fundo", stem)
    cols = []
    for c in cartas[:3]:
        d = c.get("data", "")
        cab = f'<div class="kicker" style="margin-bottom:2px">{c.get("ref", "")} · {d[8:]}/{d[5:7]}/{d[2:4]} · publicada {c.get("publicada", "")}</div>'
        tit = f'<h2 style="font-size:13.5px;margin:0 0 6px;line-height:1.3">{c.get("titulo", "")}</h2>'
        pts = "".join(f"<li>{p}</li>" for p in c.get("pontos", []))
        cols.append(f'<div style="border-left:2px solid var(--s1);padding-left:12px">{cab}{tit}<ul class="note" style="font-size:12.2px;line-height:1.38;padding-left:16px;margin:0">{pts}</ul></div>')
    tese = C.get("cenario", {}).get("tese_longa") or []
    rodape = (f'<div style="margin-top:14px;padding-top:10px;border-top:1px solid var(--line)"><h2 style="font-size:13px;margin:0 0 4px">O que atravessa as cartas (tese de longo prazo)</h2>'
              f'<ul class="note" style="font-size:12px;line-height:1.35;padding-left:16px;margin:0;columns:2;column-gap:28px">{"".join(f"<li>{t}</li>" for t in tese)}</ul></div>') if tese else ""
    corpo = f'<div class="grid3" style="align-items:start">{"".join(cols)}</div>{rodape}'
    return slide("Opinião qualificada", f"carta-{stem}-trimestrais", f"{nome} · cartas trimestrais", corpo,
                 "As cartas de gestão, uma por trimestre, como o gestor as publica no LinkedIn. O número de Selic e IPCA muda de carta para carta; a tese, não.",
                 f"Cartas do gestor publicadas como documento no LinkedIn de Bruno Serra Fernandes; texto integral lido e resumido. {C.get('nota_fontes', '')}")


def _divida_rg(sgs: dict) -> list[dict]:
    """Série mensal da dinâmica da dívida a partir do SGS (todas em 12 meses):
    r   = juros nominais 12 m ÷ DBGG média dos 13 fins de mês (t−12 … t); juros = (NFSP nominal 5727 − primário 5793) × PIB 4382
    g   = PIB nominal 12 m (4382) ÷ o de 12 meses antes − 1
    primário efetivo = −5793 (NFSP: + é déficit); primário que estabiliza = d × (r − g) ÷ (1 + g), d = DBGG % PIB (13762).
    Juros do setor público consolidado (inclui o resultado de swaps do BC) sobre a dívida BRUTA do governo geral: aproximação
    do custo médio da dívida, não a taxa implícita oficial."""
    S = {c: {d[:7]: v for d, v in ((sgs.get(c) or {}).get("serie") or [])} for c in ("13761", "13762", "4382", "5727", "5793")}
    if not all(S.values()):
        return []
    def ant(m, k):
        t = int(m[:4]) * 12 + int(m[5:]) - 1 - k
        return f"{t // 12}-{t % 12 + 1:02d}"
    out = []
    for m in sorted(S["13762"]):
        try:
            pib, pib0 = S["4382"][m], S["4382"][ant(m, 12)]
            dmed = sum(S["13761"][ant(m, k)] for k in range(13)) / 13
            juros = (S["5727"][m] - S["5793"][m]) / 100 * pib
        except KeyError:
            continue
        r, g, d = juros / dmed * 100, (pib / pib0 - 1) * 100, S["13762"][m]
        out.append({"m": m, "r": r, "g": g, "rg": r - g, "prim": -S["5793"][m], "est": d * (r - g) / (100 + g), "d": d})
    return out


def slide_divida_rg(sgs: dict) -> tuple[str, str] | None:
    """Dinâmica da dívida: r (juro implícito) × g (PIB nominal), primário efetivo × primário que estabiliza a dívida, e a
    dívida bruta. Série completa (desde dez/2007, primeiro mês com 12 meses de DBGG na metodologia de 2008)."""
    D = _divida_rg(sgs)
    if len(D) < 24:
        return None
    S1, S2, S3, S4 = "var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)"
    pt = lambda k: [[f"{x['m']}-01", round(x[k], 2)] for x in D]
    g1 = svg_linhas("divida-rg", [("r · juro implícito", S2, pt("r")), ("g · PIB nominal", S1, pt("g")),
                                  ("primário efetivo", S3, pt("prim")), ("primário que estabiliza", S4, pt("est"), "stroke-dasharray:5 3")],
                    1, suf="%", W=640, H=330, refs=[("0", 0.0)], coluna=True, gap=70,
                    titulo="r × g (% a.a.) e resultado primário (% do PIB, 12 meses): efetivo × o que estabiliza a dívida")
    g2 = svg_linhas("divida-dbgg", [("Dívida bruta", "var(--ink)", pt("d"))], 1, suf="%", W=420, H=330, gap=70,
                    titulo="Dívida bruta do governo geral (% do PIB)")
    u = D[-1]; a12 = D[-13] if len(D) > 13 else D[0]
    mes = f"{u['m'][5:]}/{u['m'][2:4]}"
    falta = u["est"] - u["prim"]
    tiles = "".join(f'<div class="tile"><div class="l">{l}</div><div class="v">{v}</div><div class="d">{s}</div></div>' for l, v, s in (
        (f"r · juro implícito ({mes})", num(u["r"], 1, suf="%"), f"12 meses antes: {num(a12['r'], 1, suf='%')}"),
        ("g · PIB nominal", num(u["g"], 1, suf="%"), f"12 meses antes: {num(a12['g'], 1, suf='%')}"),
        ("r − g", num(u["rg"], 1, "+" if u["rg"] > 0 else "", " p.p."), "positivo: a dívida cresce sozinha sem primário"),
        ("Primário efetivo", num(u["prim"], 1, "+" if u["prim"] > 0 else "", "% PIB"), "12 meses, setor público consolidado"),
        ("Primário que estabiliza", num(u["est"], 1, "+" if u["est"] > 0 else "", "% PIB"), f"falta {num(falta, 1, suf=' p.p.')} do PIB" if falta > 0 else "efetivo já estabiliza"),
        ("Dívida bruta", num(u["d"], 1, suf="% PIB"), f"{num(u['d'] - a12['d'], 1, '+' if u['d'] > a12['d'] else '', ' p.p.')} em 12 meses")))
    leg = (f'<div class="legend"><span><i style="background:{S2}"></i>r · juro implícito</span><span><i style="background:{S1}"></i>g · PIB nominal</span>'
           f'<span><i style="background:{S3}"></i>primário efetivo</span><span><i style="background:{S4}"></i>primário que estabiliza (tracejado)</span></div>')
    corpo = (f'<div class="tiles strip" style="grid-template-columns:repeat(6,1fr);margin-bottom:10px">{tiles}</div>{leg}'
             f'<div class="grid2" style="grid-template-columns:1.5fr 1fr;align-items:start"><div>{g1}</div><div>{g2}</div></div>')
    return slide("Macro", "divida-rg", "Dinâmica da dívida · r − g", corpo,
                 "Com o juro médio da dívida (r) acima do crescimento nominal do PIB (g), a dívida sobe sozinha; o primário que a estabiliza é d × (r − g)/(1 + g). A distância entre a linha tracejada e o primário efetivo é o esforço fiscal que falta.",
                 "BCB SGS: 13761/13762 (dívida bruta do governo geral, R$ e % do PIB, metodologia 2008), 4382 (PIB 12 meses, R$ correntes), 5727 e 5793 (NFSP nominal e primário "
                 "do setor público consolidado, 12 meses, % do PIB). r = (NFSP nominal − primário) × PIB ÷ dívida bruta média de 12 meses: juros do setor público consolidado "
                 "(inclui swaps do BC) sobre a dívida bruta, aproximação do custo médio, não a taxa implícita oficial. Série desde dez/2007.")


def _divida_pib(sgs: dict) -> list[dict]:
    """Série mensal da alavancagem pública: PIB nominal de 12 meses (4382), dívida bruta do governo geral (13761/13762) e
    líquida do setor público (4478/4513), em R$ e % do PIB, com o crescimento nominal de 12 meses de cada uma."""
    S = {c: {d[:7]: v for d, v in ((sgs.get(c) or {}).get("serie") or [])} for c in ("13761", "13762", "4478", "4513", "4382")}
    if not all(S.values()):
        return []
    ant = lambda m: f"{int(m[:4]) - 1}{m[4:]}"
    out = []
    for m in sorted(S["13762"]):
        a = ant(m)
        if not all(m in S[c] and a in S[c] for c in S):
            continue
        cres = lambda c: (S[c][m] / S[c][a] - 1) * 100
        out.append({"m": m, "pib": S["4382"][m], "db": S["13761"][m], "dbp": S["13762"][m], "dl": S["4478"][m], "dlp": S["4513"][m],
                    "g_pib": cres("4382"), "g_db": cres("13761"), "g_dl": cres("4478"),
                    "d_dbp": S["13762"][m] - S["13762"][a], "d_dlp": S["4513"][m] - S["4513"][a]})
    return out


def slide_divida_pib(sgs: dict) -> tuple[str, str] | None:
    """Alavancagem pública: a dívida (bruta e líquida) contra o PIB nominal, em crescimento de 12 meses e em R$, e a tabela
    trimestral desde 2015 (fim de trimestre; PIB real acumulado em 4 trimestres do IBGE)."""
    D = _divida_pib(sgs)
    if len(D) < 24:
        return None
    from fontes import ibge
    real = {d[:7]: v for d, v in ((ibge.ler().get("taxas") or {}).get("4t", {}).get("pib") or [])}
    S1, S2, S3 = "var(--s1)", "var(--s2)", "var(--s3)"
    pt = lambda k, f=1.0: [[f"{x['m']}-01", round(x[k] * f, 2)] for x in D]
    g1 = svg_linhas("divpib-cres", [("dívida bruta (R$)", S2, pt("g_db")), ("dívida líquida (R$)", S3, pt("g_dl")), ("PIB nominal", S1, pt("g_pib"))],
                    1, suf="%", W=640, H=240, refs=[("", 0.0)], coluna=True, gap=70,
                    titulo="Crescimento nominal em 12 meses (%): dívida × PIB")
    g2 = svg_linhas("divpib-nivel", [("PIB 12 meses", S1, pt("pib", 1e-3)), ("dívida bruta", S2, pt("db", 1e-3)), ("dívida líquida", S3, pt("dl", 1e-3))],
                    0, W=420, H=240, coluna=True, gap=70, titulo="Em R$ bilhões correntes")   # R$ bi como a tabela: "R$ … tri" não cabia na margem
    u = D[-1]
    mes = f"{u['m'][5:]}/{u['m'][2:4]}"
    sg = lambda v, dec=1, suf="%": num(v, dec, "+" if v > 0 else "", suf)
    dif = u["g_db"] - u["g_pib"]
    tiles = "".join(f'<div class="tile"><div class="l">{l}</div><div class="v">{v}</div><div class="d">{s}</div></div>' for l, v, s in (
        (f"Dívida bruta ({mes})", num(u["db"] / 1e6, 2, "R$ ", " tri"), f"{sg(u['g_db'])} em 12 meses"),
        ("PIB nominal 12 meses", num(u["pib"] / 1e6, 2, "R$ ", " tri"), f"{sg(u['g_pib'])} em 12 meses"),
        ("Dívida − PIB", sg(dif, 1, " p.p."), "dívida bruta a/a − PIB a/a"),
        ("Dívida bruta ÷ PIB", num(u["dbp"], 1, suf="%"), f"{sg(u['d_dbp'], 1, ' p.p.')} em 12 meses"),
        ("Dívida líquida", num(u["dl"] / 1e6, 2, "R$ ", " tri"), f"{sg(u['g_dl'])} em 12 meses"),
        ("Dívida líquida ÷ PIB", num(u["dlp"], 1, suf="%"), f"{sg(u['d_dlp'], 1, ' p.p.')} em 12 meses")))
    leg = (f'<div class="legend"><span><i style="background:{S2}"></i>dívida bruta (DBGG)</span><span><i style="background:{S3}"></i>dívida líquida (DLSP)</span>'
           f'<span><i style="background:{S1}"></i>PIB nominal 12 meses</span></div>')
    cel = lambda v, dec=1, suf="%": f'<td class="{dlt_cls(v)}">{sg(v, dec, suf)}</td>' if v is not None else "<td>—</td>"
    neu = lambda v, dec=1, suf="%": f"<td>{sg(v, dec, suf)}</td>"                                  # dívida em R$: sem cor
    inv = lambda v: f'<td class="{dlt_cls(-v)}">{sg(v, 1, "")}</td>'                                # alavancagem subiu = vermelho
    th = 'style="position:sticky;top:0;background:var(--bg)"'
    linhas = []
    for x in reversed(D):
        if x["m"][5:] not in ("03", "06", "09", "12") or x["m"] < "2015":
            continue
        r = real.get(x["m"])
        linhas.append(f'<tr><td class="tk">{int(x["m"][5:]) // 3}T{x["m"][2:4]}</td><td>{num(x["pib"] / 1e3, 0)}</td>{cel(x["g_pib"])}{cel(r)}'
                      f'<td>{num(x["db"] / 1e3, 0)}</td>{neu(x["g_db"])}<td><b>{num(x["dbp"], 1, suf="%")}</b></td>{inv(x["d_dbp"])}'
                      f'<td>{num(x["dl"] / 1e3, 0)}</td>{neu(x["g_dl"])}<td><b>{num(x["dlp"], 1, suf="%")}</b></td>{inv(x["d_dlp"])}</tr>')
    cab = ["Tri", "PIB 12m (R$ bi)", "PIB nominal a/a", "PIB real 4 tri", "Bruta (R$ bi)", "a/a", "Bruta ÷ PIB", "Δ 12m p.p.",
           "Líquida (R$ bi)", "a/a", "Líquida ÷ PIB", "Δ 12m p.p."]
    tab = (f'<div style="max-height:188px;overflow-y:auto"><table class="mini" style="width:100%"><thead><tr>{"".join(f"<th {th}>{c}</th>" for c in cab)}</tr></thead>'
           f'<tbody>{"".join(linhas)}</tbody></table></div>')
    corpo = (f'<div class="tiles strip" style="grid-template-columns:repeat(6,1fr);margin-bottom:10px">{tiles}</div>{leg}'
             f'<div class="grid2" style="grid-template-columns:1.5fr 1fr;align-items:start"><div>{g1}</div><div>{g2}</div></div>'
             f'<div class="grid2" style="grid-template-columns:1fr;margin-top:10px"><div>{tab}</div></div>')
    return slide("Macro", "divida-pib", "Alavancagem pública · dívida × PIB", corpo,
                 "A razão dívida/PIB é a corrida entre o numerador e o denominador: quando a dívida em R$ cresce mais rápido que o PIB nominal, a alavancagem sobe. "
                 "Em 2021–22 a inflação inflou o PIB e derrubou a razão; agora a dívida cresce o dobro do PIB.",
                 "BCB SGS 13761/13762 (dívida bruta do governo geral, R$ e % do PIB, metodologia 2008), 4478/4513 (dívida líquida do setor público, R$ e % do PIB) e "
                 "4382 (PIB de 12 meses a preços correntes, a mesma base dos percentuais; o último mês é estimativa do BCB até o IBGE divulgar o trimestre). "
                 "PIB real: IBGE, SIDRA 5932, acumulado em 4 trimestres. Tabela: fim de trimestre desde 2015, mais recente no topo; Δ 12m em vermelho = alavancagem subiu.")


CN_OFERTA = ["agro", "industria", "transformacao", "extrativa", "construcao", "servicos"]
CN_DEMANDA = ["familias", "governo", "fbcf", "exportacao", "importacao"]


def slides_contas_nacionais(M: dict) -> list[tuple[str, str]]:
    """Contas Nacionais Trimestrais do IBGE (data/contas_nacionais.json, coletar --janela mensal), série completa desde 1996:
    PIB (crescimento e nível), componentes da oferta e da demanda, investimento, poupança e financiamento externo."""
    from fontes import ibge
    D = ibge.ler()
    T = D.get("taxas") or {}
    if not T.get("4t", {}).get("pib"):
        return []
    S1, S2, S3, S4 = "var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)"
    I, R, tq = ibge.indicadores(D), D["rotulos"], ibge.tri(D["ultimo"])
    pt = lambda pts, dec=2: [[d, round(v, dec), ibge.tri(d)] for d, v in pts]
    ult = lambda k, var: (T.get(var, {}).get(k) or [[None, None]])[-1][1]
    ant = lambda k, var, n=1: (T.get(var, {}).get(k) or [])[-1 - n][1] if len(T.get(var, {}).get(k) or []) > n else None
    sinal = lambda v, dec=1, suf="%": num(v, dec, "+" if v and v > 0 else "", suf) if v is not None else "—"
    ano_fech = [p for p in T["ano"]["pib"] if p[0][5:7] == "12"]
    fp = (M.get("focus_todos") or {}).get("PIB Total") or {}
    a0 = str(M["anos"][0])
    foc = [((fp.get(a) or [[None, None]])[-1]) for a in (a0, str(int(a0) + 1))]
    inv, poup, fin = I.get("inv_4t") or [], I.get("poup_4t") or [], I.get("fin_4t") or []
    tiles = "".join(f'<div class="tile"><div class="l">{l}</div><div class="v">{v}</div><div class="d">{s}</div></div>' for l, v, s in (
        (f"PIB · t/t−1 dessaz. ({tq})", sinal(ult("pib", "tt")), f"trimestre anterior: {sinal(ant('pib', 'tt'))}"),
        (f"PIB · contra o {tq[:2]}{int(tq[2:]) - 1:02d}", sinal(ult("pib", "aa")), f"trimestre anterior: {sinal(ant('pib', 'aa'))}"),
        ("PIB · 4 trimestres", sinal(ult("pib", "4t")), f"{ano_fech[-1][0][:4]}: {sinal(ano_fech[-1][1])}" if ano_fech else ""),
        ("Taxa de investimento", num(inv[-1][1], 1, suf="% PIB") if inv else "—",
         f"FBCF, 4 trimestres; no&nbsp;trimestre:&nbsp;{num(I['inv_tri'][-1][1], 1, suf='%')}" if inv else ""),
        ("Poupança bruta", num(poup[-1][1], 1, suf="% PIB") if poup else "—",
         f"necessidade de financiamento externo:&nbsp;{num(-fin[-1][1], 1, suf='%&nbsp;PIB')}" if fin and fin[-1][1] < 0 else ""),
        (f"Focus PIB {a0} · {int(a0) + 1}", " · ".join(num(f[1], 1, suf="%") if f[1] is not None else "—" for f in foc),
         f"mediana de {foc[0][0][8:]}/{foc[0][0][5:7]}" if foc[0][0] else "")))
    g_pib = svg_linhas("cn-pib", [("acumulado em 4 trimestres", "var(--ink)", pt(T["4t"]["pib"])),
                                  ("contra o mesmo trimestre do ano anterior", S1, pt(T["aa"]["pib"]))],
                       1, suf="%", W=640, H=300, refs=[("", 0.0)], gap=120, coluna=True, extras=["trimestre"],
                       titulo="PIB: crescimento em volume (%)")
    nivel = (D.get("nivel_sa") or {}).get("pib") or []
    g_niv = svg_linhas("cn-nivel", [("PIB dessazonalizado", "var(--ink)", pt(nivel, 1))], 1, W=420, H=300, gap=120,
                       extras=["trimestre"], titulo="PIB em nível (índice de volume dessazonalizado, média 1995 = 100)")
    leg = (f'<div class="legend"><span><i style="background:var(--ink)"></i>acumulado em 4 trimestres</span>'
           f'<span><i style="background:{S1}"></i>contra o mesmo trimestre do ano anterior</span></div>')
    # tabela: todas as aberturas, último trimestre e o anterior
    def linha_tab(k, recuo=False):
        part = (I.get(f"part_{k}") or [[None, None]])[-1][1]
        cel = lambda v: f'<td class="{dlt_cls(v)}">{sinal(v)}</td>' if v is not None else "<td>—</td>"
        nome = ("&nbsp;&nbsp;&nbsp;" if recuo else "") + R.get(k, k)
        return (f'<tr><td class="tk"{" style=font-weight:400" if recuo else ""}>{nome}</td>{cel(ult(k, "tt"))}{cel(ant(k, "tt"))}{cel(ult(k, "aa"))}'
                f'{cel(ult(k, "4t"))}{cel(ult(k, "ano"))}<td>{num(part, 1, suf="%") if part is not None else ""}</td></tr>')
    sec = lambda t: f'<tr><td colspan="7" style="font-weight:700;padding-top:5px">{t}</td></tr>'
    tq_ant = ibge.tri(T["tt"]["pib"][-2][0])
    tab = (f'<table class="mini"><thead><tr><th></th><th>t/t−1 {tq}</th><th>t/t−1 {tq_ant}</th><th>contra {tq[:2]}{int(tq[2:]) - 1:02d}</th>'
           f'<th>4 trimestres</th><th>no ano</th><th>% do PIB</th></tr></thead><tbody>{linha_tab("pib")}'
           + sec("Oferta") + "".join(linha_tab(k, k in ("transformacao", "extrativa", "construcao")) for k in CN_OFERTA)
           + sec("Demanda") + "".join(linha_tab(k) for k in CN_DEMANDA) + "</tbody></table>")
    out = [slide("Macro", "contas-pib", f"Contas nacionais · PIB até o {tq}",
                 f'<div class="tiles strip" style="grid-template-columns:repeat(6,1fr);margin-bottom:10px">{tiles}</div>{leg}'
                 f'<div class="grid2" style="grid-template-columns:1.5fr 1fr;align-items:start"><div>{g_pib}</div><div>{g_niv}</div></div>',
                 "O realizado do IBGE desde 1996, que o Focus projeta: crescimento acumulado em 4 trimestres e contra o mesmo trimestre do ano anterior, e o nível do PIB dessazonalizado.",
                 "IBGE, Contas Nacionais Trimestrais (SIDRA 5932: taxas de variação do volume; 1621: índice dessazonalizado, média 1995 = 100). Focus: BCB, PIB Total, mediana.")]
    # componentes: um gráfico por componente (acumulado em 4 trimestres), mesma escala de leitura
    pal = {"familias": S1, "governo": S2, "fbcf": S3, "exportacao": S4, "importacao": "var(--axis)", "agro": S3, "industria": S2, "servicos": S1}
    gs = [svg_linhas(f"cn-{k}", [(R[k], pal[k], pt(T["4t"][k]))], 1, suf="%", W=260, H=144, refs=[("", 0.0)], gap=120, coluna=True,
                     extras=["trimestre"], titulo=f"{R[k]} · 4 trimestres (%)") for k in CN_DEMANDA + ["agro", "industria", "servicos"] if T["4t"].get(k)]
    out.append(slide("Macro", "contas-comp", "Contas nacionais · oferta e demanda",
                     f'<div class="grid2" style="grid-template-columns:repeat(4,1fr);gap:12px">{"".join(f"<div>{g}</div>" for g in gs)}</div>'
                     f'<div class="grid2" style="grid-template-columns:1fr;margin-top:12px"><div>{tab}</div></div>',
                     f"Cada componente no seu gráfico (crescimento em volume acumulado em 4 trimestres) e a tabela com todas as aberturas no {tq}.",
                     "IBGE, SIDRA 5932 (t/t−1 com ajuste sazonal; contra o mesmo trimestre do ano anterior; acumulado em 4 trimestres e no ano) e 1846 "
                     "(valores correntes: % do PIB = soma de 4 trimestres do componente ÷ PIB dos mesmos 4 trimestres; importação entra com sinal negativo no PIB)."))
    # investimento, poupança e financiamento externo (% do PIB): trimestre (fino) + 4 trimestres
    def par(nome, tri_, t4, cor, cid, tit, zero=False):
        series = [(f"{nome} · 4 trimestres", cor, pt(t4))] + ([(f"{nome} · trimestre", "var(--axis)", pt(tri_), "stroke-width:1")] if tri_ else [])
        return svg_linhas(cid, series, 1, suf="%", W=360, H=260, gap=120, refs=[("", 0.0)] if zero else None, coluna=True,
                          extras=["trimestre"], titulo=tit)
    g3 = [par("investimento", I.get("inv_tri"), inv, S3, "cn-inv", "Taxa de investimento: FBCF ÷ PIB (%)"),
          par("poupança", I.get("poup_tri"), poup, S1, "cn-poup", "Poupança bruta ÷ PIB (%)"),
          par("financiamento", None, fin, S2, "cn-fin", "Financiamento externo ÷ PIB, 4 trimestres (%)", zero=True)]
    partes = [(k, I.get(f"part_{k}")) for k in ("familias", "governo", "fbcf", "exportacao", "importacao")]
    anos_tab = sorted({d[:4] for d, _ in (partes[0][1] or []) if d[5:7] == "12"})[-8:]
    def p_ano(s, a):
        v = dict(s or {}).get(f"{a}-12-01")
        return f"<td>{num(v, 1, suf='%')}</td>" if v is not None else "<td>—</td>"
    tab_p = (f'<table class="mini"><thead><tr><th>% do PIB (ano)</th>{"".join(f"<th>{a}</th>" for a in anos_tab)}<th>4 tri até {tq}</th></tr></thead><tbody>'
             + "".join(f'<tr><td class="tk">{R[k]}</td>{"".join(p_ano(s, a) for a in anos_tab)}<td><b>{num(s[-1][1], 1, suf="%")}</b></td></tr>' for k, s in partes if s))
    for nome, s in (("Poupança bruta", poup), ("Financiamento externo", fin)):
        if s:
            tab_p += f'<tr><td class="tk">{nome}</td>{"".join(p_ano(s, a) for a in anos_tab)}<td><b>{num(s[-1][1], 1, suf="%")}</b></td></tr>'
    tab_p += "</tbody></table>"
    out.append(slide("Macro", "contas-inv", "Contas nacionais · investimento e poupança",
                     f'<div class="grid3">{"".join(f"<div>{g}</div>" for g in g3)}</div><div class="grid2" style="grid-template-columns:1fr;margin-top:12px"><div>{tab_p}</div></div>',
                     "Quanto o país investe e quanto poupa, em % do PIB. A diferença é a necessidade de financiamento externo (o déficit em conta corrente das contas nacionais).",
                     "IBGE, SIDRA 1846 (valores correntes) e 2072 (contas econômicas trimestrais: poupança bruta, capacidade/necessidade de financiamento). "
                     "Linha cheia = soma de 4 trimestres ÷ PIB dos mesmos 4 trimestres; linha fina = o trimestre (tem sazonalidade). Série desde 1996 (contas econômicas desde 2000)."))
    return out


def slides_ciclos(M: dict, sgs: dict) -> list[tuple[str, str]]:
    """Ciclos do PIB: por que 2014–16 foi tão fundo e o que é diferente agora. Faixas = recessões do CODACE/FGV.
    Fontes: IBGE (contas nacionais, PNAD), FUNCEX via Ipeadata (termos de troca) e BCB SGS."""
    import math
    from fontes import ibge, ciclos
    D, C = ibge.ler(), ciclos.ler()
    T = D.get("taxas") or {}
    if not T.get("4t", {}).get("pib"):
        return []
    I = ibge.indicadores(D)
    rec = ciclos.recessoes()
    S1, S2, S3, S4 = "var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)"
    ser = lambda cod: (sgs.get(str(cod)) or {}).get("serie") or []
    pib4 = T["4t"]["pib"]
    nivel = (D.get("nivel_sa") or {}).get("pib") or []
    inv = I.get("inv_4t") or []
    tt = C.get("termos_troca") or []
    tt12 = [[tt[i][0], sum(v for _, v in tt[i - 11:i + 1]) / 12] for i in range(11, len(tt))]
    ipca12 = ser(13522)
    mon12 = _acum12(ser(4449))
    ip = {d: v for d, v in ipca12}
    se = ser(4189)
    jr = []                                                     # juro real ex-post: Selic efetiva acumulada em 12 meses ÷ IPCA 12 meses
    for i in range(11, len(se)):
        d = se[i][0]
        if d in ip:
            f = math.prod((1 + v / 100) ** (1 / 12) for _, v in se[i - 11:i + 1])
            jr.append([d, (f / (1 + ip[d] / 100) - 1) * 100])
    prim = [[d, -v] for d, v in ser(5793)]                      # + = superávit
    dbgg, des, dsr, endv = ser(13762), C.get("desemprego") or [], ser(29034), ser(29037)

    def g(cid, nome, cor, pts, tit, dec=1, suf="%", W=470, H=215, zero=False, extra=None, gap=45):
        series = [(nome, cor, [[d, round(v, 2)] for d, v in pts])] + (extra or [])
        return svg_linhas(cid, series, dec, suf=suf, W=W, H=H, refs=[("", 0.0)] if zero else None, titulo=tit, periodos=rec, gap=gap, coluna=True)

    leg = ('<div class="legend"><span><i style="background:var(--mut);opacity:.35"></i>recessões datadas pelo CODACE/FGV '
           '(do trimestre seguinte ao pico até o vale)</span></div>')
    g1 = [g("cic-nivel", "PIB dessazonalizado", "var(--ink)", nivel, "PIB em nível (índice de volume dessaz., média 1995 = 100)", suf="", gap=120),
          g("cic-inv", "FBCF ÷ PIB", S3, inv, "Taxa de investimento: FBCF ÷ PIB, 4 trimestres (%)", gap=120),
          g("cic-tt", "termos de troca", S1, tt12, "Termos de troca (FUNCEX, média de 12 meses, 2018 = 100)", suf=""),
          g("cic-ipca", "IPCA 12 meses", S2, ipca12, "IPCA e preços monitorados, 12 meses (%)",
            extra=[("monitorados 12 meses", S4, [[d, round(v, 2)] for d, v in mon12])])]
    leg_ipca = (f'<div class="legend" style="margin-top:2px"><span><i style="background:{S2}"></i>IPCA 12 meses</span>'
                f'<span><i style="background:{S4}"></i>preços monitorados 12 meses (energia, combustíveis, transporte, planos de saúde)</span></div>')
    out = [slide("Macro", "ciclos-como-foi", "Ciclos do PIB · por que 2014–16 foi tão fundo",
                 f'{leg}<div class="grid2">{"".join(f"<div>{x}</div>" for x in g1)}</div>{leg_ipca}',
                 "A recessão de 2014–16 somou choques: o investimento chegou a 21% do PIB e desabou (−31% do pico ao fundo), os termos de troca "
                 "caíram desde 2011 e os preços monitorados represados em 2012–13 explodiram em 2015, com o IPCA a 10,7% comendo a renda. O PIB caiu 8,1% "
                 "e só voltou ao nível do 1T14 no 1T22.",
                 "IBGE, Contas Nacionais Trimestrais (SIDRA 1621 e 1846); FUNCEX via Ipeadata (FUNCEX12_TTR12); BCB SGS 13522 e 4449 "
                 "(monitorados acumulados em 12 meses). Recessões: Comitê de Datação de Ciclos Econômicos (CODACE/FGV).")]
    g2 = [g("cic-jr", "juro real 12 meses", S2, jr, "Juro real ex-post: Selic 12 m ÷ IPCA 12 m (%)", W=330, H=215, zero=True),
          g("cic-prim", "primário 12 meses", S1, prim, "Resultado primário, 12 meses (% PIB, + = superávit)", dec=2, W=330, H=215, zero=True),
          g("cic-dbgg", "dívida bruta", S1, dbgg, "Dívida bruta do governo geral (% PIB)", W=330, H=215),
          g("cic-des", "desocupação", S3, des, "Desemprego, PNAD Contínua (trimestre móvel, %)", W=330, H=215),
          g("cic-dsr", "comprometimento", S4, dsr, "Renda das famílias comprometida com dívida (%)", W=330, H=215),
          g("cic-endiv", "endividamento", S4, endv, "Dívida das famílias ÷ renda de 12 meses (%)", W=330, H=215)]
    out.append(slide("Macro", "ciclos-agora", "Ciclos do PIB · o que é diferente agora",
                     f'{leg}<div class="grid3">{"".join(f"<div>{x}</div>" for x in g2)}</div>',
                     "Faltam hoje os choques de 2015: inflação de 4,6% (10,7% em 2015), termos de troca estáveis, desemprego perto da mínima da série. O freio é outro: "
                     "o juro real ex-post perto de 9,5%, o maior desde 2007, com dívida bruta acima de 80% do PIB e famílias no recorde de comprometimento "
                     "de renda e de endividamento. Em 2015 o juro real foi baixo porque a inflação o corroeu.",
                     "BCB SGS 4189 (Selic efetiva mensal anualizada, acumulada em 12 meses), 13522, 5793 (sinal invertido), 13762, 29034 (dessazonalizado) "
                     "e 29037; IBGE, PNAD Contínua (SIDRA 6381). Recessões: CODACE/FGV."))
    # placar: antes (dez/2013), fundo (dez/2015) e hoje, com a comparação hoje × 2015
    def em(pts, ym):
        v = [p[1] for p in pts if p[0][:7] <= ym]
        return v[-1] if v else None
    linhas = [("PIB, 4 trimestres (%)", pib4, 1, True), ("Investimento, FBCF ÷ PIB (%)", inv, 1, None),
              ("Termos de troca, média 12 meses", tt12, 1, True), ("IPCA 12 meses (%)", ipca12, 2, False),
              ("Monitorados 12 meses (%)", mon12, 1, False), ("Juro real ex-post 12 meses (%)", jr, 1, False),
              ("Primário 12 meses (% PIB, + = superávit)", prim, 2, True), ("Dívida bruta (% PIB)", dbgg, 1, False),
              ("Desemprego (%)", des, 1, False), ("Comprometimento de renda (%)", dsr, 1, False), ("Endividamento das famílias (%)", endv, 1, False)]
    tr = []
    for nome, pts, dec, alto in linhas:
        if not pts:
            continue
        a, f_, h = em(pts, "2013-12"), em(pts, "2015-12"), pts[-1][1]
        if alto is None or f_ is None:
            ver = '<td class="mut">—</td>'
        else:
            dif = (h - f_) * (1 if alto else -1)
            ver = f'<td class="{dlt_cls(dif)}">{"melhor" if dif > 0 else "pior"}</td>'
        dt = pts[-1][0]
        quando = ibge.tri(dt) if (pts is pib4 or pts is inv) else f"{dt[5:7]}/{dt[2:4]}"
        tr.append(f'<tr><td class="tk">{nome}</td><td>{num(a, dec)}</td><td>{num(f_, dec)}</td><td><b>{num(h, dec)}</b> '
                  f'<span class="mut">{quando}</span></td>{ver}</tr>')
    tab = (f'<table class="mini"><thead><tr><th></th><th>dez/2013 (antes)</th><th>dez/2015 (fundo)</th><th>hoje</th><th>hoje × 2015</th></tr></thead>'
           f'<tbody>{"".join(tr)}</tbody></table>')
    g_pib = g("cic-pib4", "PIB, 4 trimestres", "var(--ink)", pib4, "PIB: crescimento acumulado em 4 trimestres (%)", W=460, H=340, zero=True, gap=120)
    out.append(slide("Macro", "ciclos-placar", "Ciclos do PIB · 2013, 2015 e hoje",
                     f'{leg}<div class="grid2" style="grid-template-columns:1.1fr 1fr;align-items:stretch"><div>{tab}</div><div>{g_pib}</div></div>',
                     "Os mesmos indicadores antes da recessão, no fundo e hoje. Hoje está melhor que 2015 em quase tudo o que derrubou o PIB naquela época, "
                     "e pior no juro real, na dívida pública e no balanço das famílias: o risco agora é o fiscal virar choque de juro, câmbio e inflação.",
                     "Mesmas fontes dos dois slides anteriores. 'Hoje' = último dado de cada série (trimestre ou mês ao lado). "
                     "Investimento sem juízo de melhor/pior: investir muito não é ruim, mas em 2013 havia mais de onde cair."))
    return out


def slides_focus(M: dict, sgs: dict) -> list[tuple[str, str]]:
    """Slides com o Focus completo: painéis por grupo, dispersão, mensal, trimestral, 12/24m, Top 5."""
    S1, S2, MUT = "var(--s1)", "var(--s2)", "var(--axis)"
    T = M.get("focus_todos", {})
    if not T:
        return []
    anos = [str(a) for a in range(M["anos"][0], M["anos"][0] + 5)]
    data_focus = max((s[-1][0] for i in T.values() for s in i.values() if s), default="—")
    out = []

    def delta(serie, dias):
        if not serie:
            return None
        alvo = date.fromisoformat(serie[-1][0]).toordinal() - dias
        base = next((r[1] for r in reversed(serie) if date.fromisoformat(r[0]).toordinal() <= alvo), None)
        return serie[-1][1] - base if base is not None else None

    def dec_de(ind):
        return 2 if ind in ("Câmbio", "Selic") or ind.startswith("IPCA") or ind == "IGP-M" else 1

    # --- 3 painéis por grupo
    for grupo, inds in config.FOCUS_GRUPOS.items():
        tr = []
        for ind in inds:
            d = T.get(ind, {})
            s26 = d.get(anos[0], [])
            dc = dec_de(ind)
            un = config.FOCUS_UNIDADES.get(ind, "%")
            d4, d13 = delta(s26, 28), delta(s26, 91)
            cel = [f'<td class="tk">{ind.replace(" · ", " — ")}<small>{un}</small></td>']
            for j, a in enumerate(anos):
                s = d.get(a, [])
                cel.append(f'<td{" style=font-weight:600" if j == 0 else ""}>{num(s[-1][1], dc) if s else "—"}</td>')
                if j == 0:
                    cel.append(f'<td class="{dlt_cls(d4)}">{num(d4, 2, "+" if d4 and d4 > 0 else "") if d4 is not None else "—"}</td>'
                               f'<td class="{dlt_cls(d13)}">{num(d13, 2, "+" if d13 and d13 > 0 else "") if d13 is not None else "—"}</td>')
            cel.append(f'<td class="mut">{s26[-1][6] if s26 else "—"}</td>')
            tr.append("<tr>" + "".join(cel) + "</tr>")
        cab = f'<th>Indicador</th><th>{anos[0]}</th><th>Δ 4 sem</th><th>Δ 3 m</th>' + "".join(f"<th>{a}</th>" for a in anos[1:]) + "<th>n</th>"
        out.append(slide("Macro", "focus-" + grupo.split(",")[0].split(" ")[0].lower(), f"Focus · {grupo}",
                         f'<div class="panel"><table><thead><tr>{cab}</tr></thead><tbody>{"".join(tr)}</tbody></table></div>',
                         f"Mediana do mercado por ano de referência. Δ = variação da mediana de {anos[0]} em pontos.",
                         f"BCB Focus de {data_focus}, todos os respondentes. n = respondentes para {anos[0]}. Fiscais têm horizonte até {int(anos[0]) + 9}, aqui até {anos[-1]}."))

    # --- dispersão do consenso
    linhas = []
    for ind, dc, suf in (("IPCA", 2, "%"), ("Selic", 2, "%"), ("PIB Total", 1, "%"), ("Câmbio", 2, ""), ("Taxa de desocupação", 1, "%")):
        for a in anos[:2]:
            s = T.get(ind, {}).get(a, [])
            if s:
                r = s[-1]
                linhas.append((f"{ind} {a}", r[4], r[1], r[2], r[5], r[6], dc, suf))
    if linhas:
        leg = f'<div class="legend"><span><i style="background:{S1};border-radius:50%"></i>Mediana</span><span><i style="background:{S2};width:3px"></i>Média</span><span><i style="background:var(--grid)"></i>Mínimo–máximo dos respondentes</span></div>'
        out.append(slide("Macro", "focus-dispersao", "Focus · dispersão do consenso",
                         f'<div class="panel">{leg}{svg_dispersao(linhas)}</div>',
                         "Quanto os respondentes discordam: faixa entre a projeção mais baixa e a mais alta, com mediana e média.",
                         f"BCB Focus de {data_focus}. Cada linha tem escala própria."))

    # --- trajetória mensal: IPCA realizado (12m) + esperado (24m); câmbio e desocupação mensais
    fm = M.get("focus_mensais", {})
    lin = fm.get("linhas", [])
    def mensal(ind):
        rows = sorted([r for r in lin if r["Indicador"] == ind], key=lambda r: (r["DataReferencia"][3:], r["DataReferencia"][:2]))
        return [(r["DataReferencia"], r["Mediana"]) for r in rows]
    ipca_real = (sgs.get("433", {}).get("serie") or [])[-12:]
    cats = [f"{d[5:7]}/{d[2:4]}" for d, _ in ipca_real] + [f"{r[:2]}/{r[-2:]}" for r, _ in mensal("IPCA")]
    vals = [v for _, v in ipca_real] + [v for _, v in mensal("IPCA")]
    cores = [MUT] * len(ipca_real) + [S1] * len(mensal("IPCA"))
    g_ipca = svg_colunas("IPCA mensal: realizado (cinza, IBGE) e esperado (azul, Focus), % ao mês", cats, vals, cores, 2, "%", H=270, passo_rotulo_x=2)
    def linha_mensal(ind, dec, suf, tit):
        pts = [[f"20{r[-2:]}-{r[:2]}-01", v] for r, v in mensal(ind)]
        return svg_linhas("fm-" + ind[:6].replace(" ", ""), [(ind, S1, pts)], dec, suf=suf, titulo=tit, H=230)
    out.append(slide("Macro", "focus-mensal", "Focus · trajetória mensal",
                     f'<div class="panel">{g_ipca}</div><div class="grid2" style="margin-top:14px"><div>{linha_mensal("Câmbio", 2, "", "Câmbio esperado por mês (R$/US$)")}</div><div>{linha_mensal("Taxa de desocupação", 1, "%", "Taxa de desocupação esperada por mês (%)")}</div></div>',
                     "Os próximos 24 meses como o mercado os vê, mês a mês.",
                     f"BCB Focus de {fm.get('data', '—')} (ExpectativaMercadoMensais) e SGS 433 para o realizado. Aberturas mensais do IPCA e IGP-M ficam em data/macro.json."))

    # --- trajetória trimestral
    ft = M.get("focus_trimestrais", {})
    lt = ft.get("linhas", [])
    def trim(ind):
        rows = sorted([r for r in lt if r["Indicador"] == ind], key=lambda r: (r["DataReferencia"][2:], r["DataReferencia"][0]))
        return [f"{r['DataReferencia'][0]}T{r['DataReferencia'][-2:]}" for r in rows], [r["Mediana"] for r in rows]
    g_tri = []
    for ind, dc, suf, tit in (("PIB Total", 1, "%", "PIB: variação esperada contra o mesmo trimestre do ano anterior (%)"),
                              ("IPCA", 2, "%", "IPCA esperado no trimestre (%)"),
                              ("Taxa de desocupação", 1, "%", "Taxa de desocupação esperada (%)"),
                              ("Câmbio", 2, "", "Câmbio esperado no fim do trimestre (R$/US$)")):
        c, v = trim(ind)
        if c:
            g_tri.append(f"<div>{svg_colunas(tit, c, v, S1, dc, suf, W=470, H=230)}</div>")
    if g_tri:
        out.append(slide("Macro", "focus-trimestral", "Focus · trajetória trimestral",
                         f'<div class="grid2">{"".join(g_tri)}</div>', "Oito trimestres à frente.",
                         f"BCB Focus de {ft.get('data', '—')} (ExpectativasMercadoTrimestrais). Aberturas trimestrais do IPCA em data/macro.json."))

    # --- inflação 12 e 24 meses à frente
    fh = M.get("focus_horizonte", {})
    h12, h24 = fh.get("12m", {}), fh.get("24m", {})
    if h12.get("IPCA"):
        def pts_h(rows):
            return [[r[0], (r[3] if len(r) > 3 and r[3] is not None else r[1]), r[1], (r[4] if len(r) > 4 else None), (r[5] if len(r) > 5 else None), r[2]] for r in rows]
        def banda_h(rows):
            return [[r[0], r[4], r[5]] for r in rows if len(r) > 5]
        g = (svg_linhas("fh-ipca12", [("12 meses", S1, pts_h(h12["IPCA"]))], 2, suf="%", titulo="IPCA esperado nos próximos 12 meses: média e faixa mín–máx (suavizado, % a.a.)",
                        W=620, H=200, bandas={0: banda_h(h12["IPCA"])}, extras=["mediana", "mín", "máx", "n"])
             + svg_linhas("fh-ipca24", [("24 meses", S2, pts_h(h24.get("IPCA", [])))], 2, suf="%", titulo="IPCA esperado nos próximos 24 meses",
                          W=620, H=200, bandas={0: banda_h(h24.get("IPCA", []))}, extras=["mediana", "mín", "máx", "n"]))
        tr = []
        for ind in ("IPCA", "IPCA Livres", "IPCA Administrados", "IPCA Serviços", "IPCA Bens industrializados", "IPCA Alimentação no domicílio", "IGP-M"):
            a, b = h12.get(ind), h24.get(ind)
            tr.append(f'<tr><td class="tk">{ind}</td><td>{num(a[-1][1], 2, suf="%") if a else "—"}</td><td>{num(b[-1][1], 2, suf="%") if b else "—"}</td><td class="mut">{a[-1][2] if a else "—"}</td></tr>')
        leg = f'<div class="legend"><span><i style="background:{S1}"></i>12 meses à frente</span><span><i style="background:{S2}"></i>24 meses à frente</span></div>'
        out.append(slide("Macro", "focus-horizonte", "Focus · inflação 12 e 24 meses à frente",
                         f'<div class="grid2" style="grid-template-columns:2fr 1fr"><div>{leg}{g}</div><div><table><thead><tr><th>Abertura</th><th>12m</th><th>24m</th><th>n</th></tr></thead><tbody>{"".join(tr)}</tbody></table></div></div>',
                         "A âncora de curto e médio prazo: o que o mercado espera de inflação acumulada nos próximos 12 e 24 meses.",
                         f"BCB Focus, séries suavizadas desde {config.FOCUS_DESDE[:7]}. Tabela: última leitura por abertura."))

    # --- Focus 12/24 m vs inflação implícita de 2 anos (Tesouro Direto: pré 2a contra IPCA+ 2a, vencimento constante)
    pc = config.DATA / "curva_tesouro.json"
    CT = json.loads(pc.read_text(encoding="utf-8")) if pc.exists() else {}
    if h12.get("IPCA") and CT.get("pre") and 2 in CT.get("prazos_pre", []) and 2 in CT.get("prazos_real", []):
        ip, ir = CT["prazos_pre"].index(2) + 1, CT["prazos_real"].index(2) + 1
        real2 = {r[0]: r[ir] for r in CT.get("real", []) if r[ir] is not None}
        imp2 = [[r[0], ((1 + r[ip] / 100) / (1 + real2[r[0]] / 100) - 1) * 100] for r in CT["pre"]
                if r[ip] is not None and r[0] in real2 and r[0] >= config.FOCUS_DESDE]
        f12 = [[r[0], (r[3] if len(r) > 3 and r[3] is not None else r[1])] for r in h12["IPCA"]]
        f24 = [[r[0], (r[3] if len(r) > 3 and r[3] is not None else r[1])] for r in h24.get("IPCA", [])]
        g = svg_linhas("fh-implicita", [("Focus 12 m", S1, f12), ("Focus 24 m", S2, f24), ("implícita 2 a (Tesouro)", "var(--s3)", imp2)], 2, suf="%",
                       W=900, H=320, refs=[("meta 3%", 3.0)], coluna=True, titulo="IPCA esperado: Focus 12 e 24 meses (média) contra a inflação implícita de 2 anos na curva (% a.a.)")
        # spread implícita − Focus 24 m (prêmio de inflação / risco): série diária nas datas comuns e resumo
        d24 = {d: v for d, v in f24}
        spread = [[d, v - d24[d]] for d, v in imp2 if d in d24]
        g2 = svg_linhas("fh-implicita-spread", [("implícita 2 a − Focus 24 m", "var(--s3)", spread)], 2, suf=" p.p.", W=400, H=150, livre=True,   # W = largura da coluna: fontes reais ≥ 11 px
                        refs=[("zero", 0.0)], titulo="Prêmio: implícita 2 anos menos Focus 24 meses (p.p.)")
        def med(s, dias):
            if not s:
                return None
            corte = date.fromisoformat(s[-1][0]).toordinal() - dias
            v = [x[1] for x in s if date.fromisoformat(x[0]).toordinal() >= corte]
            return sum(v) / len(v) if v else None
        tr = "".join(f'<tr><td class="tk">{rot}</td><td>{num(s[-1][1], 2, suf=suf) if s else "—"}</td><td>{num(med(s, 365), 2, suf=suf) if s else "—"}</td><td>{num(min(x[1] for x in s), 2, suf=suf) if s else "—"}</td><td>{num(max(x[1] for x in s), 2, suf=suf) if s else "—"}</td></tr>'
                     for rot, s, suf in (("Focus 12 m", f12, "%"), ("Focus 24 m", f24, "%"), ("Implícita 2 a", imp2, "%"), ("Prêmio (impl. − Focus 24 m)", spread, " p.p.")))
        tab = f'<table class="mini"><thead><tr><th>Série</th><th>Último</th><th>Média 12 m</th><th>Mín. desde {config.FOCUS_DESDE[:4]}</th><th>Máx.</th></tr></thead><tbody>{tr}</tbody></table>'
        leg = f'<div class="legend"><span><i style="background:{S1}"></i>Focus 12 m</span><span><i style="background:{S2}"></i>Focus 24 m</span><span><i style="background:var(--s3)"></i>implícita 2 anos (pré 2a vs IPCA+ 2a)</span></div>'
        out.append(slide("Macro", "focus-vs-implicita", "Focus vs inflação implícita",
                         f'{leg}{g}<div class="grid2" style="align-items:start;margin-top:8px"><div>{g2}</div><div>{tab}</div></div>',
                         "O que o economista responde ao Focus contra o que o mercado paga na curva: a implícita de 2 anos carrega prêmio de risco e sazonalidade, por isso costuma correr acima do Focus 24 meses; o prêmio abrindo ou fechando é o sinal.",
                         "BCB Focus (12 e 24 meses à frente, suavizado, média dos respondentes). Implícita: Tesouro Direto, vencimento constante de 2 anos, (1 + pré)/(1 + IPCA+) − 1 (fontes/curva.py); quando a NTN-B mais curta passa de 2 anos (desde ago/2026, venc. mai/2029), o juro real de 2 anos usa a taxa dela (flat até 1 ano aquém). Séries desde " + config.FOCUS_DESDE[:4] + "."))

    # --- Focus fiscal: dívida bruta e líquida por ano de referência (série completa) contra o realizado (SGS)
    dirp = config.DATA / "focus_longo"
    blocos_div, tabs_div = [], []
    a0 = M["anos"][0]
    for ind, cod in (("Dívida bruta do governo geral", "13762"), ("Dívida líquida do setor público", "4513")):
        anos_ref = list(range(a0 - 1, a0 + getattr(config, "FOCUS_FISCAL_ANOS_FRENTE", 4) + 1))
        srs = {}
        for ano in anos_ref:
            f = dirp / f"{ind.replace(' ', '_')}_{ano}.json"
            if f.exists():
                srs[ano] = [[r[0], r[1]] for r in json.loads(f.read_text(encoding="utf-8")) if r[1] is not None]
        if not srs:
            continue
        pal = ["var(--axis)", "var(--s3)", "var(--s2)", "var(--s1)", "var(--s4)", "var(--mut)"]
        series = [(f"Focus {ano}", pal[i % len(pal)], s) for i, (ano, s) in enumerate(sorted(srs.items()))]
        real = (sgs.get(cod) or {}).get("serie") or []
        if real:
            series.append(("realizado (mensal)", "var(--ink)", [[d, v] for d, v in real]))
        blocos_div.append(svg_linhas(f"fd-{cod}", series, 1, suf="%", W=420, H=230, ini=3, coluna=True, titulo=f"{ind} (% do PIB)"))   # W = largura da coluna: fontes reais ≥ 11 px
        def cel_d(s, dias):
            d = delta(s, dias)
            if d is None:
                return "<td>—</td>"
            d = round(d, 1) or 0.0                                   # evita "-0,0"
            return f'<td class="{dlt_cls(d)}">{num(d, 1, "+" if d > 0 else "", " p.p.")}</td>'
        tr = "".join(f'<tr><td class="tk"><i style="display:inline-block;width:9px;height:9px;border-radius:3px;background:{cor};margin-right:5px"></i>{ano}</td><td>{num(s[-1][1], 1, suf="%")}</td>{cel_d(s, 28)}{cel_d(s, 91)}{cel_d(s, 365)}</tr>'
                     for (ano, s), (_, cor, _) in zip(sorted(srs.items()), series) if s)
        tabs_div.append(f'<div><h2 style="font-size:13px;margin:0 0 4px">{ind}{f" · realizado {real[-1][0][5:7]}/{real[-1][0][2:4]}: {num(real[-1][1], 1, suf=chr(37))}" if real else ""}</h2>'
                        f'<table class="mini"><thead><tr><th>Ano ref.</th><th>Focus</th><th>Δ 4 sem</th><th>Δ 3 m</th><th>Δ 12 m</th></tr></thead><tbody>{tr}</tbody></table></div>')
    if blocos_div:
        leg = ('<div class="legend"><span><i style="background:var(--ink)"></i>realizado (mensal)</span>'
               + "".join(f'<span><i style="background:{c}"></i>Focus {n[6:]}</span>' for n, c, _ in series if n.startswith("Focus")) + '</div>')
        out.append(slide("Macro", "focus-divida", "Focus · dívida bruta e líquida",
                         f'{leg}<div class="grid2">{"".join(blocos_div)}</div><div class="grid2" style="margin-top:10px;align-items:start">{"".join(tabs_div)}</div>',
                         "Como o mercado revisa a trajetória fiscal: a expectativa de dívida para cada ano de referência, ao longo do tempo, contra o realizado.",
                         "BCB Focus (ExpectativasMercadoAnuais, mediana, todos os respondentes; fiscais têm horizonte até 2035) e SGS 13762 (DBGG) / 4513 (DLSP), % do PIB, mensal."))

    # --- Dinâmica da dívida: juro implícito (r) × crescimento nominal (g), primário efetivo × primário que estabiliza
    sd = slide_divida_rg(sgs)
    if sd:
        out.append(sd)
    sp = slide_divida_pib(sgs)
    if sp:
        out.append(sp)

    # --- Top 5 vs mercado
    t5 = M.get("focus_top5", {}).get("linhas", [])
    t5s = M.get("focus_top5_selic", {}).get("linhas", [])
    if t5:
        nomes = {"C": "curto", "M": "médio", "L": "longo"}
        tr = []
        for ind, dc in (("IPCA", 2), ("Selic", 2), ("PIB Total", 1), ("Câmbio", 2), ("Taxa de desocupação", 1)):
            for a in anos[:2]:
                geral = T.get(ind, {}).get(a, [])
                g = geral[-1][1] if geral else None
                cel = [f'<td class="tk">{ind}<small>{a}</small></td><td style="font-weight:600">{num(g, dc)}</td>']
                for tc in ("C", "M", "L"):
                    r = next((x for x in t5 if x["Indicador"] == ind and x["DataReferencia"] == a and x["tipoCalculo"] == tc), None)
                    v = r["Mediana"] if r else None
                    dif = (v - g) if (v is not None and g is not None) else None
                    cel.append(f'<td>{num(v, dc)} <small class="{dlt_cls(dif)}">{num(dif, 2, "+" if dif and dif > 0 else "") if dif is not None else ""}</small></td>')
                tr.append("<tr>" + "".join(cel) + "</tr>")
        tab5 = f'<table><thead><tr><th>Indicador</th><th>Mercado</th><th>Top 5 {nomes["C"]}</th><th>Top 5 {nomes["M"]}</th><th>Top 5 {nomes["L"]}</th></tr></thead><tbody>{"".join(tr)}</tbody></table>'
        sel = ""
        if t5s:
            fs = {r["reuniao"]: r["mediana"] for r in M.get("focus_selic", [])}
            reun = sorted({r["reuniao"] for r in t5s}, key=lambda x: (int(x.split("/")[1]), int(x[1:].split("/")[0])))[:8]
            tr = []
            for rn in reun:
                c = next((x["mediana"] for x in t5s if x["reuniao"] == rn and x["tipoCalculo"] == "C"), None)
                l = next((x["mediana"] for x in t5s if x["reuniao"] == rn and x["tipoCalculo"] == "L"), None)
                tr.append(f'<tr><td class="tk">{rn}</td><td>{num(fs.get(rn), 2)}</td><td>{num(c, 2)}</td><td>{num(l, 2)}</td></tr>')
            sel = f'<div><table><thead><tr><th>Reunião</th><th>Mercado</th><th>Top 5 curto</th><th>Top 5 longo</th></tr></thead><tbody>{"".join(tr)}</tbody></table></div>'
        out.append(slide("Macro", "focus-top5", "Focus · Top 5 contra o mercado",
                         f'<div class="grid2" style="grid-template-columns:3fr 2fr"><div>{tab5}</div>{sel}</div>',
                         "As cinco instituições que mais acertaram, por prazo, contra a mediana de todos. O número pequeno é a diferença.",
                         f"BCB Focus de {M.get('focus_top5', {}).get('data', '—')} (Top5Anuais e Top5Selic). Ranking do próprio BCB por acurácia de curto, médio e longo prazo."))
    # --- BCB (Relatório de Política Monetária) vs Focus
    prpm = config.RAIZ / "macro_bcb" / "rpm.json"
    if prpm.exists():
        R = json.loads(prpm.read_text(encoding="utf-8"))
        S1, S2 = "var(--s1)", "var(--s2)"
        tr = []
        for item in R.get("comparaveis", []):
            ind, hor, bcb, dc, un = item["indicador"], item["horizonte"], item.get("bcb"), item.get("dec", 1), item.get("unidade", "%")
            foco = None
            if item.get("focus_ind") and item.get("focus_ref"):
                s = T.get(item["focus_ind"], {}).get(str(item["focus_ref"]), [])
                foco = s[-1][1] if s else None
            dif = (bcb - foco) if (bcb is not None and foco is not None) else None
            tr.append(f'<tr><td class="tk">{ind}<small>{hor}</small></td><td style="font-weight:600">{num(bcb, dc)}{un if un != "%" else "%"}</td>'
                      f'<td>{num(foco, dc)}{"%" if foco is not None and un == "%" else ""}</td><td class="{dlt_cls(dif)}">{num(dif, 2, "+" if dif and dif > 0 else "") if dif is not None else "—"}</td>'
                      f'<td class="mut" style="white-space:normal;text-align:left;font-size:12.5px">{item.get("nota", "")}</td></tr>')
        tab = f'<table class="compact"><thead><tr><th>Indicador</th><th>BCB</th><th>Focus</th><th>BCB − Focus</th><th>Premissa / observação</th></tr></thead><tbody>{"".join(tr)}</tbody></table>'
        pontos = "".join(f'<li>{p}</li>' for p in R.get("pontos", [])[:6])
        traj = R.get("trajetoria_ipca", [])
        g_traj = ""
        if traj:
            ef = R.get("trajetoria_ipca_efetivo_ate")
            cores = []
            passou = False
            for c, _ in traj:
                cores.append("var(--axis)" if not passou else S1)
                if c == ef:
                    passou = True
            g_traj = f'<div class="panel" style="margin-bottom:14px;padding:14px 18px 6px">{svg_colunas("IPCA acumulado em 4 trimestres, cenário de referência do Copom (cinza = efetivo, azul = projeção), %", [c for c, _ in traj], [v for _, v in traj], cores, 1, "%", H=190)}</div>'
        out.append(slide("Macro", "bcb-cenario", "BCB · cenário de referência",
                         f'{g_traj}<div class="panel"><h2 style="font-size:14px;margin:0 0 8px">O que o Copom diz</h2><ul class="note" style="font-size:14px;padding-left:18px;columns:2;column-gap:36px">{pontos}</ul></div>',
                         "A trajetória de inflação que o Copom projeta e as premissas por trás dela.",
                         f'{R.get("fonte_nome", "BCB, Relatório de Política Monetária")}.'))
        out.append(slide("Macro", "bcb-vs-focus", "BCB vs Focus",
                         f'<div class="panel">{tab}</div>',
                         R.get("lede", "Projeções do cenário de referência do Copom contra a mediana do mercado."),
                         f'{R.get("fonte_nome", "BCB, Relatório de Política Monetária")} · {R.get("data", "")}. Focus de {data_focus}.'))
        if R.get("credito") or R.get("riscos_alta"):
            cab = "".join(f"<th>{c}</th>" for c in R.get("credito_cab", []))
            tr = "".join(f'<tr><td class="tk">{r[0]}</td>' + "".join(f"<td>{num(v, 1, suf='%')}</td>" for v in r[1:]) + "</tr>" for r in R.get("credito", []))
            tcred = f'<div><h2 style="font-size:14px;margin:0 0 8px">Crédito: variação do saldo em 12 meses (%)</h2><table><thead><tr><th>Carteira</th>{cab}</tr></thead><tbody>{tr}</tbody></table></div>'
            ra = "".join(f"<li>{p}</li>" for p in R.get("riscos_alta", []))
            rb = "".join(f"<li>{p}</li>" for p in R.get("riscos_baixa", []))
            risc = (f'<div><h2 style="font-size:14px;margin:0 0 8px">Balanço de riscos: assimetria altista</h2>'
                    f'<div class="legend"><span><i style="background:var(--dn)"></i>Alta</span></div><ul class="note" style="padding-left:18px;font-size:13.5px">{ra}</ul>'
                    f'<div class="legend"><span><i style="background:var(--up)"></i>Baixa</span></div><ul class="note" style="padding-left:18px;font-size:13.5px">{rb}</ul></div>')
            out.append(slide("Macro", "bcb-credito-riscos", "BCB · crédito e balanço de riscos",
                             f'<div class="grid2">{tcred}{risc}</div>',
                             R.get("sinalizacao", ""),
                             f'{R.get("fonte_nome", "BCB, Relatório de Política Monetária")}: boxe de crédito e seção 2.3.'))
    return out


def svg_erros(cid: str, curvas: list[tuple[int, list[tuple[float, float]]]], banda: list[tuple[int, float, float]],
              unidade: str, dec: int, destaque: int | None, titulo: str, W=960, H=360) -> str:
    """Erro do Focus (mediana − realizado) por meses até o fim do ano de referência.
    Linhas finas = um ano cada; sombra = ±erro absoluto médio; linha grossa = erro médio (viés). Destaque = ano mais recente."""
    ML, MR, MT, MB = 56, 16, 24, 34
    if not curvas:
        return '<div class="empty small">Sem séries longas. Rode <code>python coletar.py --so-focus-longo</code>.</div>'
    ys = [e for _, c in curvas for _, e in c] + [x for _, me, mae in banda for x in (me - mae, me + mae)]
    lo, hi = min(ys + [0]), max(ys + [0])
    pad = (hi - lo) * 0.06 or 1
    lo, hi = lo - pad, hi + pad
    yt = ticks(lo, hi, 5)
    X = lambda m: ML + (m + 36) / 36 * (W - ML - MR)
    Y = lambda v: MT + (hi - v) / (hi - lo) * (H - MT - MB)
    out = [f'<text class="sub" x="{ML}" y="12">{titulo}</text>']
    for t in yt:
        if lo <= t <= hi:
            out.append(f'<line class="grid" x1="{ML}" x2="{W - MR}" y1="{Y(t):.1f}" y2="{Y(t):.1f}"/><text class="tick" x="{ML - 6}" y="{Y(t) + 4:.1f}" text-anchor="end">{num(t, dec)}</text>')
    for m in range(-36, 1, 6):
        out.append(f'<text class="tick" x="{X(m):.1f}" y="{H - 12}" text-anchor="middle">{"fim do ano" if m == 0 else f"{-m} m antes"}</text>')
    if banda:
        ida = " ".join(f"{'M' if i == 0 else 'L'}{X(m):.1f},{Y(me + mae):.1f}" for i, (m, me, mae) in enumerate(banda))
        volta = " ".join(f"L{X(m):.1f},{Y(me - mae):.1f}" for m, me, mae in reversed(banda))
        out.append(f'<path d="{ida} {volta} Z" style="fill:var(--s1);opacity:.14;stroke:none"/>')
    out.append(f'<line class="axis" x1="{ML}" x2="{W - MR}" y1="{Y(0):.1f}" y2="{Y(0):.1f}" style="stroke:var(--ink2)"/>')
    for ano, c in curvas:
        if len(c) < 2:
            continue
        d = " ".join(f"{'M' if i == 0 else 'L'}{X(m):.1f},{Y(e):.1f}" for i, (m, e) in enumerate(c))
        if ano == destaque:
            continue
        out.append(f'<path class="line" data-tip="{ano}: erro no fim do ano {num(c[-1][1], dec, "+" if c[-1][1] > 0 else "")} {unidade}" d="{d}" style="stroke:var(--s1);opacity:.28;stroke-width:1.3"/>')
    if banda:
        out.append('<path class="line" d="%s" style="stroke:var(--s1);stroke-width:2.5"/>' % " ".join(f"{'M' if i == 0 else 'L'}{X(m):.1f},{Y(me):.1f}" for i, (m, me, _) in enumerate(banda)))
    for ano, c in curvas:
        if ano == destaque and len(c) >= 2:
            d = " ".join(f"{'M' if i == 0 else 'L'}{X(m):.1f},{Y(e):.1f}" for i, (m, e) in enumerate(c))
            out.append(f'<path class="line" data-tip="{ano}: erro no fim do ano {num(c[-1][1], dec, "+" if c[-1][1] > 0 else "")} {unidade}" d="{d}" style="stroke:var(--s2);stroke-width:2.5"/>')
            out.append(f'<text class="endlab" x="{X(c[-1][0]) - 6:.1f}" y="{Y(c[-1][1]) - 8:.1f}" text-anchor="end">{ano}</text>')
    return f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="{titulo}">{"".join(out)}</svg>'


def slides_assertividade() -> list[tuple[str, str]]:
    """Assertividade do Focus: erro por horizonte, viés e acerto dentro da faixa mín–máx, por indicador, desde 2002."""
    preal = config.DATA / "realizado.json"
    dirp = config.DATA / "focus_longo"
    if not preal.exists() or not dirp.exists():
        return []
    real = json.loads(preal.read_text(encoding="utf-8"))
    hoje = date.today()
    H = config.FOCUS_ASSERT_HORIZONTES
    out, resumo = [], []
    for ind, (cod, chave) in config.FOCUS_ASSERT_INDICADORES.items():
        dec = 2 if ind in ("IPCA", "Selic", "Câmbio") else 1
        unid = "R$" if ind == "Câmbio" else "p.p."
        linhas, curvas = [], []
        erros = {h: [] for h in H}
        dentro = {h: [] for h in H}
        for ano in range(config.FOCUS_ASSERT_ANO_INI, hoje.year):
            r = real.get(chave, {}).get(str(ano))
            f = dirp / f"{ind.replace(' ', '_')}_{ano}.json"
            if r is None or not f.exists():
                continue
            s = json.loads(f.read_text(encoding="utf-8"))
            fim = date(ano, 12, 31).toordinal()
            por_mes = {}
            for row in s:
                por_mes[row[0][:7]] = row              # última pesquisa de cada mês
            curva = []
            for ym, row in sorted(por_mes.items()):
                m = -(fim - date.fromisoformat(row[0]).toordinal()) / 30.4375
                if -36 <= m <= 0.5:
                    curva.append((round(min(m, 0), 2), row[1] - r))
            curvas.append((ano, curva))
            linha = {"ano": ano, "real": r}
            for h in H:
                alvo = fim - h * 30.4375
                obs = None
                for row in s:
                    if date.fromisoformat(row[0]).toordinal() <= alvo:
                        obs = row
                    else:
                        break
                if obs is None or date.fromisoformat(obs[0]).toordinal() < alvo - 45:
                    linha[h] = None
                    continue
                e = obs[1] - r
                linha[h] = e
                erros[h].append(e)
                if obs[3] is not None and obs[4] is not None:
                    dentro[h].append(obs[3] <= r <= obs[4])
            linhas.append(linha)
        if not linhas:
            continue
        met = {}
        for h in H:
            E = erros[h]
            if E:
                met[h] = (sum(abs(e) for e in E) / len(E), sum(E) / len(E),
                          (100 * sum(dentro[h]) / len(dentro[h])) if dentro[h] else None, len(E))
        resumo.append((ind, unid, dec, met))
        # banda ±EAM e viés por mês antes do fim
        buckets: dict[int, list[float]] = {m: [] for m in range(-36, 1)}
        for _, c in curvas:
            for m, e in c:
                mb = max(-36, min(0, round(m)))
                buckets[mb].append(e)
        banda = [(m, sum(E) / len(E), sum(abs(e) for e in E) / len(E)) for m, E in sorted(buckets.items()) if len(E) >= 3]
        destaque = max(a for a, _ in curvas)
        g = (f'<div class="legend" style="gap:14px"><span><i style="background:var(--s1);opacity:.3"></i>um ano por linha</span><span><i style="background:var(--s1);opacity:.14"></i>±erro abs. médio</span>'
             f'<span><i style="background:var(--s1)"></i>viés</span><span><i style="background:var(--s2)"></i>{destaque}</span></div>'
             + svg_erros(f"as-{ind[:4]}", curvas, banda, unid, dec, destaque, f"{ind}: mediana do Focus − realizado ({unid}), por mês antes do fim do ano", W=600, H=660))
        # tabela: últimos 12 anos + métricas de toda a amostra
        hs = [24, 12, 6, 3, 0]
        tr = []
        for l in linhas[-12:]:
            cel = [f'<td class="tk">{l["ano"]}</td><td>{num(l["real"], dec)}</td>']
            for h in hs:
                e = l.get(h)
                cel.append(f'<td class="{dlt_cls(e)}">{num(e, dec, "+" if e and e > 0 else "") if e is not None else "—"}</td>')
            tr.append("<tr>" + "".join(cel) + "</tr>")
        def mrow(nome, idx, fmt):
            return "<tr>" + f'<td class="tk">{nome}</td><td class="mut">{linhas[0]["ano"]}–{linhas[-1]["ano"]}</td>' + "".join(f"<td>{fmt(met[h][idx]) if h in met and met[h][idx] is not None else '—'}</td>" for h in hs) + "</tr>"
        tr.append(mrow("Erro abs. médio", 0, lambda v: num(v, dec)))
        tr.append(mrow("Viés (média do erro)", 1, lambda v: num(v, dec, "+" if v > 0 else "")))
        tr.append(mrow("Realizado dentro da faixa mín–máx", 2, lambda v: num(v, 0, suf="%")))
        cab = "".join(f"<th>{'fim' if h == 0 else f'{h} m'}</th>" for h in hs)
        tab = f'<table class="compact"><thead><tr><th>Ano</th><th>Realizado</th>{cab}</tr></thead><tbody>{"".join(tr)}</tbody></table>'
        out.append(slide("Macro", f"assert-{ind[:4].lower().replace(' ', '')}", f"Assertividade do Focus · {ind}",
                         f'<div class="grid2" style="grid-template-columns:3fr 2fr"><div>{g}</div><div>{tab}</div></div>',
                         f"Erro = mediana do Focus − realizado, em {unid}. Quanto antes do fim do ano, maior o erro; a sombra mostra o tamanho típico. Amostra {linhas[0]['ano']}–{linhas[-1]['ano']}.",
                         f"BCB Focus (Olinda, série diária por ano de referência) e SGS {cod} para o realizado. Tabela: últimos 12 anos; métricas da amostra completa."))
    if resumo:
        cab = "".join(f"<th>{'fim' if h == 0 else f'{h} m'}</th>" for h in H)
        tr = []
        for ind, unid, dec, met in resumo:
            for nome, idx, fmt in (("erro abs. médio", 0, lambda v, d=dec: num(v, d)), ("viés", 1, lambda v, d=dec: num(v, d, "+" if v > 0 else "")), ("dentro da faixa", 2, lambda v, d=dec: num(v, 0, suf="%"))):
                tr.append(f'<tr><td class="tk">{ind}<small>{nome} ({unid if idx < 2 else "% dos anos"})</small></td>' + "".join(f"<td>{fmt(met[h][idx]) if h in met and met[h][idx] is not None else '—'}</td>" for h in H) + "</tr>")
        out.insert(0, slide("Macro", "assert-resumo", "Assertividade do Focus · resumo",
                            f'<div class="panel"><table class="compact"><thead><tr><th>Indicador</th>{cab}</tr></thead><tbody>{"".join(tr)}</tbody></table></div>',
                            f"Quanto o Focus erra por horizonte, para onde erra, e com que frequência o realizado cai dentro da faixa de todos os respondentes. Anos {config.FOCUS_ASSERT_ANO_INI}–{hoje.year - 1}.",
                            "BCB Focus e SGS. Erro = mediana − realizado; viés positivo = Focus projetou acima do que ocorreu. IPCA e PIB em p.p., Selic em p.p., câmbio em R$."))
    return out


def svg_barras(titulo: str, grupos: list[tuple[str, float | None, float | None]], unidade: str) -> str:
    """Barras lado a lado (nunca empilhadas): série Minha vs Consenso por grupo. Um gráfico por métrica (eixo próprio)."""
    W, H, ML, MR, MT, MB = 470, 220, 64, 16, 26, 34
    vals = [v for _, a, b in grupos for v in (a, b) if v is not None]
    if not vals:
        return f'<div class="empty small">{titulo}: sem estimativas.</div>'
    hi = max(vals + [0]); lo = min(vals + [0])
    yt = ticks(lo, hi, 4, from_zero=True)
    lo, hi = min(lo, yt[0]), max(hi, yt[-1]) * 1.10
    Y = lambda v: MT + (hi - v) / (hi - lo) * (H - MT - MB)
    n = len(grupos)
    slot = (W - ML - MR) / n
    bw = min(24, slot * 0.22)
    out = [f'<text class="sub" x="{ML}" y="12">{titulo} ({unidade})</text>']
    for t in yt:
        out.append(f'<line class="grid" x1="{ML}" x2="{W - MR}" y1="{Y(t):.1f}" y2="{Y(t):.1f}"/>'
                   f'<text class="tick" x="{ML - 8}" y="{Y(t) + 4:.1f}" text-anchor="end">{num(t, 0)}</text>')
    for i, (lab, a, b) in enumerate(grupos):
        cx = ML + slot * (i + 0.5)
        for k, v, off in (("minha", a, -bw / 2 - 9), ("cons", b, bw / 2 + 9)):
            x = cx + off - bw / 2
            if v is None:
                out.append(f'<text class="tick" x="{cx + off:.1f}" y="{Y(0) - 6:.1f}" text-anchor="middle">—</text>')
                continue
            y, y0 = Y(max(v, 0)), Y(min(v, 0))
            h = max(y0 - y, 1)
            out.append(f'<rect class="bar" data-tip="{"Minha" if k == "minha" else "Consenso"} · {lab}: {num(v, 1)} {unidade}" x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{h:.1f}" rx="4" style="fill:{COR[k]}"/>'
                       f'<rect x="{x:.1f}" y="{y0 - 4 if v >= 0 else y:.1f}" width="{bw:.1f}" height="4" style="fill:{COR[k]}"/>'
                       f'<text class="cap" x="{x + bw / 2:.1f}" y="{y - 6 if v >= 0 else y0 + 14:.1f}" text-anchor="middle">{num(v, 0 if abs(v) >= 100 else 1)}</text>')
        out.append(f'<text class="tick" x="{cx:.1f}" y="{H - 12}" text-anchor="middle">{lab}</text>')
    out.append(f'<line class="axis" x1="{ML}" x2="{W - MR}" y1="{Y(0):.1f}" y2="{Y(0):.1f}"/>')
    return f'<svg class="chart bars" viewBox="0 0 {W} {H}" role="img" aria-label="Minha estimativa vs consenso">{"".join(out)}</svg>'


def svg_revisoes(ano: int, cons: list[dict], minhas: list[dict], campo="lucro") -> str:
    """Pequeno múltiplo: evolução do consenso (linha) e das minhas versões (pontos) para um ano fiscal."""
    W, H, ML, MR, MT, MB = 470, 200, 56, 16, 18, 30
    c = sorted([(r["data"], r[campo]) for r in cons if r["ano"] == ano and r[campo] is not None])
    m = sorted([(r["data"], r[campo]) for r in minhas if r["ano"] == ano and r[campo] is not None])
    if not c and not m:
        return f'<div class="empty small">{ano}: sem histórico ainda.</div>'
    dts = [d for d, _ in c + m]
    d0 = datetime.fromisoformat(min(dts)).toordinal() - 7
    d1 = max(datetime.fromisoformat(max(dts)).toordinal(), date.today().toordinal()) + 7
    span = max(d1 - d0, 30)
    ys = [v for _, v in c + m]
    lo, hi = min(ys), max(ys)
    pad = (hi - lo) * 0.15 or abs(hi) * 0.05 or 1
    lo, hi = lo - pad, hi + pad
    yt = ticks(lo, hi, 3)
    X = lambda d: ML + (datetime.fromisoformat(d).toordinal() - d0) / span * (W - ML - MR)
    Y = lambda v: MT + (hi - v) / (hi - lo) * (H - MT - MB)
    out = [f'<text class="sub" x="{ML}" y="12">Lucro {ano} (R$ mi)</text>']
    for t in yt:
        if lo <= t <= hi:
            out.append(f'<line class="grid" x1="{ML}" x2="{W - MR}" y1="{Y(t):.1f}" y2="{Y(t):.1f}"/>'
                       f'<text class="tick" x="{ML - 6}" y="{Y(t) + 4:.1f}" text-anchor="end">{num(t, 0)}</text>')
    datas = sorted(set(dts))
    if len(datas) <= 6:   # poucos pontos: rotula cada data, pulando as que colidiriam
        ux = -1e9
        for d in datas:
            if X(d) - ux < 60:
                continue
            ux = X(d)
            out.append(f'<text class="tick" x="{X(d):.1f}" y="{H - 10}" text-anchor="middle">{d[8:10]}/{d[5:7]}/{d[2:4]}</text>')
    else:                 # muitos: rotula meses dentro da janela
        for d in sorted({x[:7] for x in dts}):
            o = datetime.fromisoformat(d + "-01")
            if d0 <= o.toordinal() <= d1:
                out.append(f'<text class="tick" x="{X(d + "-01"):.1f}" y="{H - 10}" text-anchor="middle">{o.strftime("%m/%y")}</text>')
    if c:
        out.append('<path class="line" style="stroke:%s" d="%s"/>' % (COR["cons"], " ".join(f"{'M' if i == 0 else 'L'}{X(d):.1f},{Y(v):.1f}" for i, (d, v) in enumerate(c))))
        for d, v in c:
            out.append(f'<circle class="dot" data-tip="Consenso {d}: {num(v, 0)}" cx="{X(d):.1f}" cy="{Y(v):.1f}" r="4" style="fill:{COR["cons"]}"/>')
        out.append(f'<text class="endlab" x="{X(c[-1][0]) - 8:.1f}" y="{Y(c[-1][1]) - 8:.1f}" text-anchor="end">{num(c[-1][1], 0)}</text>')
    if m:
        out.append('<path class="line" style="stroke:%s" d="%s"/>' % (COR["minha"], " ".join(f"{'M' if i == 0 else 'L'}{X(d):.1f},{Y(v):.1f}" for i, (d, v) in enumerate(m))))
        for d, v in m:
            out.append(f'<circle class="dot" data-tip="Minha {d}: {num(v, 0)}" cx="{X(d):.1f}" cy="{Y(v):.1f}" r="4" style="fill:{COR["minha"]}"/>')
    return f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="Revisões {ano}">{"".join(out)}</svg>'


# ----------------------------------------------------------------------------- page
CSS = r"""
:root{color-scheme:light;--f-titulo:/*FT*/;--f-corpo:/*FC*/;--bg:#f4f1ea;--sf:#fbfaf6;--ink:#15171b;--ink2:#4b4e54;--mut:#8a8d92;--grid:#e6e2d8;--axis:#cfcac0;--ring:rgba(21,23,27,.09);
--s1:#2457c5;--s2:#e0662b;--s3:#1baf7a;--s4:#c98500;--up:#1e7a3c;--dn:#bf3a2f;--chip:#ebe7dd;--rail:#eeeae1;--acc:#2457c5}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){color-scheme:dark;--bg:#0e1013;--sf:#161920;--ink:#f1eee6;--ink2:#c2bfb6;--mut:#858892;--grid:#262a32;--axis:#3a3f49;--ring:rgba(255,255,255,.09);--s1:#5b8cff;--s2:#ff8a4c;--s3:#199e70;--s4:#eda100;--up:#4cc06a;--dn:#ff6b5e;--chip:#1e222b;--rail:#111419;--acc:#5b8cff}}
:root[data-theme="dark"]{color-scheme:dark;--bg:#0e1013;--sf:#161920;--ink:#f1eee6;--ink2:#c2bfb6;--mut:#858892;--grid:#262a32;--axis:#3a3f49;--ring:rgba(255,255,255,.09);--s1:#5b8cff;--s2:#ff8a4c;--s3:#199e70;--s4:#eda100;--up:#4cc06a;--dn:#ff6b5e;--chip:#1e222b;--rail:#111419;--acc:#5b8cff}
*{box-sizing:border-box}html{scroll-behavior:smooth}/*ITALICO*/
body{margin:0;background:var(--bg);color:var(--ink);font:15.5px/1.5 var(--f-corpo);-webkit-font-smoothing:antialiased}
.serif{font-family:var(--f-titulo)}
/* trilho de navegação */
.rail{position:fixed;left:0;top:0;bottom:0;width:232px;background:var(--rail);border-right:1px solid var(--ring);padding:28px 20px;overflow:auto;z-index:5}
.rail .brand{font-size:18px;font-weight:600;letter-spacing:-.01em;margin:0 0 2px}.rail .brand small{display:block;font-size:12px;color:var(--mut);font-weight:400;margin-top:3px}
.rail .chip{margin:10px 0 22px}
.rail .sec{font-size:10.5px;letter-spacing:.14em;text-transform:uppercase;color:var(--mut);margin:16px 0 6px}
.rail a{display:block;font-size:13px;color:var(--ink2);text-decoration:none;padding:5px 10px;border-radius:7px;line-height:1.3}
.rail a:hover{background:var(--chip)}.rail a.on{background:var(--ink);color:var(--bg)}
.janela,.janela-global{display:flex;flex-wrap:wrap;gap:4px;align-items:center;margin:0 0 6px}.janela{justify-content:flex-end}
.resol{display:flex;gap:4px;align-items:center;margin:0 0 4px;justify-content:flex-end}.resol span{font-size:10.5px;letter-spacing:.12em;text-transform:uppercase;color:var(--mut);margin-right:2px}
.resol button{font:inherit;font-size:11px;padding:1px 8px;border-radius:999px;border:1px solid var(--ring);background:var(--sf);color:var(--ink2);cursor:pointer;line-height:1.5}.resol button.on{background:var(--s1);color:#fff;border-color:var(--s1)}
.lin .resol+.janela{margin-top:-2px}.lin .resol+.resol{margin-top:-2px}
.semsel .resol{display:none}.vemp-vazio{position:absolute;left:12%;right:12%;top:42%;z-index:2}.vemp .lin{position:relative}
select.ativo{font:inherit;font-size:11.5px;padding:1px 6px;border-radius:8px;border:1px solid var(--ring);background:var(--sf);color:var(--ink);max-width:150px}
.dec .janela{gap:3px}.dec .janela button{font-size:10.5px;padding:1px 6px}
.dec table.mini td,.dec table.mini th{padding:2px 5px;white-space:nowrap}.dec .mut{font-size:10.5px}
.janela button,.janela-global button{font:inherit;font-size:11px;padding:1px 8px;border-radius:999px;border:1px solid var(--ring);background:var(--sf);color:var(--ink2);cursor:pointer;line-height:1.5}
.janela button.on,.janela-global button.on{background:var(--ink);color:var(--bg);border-color:var(--ink)}.janela button.limpar-sel{border-color:var(--s2);color:var(--s2);background:var(--sf);font-weight:600}.janela button:disabled{opacity:.35;cursor:default}
.janela-global{margin:8px 0 10px}.janela-global span{font-size:10.5px;letter-spacing:.12em;text-transform:uppercase;color:var(--mut);width:100%;margin-bottom:2px}

/* painel de uma tela */
.slide header{position:relative}.slide header .canto{position:absolute;right:0;top:0}
.btn-mobile{display:inline-block;font-size:12px;padding:5px 11px;border:1px solid var(--ring);border-radius:999px;background:var(--sf);color:var(--ink2);text-decoration:none;letter-spacing:.02em}
.btn-mobile:hover{color:var(--ink);border-color:var(--ink2)}
.slide.painel{padding:20px 40px 16px}.slide.painel header{margin-bottom:6px}.slide.painel h1{font-size:26px}.slide.painel .lede{font-size:13.5px;margin-top:2px}
.strip8{display:grid;grid-template-columns:repeat(8,1fr);gap:8px;margin-bottom:12px}.strip8 .tile{padding:8px 10px;border-radius:10px}.strip8 .tile .l{font-size:11px}.strip8 .tile .v{font-size:19px;margin-top:1px}.strip8 .tile .d{font-size:11px;margin-top:1px}
.pgrid{display:grid;grid-template-columns:1.15fr 1fr 1.05fr;gap:12px;align-items:start}
.pbox{background:var(--sf);border:1px solid var(--ring);border-radius:12px;padding:10px 12px}.pbox h2{font-size:12.5px;margin:0 0 6px;letter-spacing:.02em}.pbox+.pbox{margin-top:10px}
/* Painel: Ibovespa grande + grade 3×2. Seletor (preço/ativo) e chips de janela na mesma linha; caixas da grade com a mesma altura
   (gráfico alinhado embaixo, títulos alinhados na linha); chips desabilitados somem nas caixas estreitas */
.pbox.pib,.pg6>.pbox{padding:8px 12px 4px}.pg2>.pbox,.pg6>.pbox{margin-top:0}.pg2,.pg6{align-items:stretch}.pg6>.pbox{display:flex;flex-direction:column;justify-content:flex-end}
.pib>.lin,.pg6 .lin{display:flex;flex-wrap:wrap;align-items:center;justify-content:flex-end;column-gap:10px;row-gap:3px;margin-bottom:2px}
.pib>.lin>svg,.pg6 .lin>svg{flex:0 0 100%}.pib>.lin>.resol,.pib>.lin>.janela,.pg6 .lin>.resol,.pg6 .lin>.janela{margin:0}
.pg6 .janela{gap:3px}.pg6 .janela button{font-size:10.5px;padding:1px 6px}.pg6 .janela button:disabled{display:none}.pg6 .resol span{margin-right:0}
.pg6 select.ativo{font-size:11px;padding:0 4px}
@media(max-width:1400px){.slide.painel{padding-left:24px;padding-right:24px}.pbox.pib,.pg6>.pbox{padding:6px 8px 3px}
 .pg6 svg .tick,.pg6 svg .reflab,.pg6 svg .endlab{font-size:11.7px}#painel-ibov .tick,#painel-ibov .reflab,#painel-ibov .endlab,#painel-ibov .sub{font-size:12px}}
table.mini{font-size:12.5px}table.mini td,table.mini th{padding:3px 6px}table.mini th{font-size:10.5px}
.sinais{margin:0;padding-left:16px;font-size:12.1px;line-height:1.33}.sinais li{margin:0 0 3px}.sinais b{font-weight:600}
.opiniao{font-size:12.8px;line-height:1.45}.opiniao p{margin:0 0 5px}.opiniao .vazio{color:var(--mut)}
.sparks{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-top:12px}.sparks>div{background:var(--sf);border:1px solid var(--ring);border-radius:12px;padding:8px 10px 4px}
.carimbo{font-size:11px;color:var(--mut)}.carimbo i{display:inline-block;width:7px;height:7px;border-radius:50%;margin:0 4px 0 10px;vertical-align:1px}
.chip{display:inline-block;font-size:11.5px;padding:2px 9px;border-radius:999px;background:var(--chip);color:var(--ink2);border:1px solid var(--ring)}
/* slides */
main{margin-left:232px}
.slide{min-height:100vh;padding:56px 64px 40px;max-width:1760px;display:flex;flex-direction:column;border-bottom:1px solid var(--ring);scroll-margin-top:0}
@media(min-width:1700px){body{font-size:17px}.slide h1{font-size:44px}.slide .lede{font-size:19px;max-width:960px}.slide.painel h1{font-size:30px}.slide.painel .lede{font-size:15px}
 table.mini{font-size:14px}table.mini td,table.mini th{padding:4px 7px}table.mini th{font-size:11.5px}table.compact td{font-size:15px}.sinais{font-size:14px;line-height:1.4}.opiniao{font-size:14.2px}
 .pbox h2{font-size:14px}.strip8 .tile .v{font-size:23px}.strip8 .tile .l,.strip8 .tile .d{font-size:12px}.tile .v{font-size:34px}.tile .l,.tile .d{font-size:13.5px}.note,.legend{font-size:14px}.carimbo{font-size:12.5px}
 .janela button,.janela-global button{font-size:12.5px}.mut{font-size:inherit}}
.slide header{margin-bottom:22px}
.kicker{font-size:11px;letter-spacing:.16em;text-transform:uppercase;color:var(--acc);font-weight:600;margin-bottom:8px}
.slide h1{font-family:var(--f-titulo);font-weight:500;font-size:38px;line-height:1.1;letter-spacing:-.01em;margin:0}
.slide .lede{font-family:var(--f-titulo);font-size:17px;color:var(--ink2);margin:10px 0 0;max-width:760px}
.body{flex:1;display:flex;flex-direction:column;justify-content:center}
.slide footer{margin-top:18px;display:flex;justify-content:space-between;align-items:baseline;gap:16px;font-size:11.5px;color:var(--mut)}
.slide footer .n{font-variant-numeric:tabular-nums}
/* capa */
.cover{justify-content:center}.cover h1{font-size:64px;max-width:760px}.cover .lede{font-size:21px}
.cover .heroes{display:grid;grid-template-columns:repeat(2,1fr);gap:14px;margin-top:8px}
.cover .duo{display:grid;grid-template-columns:1fr 560px;gap:28px;align-items:start}
.cover .duo table.compact td,.cover .duo table.compact th{padding:4px 8px;white-space:nowrap;font-size:12.5px}.cover .duo .panel h2{margin-bottom:6px}
@media(max-width:980px){.cover .duo{grid-template-columns:1fr}}
/* números */
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin-bottom:22px}
.tile{background:var(--sf);border:1px solid var(--ring);border-radius:14px;padding:16px 18px}.tile .l{font-size:12px;color:var(--mut)}.tile .v{font-size:30px;font-weight:600;letter-spacing:-.02em;margin-top:4px;line-height:1.1}.tile .d{font-size:12.5px;color:var(--ink2);margin-top:4px}
.hero .v{font-size:46px;white-space:nowrap}
.tiles.strip{grid-template-columns:repeat(8,1fr);gap:8px}.tiles.strip .tile{padding:12px 12px}.tiles.strip .v{font-size:20px}
.tiles.fltiles{grid-template-columns:repeat(5,1fr);gap:8px;margin:0}.fltiles .tile{padding:5px 10px;border-radius:10px}.fltiles .tile .l{font-size:10.5px}.fltiles .tile .v{font-size:17px;margin-top:0}.fltiles .tile .d{font-size:10.5px;margin-top:1px;line-height:1.3}.fltiles .tile .d .it{white-space:nowrap}
td.varjan{font-weight:600}th.varjan-h{white-space:nowrap}
.painel .tabvar table.mini{font-size:11.5px}.painel .tabvar table.mini td,.painel .tabvar table.mini th{padding:2px 5px}.painel .tabvar table.mini th{font-size:9.5px}
#contas-comp table.mini td,#contas-comp table.mini th{padding:1px 6px;line-height:1.35}#contas-comp .grid2>div{padding:10px 14px 6px}#contas-comp .janela{margin-bottom:3px}
#ciclos-placar table.mini{font-size:13px}#ciclos-placar table.mini td,#ciclos-placar table.mini th{padding:6px 7px}#ciclos-placar table.mini th{font-size:10.5px}
#papeis-ibov table.mini{font-size:11.5px}#papeis-ibov table.mini td,#papeis-ibov table.mini th{padding:2px 6px}#papeis-ibov .tk small{font-size:10px}
#setores-perf tr[data-setor]{cursor:pointer}#setores-perf tr[data-setor]:hover td{background:var(--chip)}#setores-perf .volta{color:var(--acc);text-decoration:none;font-size:11px}
/* painéis e grids */
.panel{background:var(--sf);border:1px solid var(--ring);border-radius:16px;padding:20px 22px}
.panel h2{font-size:14px;margin:0 0 2px;font-weight:600}.panel .sub{color:var(--mut);font-size:12.5px;margin-bottom:10px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:16px}.grid3{display:grid;grid-template-columns:1fr 1fr 1fr;gap:16px}
.grid2>div,.grid3>div{background:var(--sf);border:1px solid var(--ring);border-radius:16px;padding:16px 18px 10px}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums;font-size:14.5px}th,td{padding:11px 10px;text-align:right;border-bottom:1px solid var(--grid);white-space:nowrap}
th{color:var(--mut);font-weight:500;font-size:11.5px;letter-spacing:.06em;text-transform:uppercase}td:first-child,th:first-child{text-align:left}tr:last-child td{border-bottom:0}
table.big td{font-size:17px;padding:14px 10px}table.compact td{font-size:13.5px;padding:7px 10px}
.tk{font-weight:600}.tk small{color:var(--mut);font-weight:400;margin-left:6px}
.up{color:var(--up)}.dn{color:var(--dn)}.mut{color:var(--mut)}
.legend{display:flex;gap:18px;font-size:12.5px;color:var(--ink2);margin:0 0 10px}.legend i{display:inline-block;width:12px;height:12px;border-radius:3px;vertical-align:-1px;margin-right:6px}
svg.chart{width:100%;height:auto;display:block;overflow:visible}svg .grid{stroke:var(--grid);stroke-width:1}svg .axis{stroke:var(--axis);stroke-width:1}
svg .tick{fill:var(--mut);font-size:11px}svg .sub{fill:var(--ink2);font-size:12px;font-weight:600}svg .line{fill:none;stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
svg .dot{stroke:var(--sf);stroke-width:2}svg .cap,svg .endlab{fill:var(--ink2);font-size:11.5px;paint-order:stroke;stroke:var(--sf);stroke-width:3.5px;stroke-linejoin:round}svg .ref{stroke-width:1.5;opacity:.9}svg .rec{fill:var(--mut);opacity:.13}svg .reclab{fill:var(--ink2);font-size:10.5px}svg .reflab{fill:var(--ink2);font-size:11px;paint-order:stroke;stroke:var(--sf);stroke-width:3px}
svg .xh{stroke:var(--axis);stroke-width:1}svg .hdot{stroke:var(--sf);stroke-width:2}svg .hit{cursor:crosshair}svg .bar{cursor:default}
.tip{position:absolute;pointer-events:none;background:var(--ink);color:var(--bg);font-size:12px;padding:5px 8px;border-radius:6px;display:none;white-space:nowrap;z-index:9;line-height:1.35}
.empty{color:var(--mut);padding:24px;text-align:center;border:1px dashed var(--grid);border-radius:8px}.empty.small{padding:12px;font-size:13px}
.novo{font-size:10px;padding:1px 6px;border-radius:999px;background:var(--acc);color:#fff;margin-left:6px;vertical-align:middle}
code{background:var(--chip);padding:1px 5px;border-radius:4px;font-size:12.5px}
.note{font-size:12.5px;color:var(--ink2)}.note li{margin:3px 0}
.formula{font-family:var(--f-titulo);font-size:30px;color:var(--ink);margin:6px 0 18px}
.progress{position:fixed;top:0;left:232px;right:0;height:3px;background:transparent;z-index:6}.progress i{display:block;height:100%;background:var(--acc);width:0}
@media(max-width:980px){.rail{position:static;width:auto;border-right:0;border-bottom:1px solid var(--ring);padding:16px;white-space:nowrap;overflow-x:auto}
 .rail .sec{display:inline-block;margin:0 6px 0 12px}.rail a{display:inline-block}.rail .chip{margin:6px 0}main{margin-left:0}.progress{left:0}
 .slide{padding:32px 16px 28px;min-height:auto}.slide h1{font-size:28px}.cover h1{font-size:40px}.cover .heroes,.tiles.strip{grid-template-columns:1fr 1fr}.grid2,.grid3{grid-template-columns:1fr}.hero .v{font-size:32px}.tile .v{font-size:24px}
 .pgrid{grid-template-columns:1fr!important}.tiles.fltiles{grid-template-columns:1fr 1fr}.pbox,.grid2>div,.grid3>div,.panel{overflow-x:auto;-webkit-overflow-scrolling:touch}.janela,.resol{flex-wrap:wrap;justify-content:flex-start}}
"""

JS = r"""
(function(){
  var ptBR=function(v,d){return v.toLocaleString('pt-BR',{minimumFractionDigits:d,maximumFractionDigits:d});};
  // navegação de slides: trilho ativo por IntersectionObserver, teclado ↑↓/PgUp/PgDn, barra de progresso
  var slides=[].slice.call(document.querySelectorAll('.slide')),links=document.querySelectorAll('.rail a[data-s]'),bar=document.querySelector('.progress i');
  function ativa(id){links.forEach(function(a){a.classList.toggle('on',a.dataset.s===id);});
    var i=slides.findIndex(function(s){return s.id===id;});if(bar)bar.style.width=((i+1)/slides.length*100)+'%';
    var a=document.querySelector('.rail a.on');if(a&&a.scrollIntoView)a.scrollIntoView({block:'nearest'});}
  if('IntersectionObserver' in window){var io=new IntersectionObserver(function(es){es.forEach(function(e){if(e.isIntersecting)ativa(e.target.id);});},{rootMargin:'-45% 0px -45% 0px'});slides.forEach(function(s){io.observe(s);});}
  document.addEventListener('keydown',function(e){if(e.target.tagName==='INPUT')return;var cur=document.querySelector('.rail a.on');var i=cur?slides.findIndex(function(s){return s.id===cur.dataset.s;}):0;
    if(e.key==='ArrowDown'||e.key==='PageDown'||e.key===' '){e.preventDefault();if(slides[i+1])slides[i+1].scrollIntoView();}
    if(e.key==='ArrowUp'||e.key==='PageUp'){e.preventDefault();if(slides[i-1])slides[i-1].scrollIntoView();}});
  if(location.hash){var t=document.getElementById(location.hash.slice(1));if(t)setTimeout(function(){t.scrollIntoView();},50);}else ativa(slides[0]&&slides[0].id);
  // gráficos de linha: renderizador no navegador (seletor de janela) + crosshair
  var MESES=['jan','fev','mar','abr','mai','jun','jul','ago','set','out','nov','dez'];
  function ord(s){var t=String(s).split(' ');var d=t[0].split('-');var o=Math.round(Date.UTC(+d[0],+d[1]-1,+d[2])/86400000)+719163;
    if(t[1]){var hm=t[1].split(':');o+=((+hm[0])*60+(+hm[1]||0))/1440;}return o;}   // "AAAA-MM-DD HH:MM" (intraday) vira fração do dia
  function fmtData(s){s=String(s);var t=s.split(' ');var d=t[0].split('-');return t[1]?(d[2]+'/'+d[1]+' '+t[1]):(d[2]+'/'+d[1]+'/'+d[0]);}
  function ordDate(a,m){return Math.round(Date.UTC(a,m-1,1)/86400000)+719163;}
  function ticks(lo,hi,n){if(hi<=lo)hi=lo+1;var raw=(hi-lo)/n,mag=Math.pow(10,Math.floor(Math.log10(raw)));var step=[1,2,2.5,5,10].map(function(s){return s*mag;}).filter(function(s){return s>=raw;})[0];var out=[];for(var t=Math.ceil(lo/step-1e-9)*step;t<=hi+1e-9;t+=step)out.push(Math.round(t*1e6)/1e6);return out;}
  function num(v,d){return v.toLocaleString('pt-BR',{minimumFractionDigits:d,maximumFractionDigits:d});}
  function esc(s){return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;');}
  // rótulos de fim de linha colocados um a um (mesma regra de _rotulos_livres no Python)
  function trilhas(S,X,Y,gap){return S.map(function(s){var t=[],ant=null;s.pts.forEach(function(p,i){var x=X(s.o[i]),y=Y(p[1]);
      if(i&&ant&&s.o[i]-s.o[i-1]<=gap){var n=Math.max(1,Math.floor(Math.sqrt((x-ant[0])*(x-ant[0])+(y-ant[1])*(y-ant[1]))/4));for(var k=1;k<=n;k++)t.push([ant[0]+(x-ant[0])*k/n,ant[1]+(y-ant[1])*k/n]);}
      else t.push([x,y]);ant=[x,y];});return t;});}
  function rotLivres(labels,refsY,obst,base,esq,dir,tr){var uni=[],vistos=[];labels.slice().sort(function(p,q){return q[0]-p[0];}).forEach(function(l){if(!vistos.some(function(u){return u[2]===l[2]&&Math.abs(u[0]-l[0])<30&&Math.abs(u[1]-l[1])<10;}))uni.push(l);vistos.push(l);});
    uni.sort(function(p,q){return p[1]-q[1];});
    var pos=obst.map(function(o){return o.slice();}),ys=[],xs=[];
    uni.forEach(function(l){var xl=l[0],yl=l[1],w=6.4*l[2].length+2,L=[xl-7-w,xl-7],R=[xl+7,xl+7+w];if(L[0]<esq)L=R;
      var par=function(a,b){return l[3]?[a,b]:[b,a];},c=[];par(yl-8,yl+15).forEach(function(y){c.push([L,y,0]);});c.push([R,yl+4,0]);par(yl-8,yl+15).forEach(function(y){c.push([R,y,0]);});
      for(var k=1;k<6;k++)(function(k){par(yl-8-16*k,yl+15+16*k).forEach(function(y){c.push([L,y,k]);});})(k);
      var cruza=function(x0,x1,y){var n=0;(tr||[]).forEach(function(t){for(var i=0;i<t.length;i++){var px=t[i][0],py=t[i][1];if(px>=x0-1&&px<=x1+1&&py>=y-12&&py<=y+3&&(px-xl)*(px-xl)+(py-yl)*(py-yl)>49){n++;break;}}});return n;};
      var best=null;c.forEach(function(cd,i){var x0=cd[0][0],x1=cd[0][1],y=cd[1];
        if(y-12<0||y>base-2||x1>dir||refsY.some(function(r){return y-12<r&&r<y+3;}))return;
        if(!pos.every(function(p){return p[1]<=x0||p[0]>=x1||p[3]<=y-12||p[2]>=y+3;}))return;
        var nota=Math.min(cruza(x0,x1,y),2)*10+i*2+15*cd[2];if(!best||nota<best[0])best=[nota,x0,x1,y];});
      if(!best)best=[0,L[0],L[1],c[0][1]];pos.push([best[1],best[2],best[3]-12,best[3]+3]);ys.push(best[3]);xs.push(best[2]>xl?[best[1],'start']:[best[2],'end']);});
    return [uni,ys,xs];}
  // rótulos das séries que terminam na borda direita, em coluna na margem (mesma regra de _rotulos_coluna no Python)
  function rotColuna(col,base){var uni=[];col.slice().sort(function(p,q){return p[1]-q[1];}).forEach(function(l){if(!uni.some(function(u){return u[2]===l[2]&&Math.abs(u[1]-l[1])<10;}))uni.push(l);});
    var ys=uni.map(function(l){return l[1]+4;});for(var i=1;i<ys.length;i++)ys[i]=Math.max(ys[i],ys[i-1]+14);
    if(ys.length){var exc=0;ys.forEach(function(y,i){exc+=y-(uni[i][1]+4);});exc/=ys.length;ys=ys.map(function(y){return y-exc;});
      var up=Math.max(0,13-ys[0]),dy=up-Math.max(0,ys[ys.length-1]+up-base);ys=ys.map(function(y){return y+dy;});}
    return [uni,ys];}
  function setupLinhas(svg){
    var data=JSON.parse(svg.querySelector('script.data').textContent);
    var W=data.W,H=data.H,ML=data.ML,MR=data.MR,MT=data.MT,MB=data.MB;
    var corpo=svg.querySelector('.corpo'),hov=svg.querySelector('.hover'),xh=svg.querySelector('.xh'),hds=svg.querySelectorAll('.hdot'),hit=svg.querySelector('.hit');
    var tip=document.getElementById(svg.id+'-tip');var G=null;
    data.series.forEach(function(s){s.o=s.pts.map(function(p){return ord(p[0]);});});
    function render(anos){
      var dmax=Math.max.apply(null,data.series.map(function(s){return s.o[s.o.length-1];}));
      var corte=anos>0?dmax-Math.round(anos*365.25):-Infinity;
      var S=data.series.map(function(s){var pts=[],o=[],first=-1;for(var i=0;i<s.pts.length;i++){if(s.o[i]>=corte){if(first<0)first=i;pts.push(s.pts[i]);o.push(s.o[i]);}}
        // nominal (fluxo acumulado): o 1º ponto da janela é o dia-base (como o fechamento anterior nos gráficos de preço) e vira zero;
        // o fim da linha = soma dos saldos dos dias seguintes (5 d = 5 saldos, igual aos tiles). Em "máx" a base é zero.
        if(data.nominal&&pts.length){var base=first>0?s.pts[first][1]:0;pts=pts.map(function(p){var q=p.slice();q[1]=p[1]-base;return q;});}
        return {n:s.n,cor:s.cor,st:s.st||'',pts:pts,o:o};}).filter(function(s){return s.pts.length;});
      if(!S.length)return;
      var B={};Object.keys(data.bandas||{}).forEach(function(k){B[k]=(data.bandas[k]||[]).filter(function(b){return ord(b[0])>=corte;});});
      var d0=Math.min.apply(null,S.map(function(s){return s.o[0];})),d1=Math.max.apply(null,S.map(function(s){return s.o[s.o.length-1];})),span=Math.max(d1-d0,svg._intraday?0.02:1);   // intraday: eixo cabe em horas; janelas curtas (1 d, 5 d, 21 d) ocupam a largura toda
      var ys=[];S.forEach(function(s){s.pts.forEach(function(p){ys.push(p[1]);});});(data.refs||[]).forEach(function(r){ys.push(r[1]);});Object.keys(B).forEach(function(k){B[k].forEach(function(b){ys.push(b[1],b[2]);});});
      var lo=Math.min.apply(null,ys),hi=Math.max.apply(null,ys);var pad=(hi-lo)*0.08||Math.abs(hi)*0.05||1;lo-=pad;hi+=pad;
      var X=function(o){return ML+(o-d0)/span*(W-ML-MR);},Y=function(v){return MT+(hi-v)/(hi-lo)*(H-MT-MB);};
      var h=[];if(data.titulo)h.push('<text class="sub" x="'+ML+'" y="12">'+esc(data.titulo)+'</text>');
      ticks(lo,hi,4).forEach(function(t){if(t>=lo&&t<=hi)h.push('<line class="grid" x1="'+ML+'" x2="'+(W-MR)+'" y1="'+Y(t).toFixed(1)+'" y2="'+Y(t).toFixed(1)+'"/><text class="tick" x="'+(ML-6)+'" y="'+(Y(t)+4).toFixed(1)+'" text-anchor="end">'+num(Math.abs(t)>1e-9?t:0,Math.abs(t)>=1000?0:data.dec)+'</text>');});
      (data.periodos||[]).forEach(function(p){var a=Math.max(ord(p[0]),d0),b=Math.min(ord(p[1]),d1);if(b<=a)return;   // faixas de período (recessões)
        h.push('<rect class="rec" x="'+X(a).toFixed(1)+'" y="'+MT+'" width="'+(X(b)-X(a)).toFixed(1)+'" height="'+(H-MT-MB)+'"/>');
        if(X(b)-X(a)>=5.6*p[2].length+6)h.push('<text class="reclab" x="'+((X(a)+X(b))/2).toFixed(1)+'" y="'+(MT+11)+'" text-anchor="middle">'+esc(p[2])+'</text>');});
      var D0=new Date((d0-719163)*86400000),D1=new Date((d1-719163)*86400000),a0=D0.getUTCFullYear(),a1=D1.getUTCFullYear();
      if(svg._intraday){var s0i=S[0],dias={};s0i.pts.forEach(function(p,i){var dd=p[0].slice(0,10);if(dias[dd]===undefined)dias[dd]=i;});var nd=Object.keys(dias).length;
        if(nd>1){Object.keys(dias).forEach(function(dd){var i=dias[dd];h.push('<text class="tick" x="'+X(i).toFixed(1)+'" y="'+(H-10)+'" text-anchor="start">'+dd.slice(8)+'/'+dd.slice(5,7)+'</text>');
          if(i>0)h.push('<line class="grid" x1="'+X(i).toFixed(1)+'" x2="'+X(i).toFixed(1)+'" y1="'+MT+'" y2="'+(H-MB)+'" style="stroke-dasharray:2 3"/>');});}
        else{var passoI=Math.max(1,Math.ceil(s0i.pts.length/6));s0i.pts.forEach(function(p,i){if(i%passoI===0)h.push('<text class="tick" x="'+X(i).toFixed(1)+'" y="'+(H-10)+'" text-anchor="middle">'+p[0].slice(11,16)+'</text>');});}}
      else if(a1-a0>=2){var passo=Math.max(1,Math.ceil(38*(a1-a0)/(W-ML-MR)));for(var a=a0;a<=a1;a++){var o=ordDate(a,1);if(o>=d0&&o<=d1&&(a-a0)%passo===0)h.push('<text class="tick" x="'+X(o).toFixed(1)+'" y="'+(H-10)+'" text-anchor="middle">'+a+'</text>');}}
      else if(svg._intraday&&d1-d0<=1.5){var ph=(d1-d0)>0.5?1:0.5;for(var o=Math.ceil(d0*24/ph)*ph/24;o<=d1;o+=ph/24){var hh=Math.round((o-Math.floor(o))*24*2)/2;h.push('<text class="tick" x="'+X(o).toFixed(1)+'" y="'+(H-10)+'" text-anchor="middle">'+String(Math.floor(hh)).padStart(2,'0')+':'+(hh%1?'30':'00')+'</text>');}}   // intraday de um dia: horas
      else if(d1-d0<=45){var passoD=Math.max(1,Math.ceil((d1-d0)/Math.min(8,Math.floor((W-ML-MR)/34))));for(var o=Math.ceil(d0);o<=d1;o+=passoD){var dt=new Date((o-719163)*86400000);h.push('<text class="tick" x="'+X(o).toFixed(1)+'" y="'+(H-10)+'" text-anchor="middle">'+String(dt.getUTCDate()).padStart(2,'0')+'/'+String(dt.getUTCMonth()+1).padStart(2,'0')+'</text>');}}
      else{var nM=Math.max(1,(d1-d0)/30.44),pM=[1,2,3,4,6].filter(function(p){return p*(W-ML-MR)/nM>=28;})[0]||12;   // estreito: pula meses (jan fica)
        for(var a=a0;a<=a1;a++)for(var m=1;m<=12;m++){var o=ordDate(a,m);if(o>=d0&&o<=d1&&(m-1)%pM===0)h.push('<text class="tick" x="'+X(o).toFixed(1)+'" y="'+(H-10)+'" text-anchor="middle">'+MESES[m-1]+(m===1?'/'+String(a).slice(2):'')+'</text>');}}
      var refs=(data.refs||[]).slice().sort(function(p,q){return p[1]-q[1];});var obst=data.titulo?[[ML,ML+5.6*data.titulo.length,0,16]]:[];
      refs.forEach(function(r,i){var abaixo=(i===0&&refs.length>1&&Math.abs(Y(refs[1][1])-Y(r[1]))<16)||(!!data.titulo&&Y(r[1])-15<16);var cor=r[2]||'var(--mut)';
        var esq=cor==='var(--mut)';if(esq)obst.push([ML+2,ML+6+5.6*r[0].length,Y(r[1])+(abaixo?1:-15),Y(r[1])+(abaixo?15:-1)]);
        h.push('<line class="ref" style="stroke:'+cor+'" x1="'+ML+'" x2="'+(W-MR)+'" y1="'+Y(r[1]).toFixed(1)+'" y2="'+Y(r[1]).toFixed(1)+'"/><text class="reflab" x="'+(esq?ML+4:W-MR)+'" y="'+(Y(r[1])+(abaixo?12:-4)).toFixed(1)+'" text-anchor="'+(esq?'start':'end')+'">'+esc(r[0])+(esq?'':' '+(data.pref||'')+num(r[1],data.dec)+(data.suf||''))+'</text>');});
      Object.keys(B).forEach(function(k){var b=B[k],s=S[+k];if(!s||!b.length)return;var ida=b.map(function(p,i){return (i?'L':'M')+X(ord(p[0])).toFixed(1)+','+Y(p[2]).toFixed(1);}).join(' ');var volta=b.slice().reverse().map(function(p){return 'L'+X(ord(p[0])).toFixed(1)+','+Y(p[1]).toFixed(1);}).join(' ');
        h.push('<path d="'+ida+' '+volta+' Z" style="fill:'+s.cor+';opacity:.13;stroke:none"/>');});
      // área sem decomposição (antes dos fechamentos dos papéis) sombreada, e marcador do início da decomposição
      if(svg.dataset.desde&&!svg._intraday){var od=ord(svg.dataset.desde);if(od>d0){var xf=X(Math.min(od,d1));h.push('<rect x="'+ML+'" y="'+MT+'" width="'+(xf-ML).toFixed(1)+'" height="'+(H-MT-MB)+'" style="fill:var(--mut);opacity:.09"/><text class="tick" x="'+(ML+6)+'" y="'+(MT+14)+'" style="fill:var(--mut)">sem decomposição antes de '+svg.dataset.desde.slice(8)+'/'+svg.dataset.desde.slice(5,7)+'/'+svg.dataset.desde.slice(2,4)+'</text>');}}
      // seleção global de datas (1º clique = início, 2º = fim): as mesmas datas em todos os gráficos, com a variação da 1ª série
      var sel=(svg.dataset.nosel||svg._intraday)?{}:(window.__sel||{});var s1=S[0];function idxAte(o){var i=-1;for(var k=0;k<s1.o.length;k++)if(s1.o[k]<=o)i=k;return i;}
      var i0=sel.t0?idxAte(ord(sel.t0)):-1,i1=sel.t1?idxAte(ord(sel.t1)):(sel.t0?s1.o.length-1:-1);
      if(i0>=0&&i1>i0){var xa=X(s1.o[i0]),xb=X(s1.o[i1]);h.push('<rect x="'+xa.toFixed(1)+'" y="'+MT+'" width="'+(xb-xa).toFixed(1)+'" height="'+(H-MT-MB)+'" style="fill:var(--s2);opacity:.07"/>');
        if(data.nominal){   // fluxo: a soma de CADA série na seleção, uma linha por série, na cor da série
          S.forEach(function(s,k){var a=-1,b=-1;for(var q=0;q<s.o.length;q++){if(s.o[q]<=ord(sel.t0))a=q;if(sel.t1?s.o[q]<=ord(sel.t1):true)b=q;}if(a<0||b<=a)return;var dvk=s.pts[b][1]-s.pts[a][1];
            h.push('<text class="tick" x="'+((xa+xb)/2).toFixed(1)+'" y="'+(MT+12+k*12)+'" text-anchor="middle" style="fill:'+s.cor+';font-weight:600">'+esc(s.n)+' '+(dvk>0?'+':'')+num(dvk,data.dec)+(data.suf||'')+'</text>');});}
        else{var v0=s1.pts[i0][1],v1=s1.pts[i1][1],dv=data.suf==='%'?(v1-v0):(v0?(v1/v0-1)*100:0);
          var txt=(dv>0?'+':'')+num(dv,data.suf==='%'?2:1)+(data.suf==='%'?' p.p.':'%');
          h.push('<text class="tick" x="'+((xa+xb)/2).toFixed(1)+'" y="'+(MT+12)+'" text-anchor="middle" style="fill:var(--s2);font-weight:600">'+txt+'</text>');}}
      [[sel.t0,'início',i0],[sel.t1,'fim',sel.t1?i1:-1]].forEach(function(m){if(!m[0]||m[2]<0)return;var ot=s1.o[m[2]];if(ot<d0||ot>d1)return;var xm=X(ot);
        // início embaixo, fim uma linha acima: não se sobrepõem quando o intervalo é curto
        h.push('<line x1="'+xm.toFixed(1)+'" x2="'+xm.toFixed(1)+'" y1="'+MT+'" y2="'+(H-MB)+'" style="stroke:var(--s2);stroke-width:1.2;stroke-dasharray:4 3"/><text class="tick" x="'+(xm+(m[1]==='fim'?-4:4)).toFixed(1)+'" y="'+(H-MB-(m[1]==='fim'?18:6))+'" text-anchor="'+(m[1]==='fim'?'end':'start')+'" style="fill:var(--s2)">'+m[1]+' '+m[0].slice(8)+'/'+m[0].slice(5,7)+'/'+m[0].slice(2,4)+'</text>');});
      var labels=[];
      var gap=data.gap||45;
      S.forEach(function(s){h.push('<path class="line" style="stroke:'+s.cor+(s.st?';'+s.st:'')+'" d="'+s.pts.map(function(p,i){var liga=i&&s.o[i]-s.o[i-1]<=gap&&!(svg._intraday&&String(p[0]).slice(0,10)!==String(s.pts[i-1][0]).slice(0,10));return (liga?'L':'M')+X(s.o[i]).toFixed(1)+','+Y(p[1]).toFixed(1);}).join(' ')+'"/>');
        var last=s.pts[s.pts.length-1],xl=X(s.o[s.o.length-1]),yl=Y(last[1]);h.push('<circle class="dot" cx="'+xl.toFixed(1)+'" cy="'+yl.toFixed(1)+'" r="'+(s.st?2.5:4)+'" style="fill:'+s.cor+'"/>');
        var rec=s.pts.slice(-Math.max(3,Math.floor(s.pts.length/12))).map(function(p){return p[1];});var acima=!(Math.max.apply(null,rec)>last[1]+(hi-lo)*0.04);
        labels.push([xl,yl,(data.pref||'')+num(last[1],data.dec)+(data.suf||''),acima]);});
      labels.sort(function(p,q){return p[1]-q[1];});var ysl=[];
      if(data.coluna){var lim=W-MR-10,rc=rotColuna(labels.filter(function(l){return l[0]>=lim;}),H-MB+4);rc[0].forEach(function(l,i){obst.push([l[0]+9,l[0]+11+6.4*l[2].length,rc[1][i]-12,rc[1][i]+3]);});
        var rr=rotLivres(labels.filter(function(l){return l[0]<lim;}),refs.map(function(r){return Y(r[1]);}),obst,H-MB,ML+2,W-2,trilhas(S,X,Y,gap));
        labels=rc[0].concat(rr[0]);ysl=rc[1].concat(rr[1]);var xsl=rc[0].map(function(l){return [l[0]+9,'start'];}).concat(rr[2]);}
      else if(data.livre){var rl=rotLivres(labels,refs.map(function(r){return Y(r[1]);}),obst,H-MB,ML+2,W-2,trilhas(S,X,Y,gap));labels=rl[0];ysl=rl[1];var xsl=rl[2];}
      else labels.forEach(function(l){var y=l[3]?l[1]-8:l[1]+15;if(data.titulo&&y-12<16)y=l[1]+15;if(ysl.length&&y<ysl[ysl.length-1]+17)y=ysl[ysl.length-1]+17;ysl.push(y);});
      if(!data.livre&&!data.coluna&&ysl.length&&ysl[ysl.length-1]>H-MB-2){var dyl=ysl[ysl.length-1]-(H-MB-2);ysl=ysl.map(function(y){return y-dyl;});}   // pilha acima dos ticks do eixo x
      labels.forEach(function(l,i){var xa=xsl?xsl[i]:[l[0]-7,'end'];h.push('<text class="endlab" x="'+xa[0].toFixed(1)+'" y="'+ysl[i].toFixed(1)+'" text-anchor="'+xa[1]+'">'+esc(l[2])+'</text>');});
      corpo.innerHTML=h.join('');
      G={S:S,d0:d0,span:span,X:X,Y:Y};
      svg._anos=anos;svg._d0=d0;
      if(!svg._intraday)svg.dispatchEvent(new CustomEvent('janela',{bubbles:true,detail:{anos:anos,d0:d0,d1:d1}}));
    }
    hit.addEventListener('mousemove',function(e){if(!G)return;
      var r=svg.getBoundingClientRect();var mx=(e.clientX-r.left)*W/r.width;var o=G.d0+(mx-ML)/(W-ML-MR)*G.span;
      var txt=[],ox=null;
      G.S.forEach(function(s,si){var i=0,best=1e18;for(var k=0;k<s.o.length;k++){var dd=Math.abs(s.o[k]-o);if(dd<best){best=dd;i=k;}}
        if(!s.pts.length||best>G.span*0.02){if(hds[si])hds[si].style.display='none';return;}
        var p=s.pts[i];if(ox===null)ox=s.o[i];
        if(hds[si]){hds[si].style.display='';hds[si].setAttribute('cx',G.X(s.o[i]));hds[si].setAttribute('cy',G.Y(p[1]));}
        txt.push((G.S.length>1?s.n+' ':'')+fmtData(p[0])+' · '+(data.pref||'')+num(p[1],data.dec)+(data.suf||''));
        (data.extras||[]).forEach(function(nm,k){var ex=p[2+k];if(ex!=null)txt.push('<span style="opacity:.75">'+nm+' '+(typeof ex==='number'?num(ex,nm==='n'?0:data.dec)+(nm==='n'?'':(data.suf||'')):ex)+'</span>');});});
      if(ox===null)return;hov.style.display='';xh.setAttribute('x1',G.X(ox));xh.setAttribute('x2',G.X(ox));
      tip.style.display='block';tip.innerHTML=txt.join('<br>');
      var pr=svg.parentNode.getBoundingClientRect();tip.style.left=(e.clientX-pr.left+12)+'px';tip.style.top=(e.clientY-pr.top-30)+'px';});
    hit.addEventListener('mouseleave',function(){hov.style.display='none';tip.style.display='none';});
    // clique num ponto: avisa quem quiser (o Painel usa para explicar o movimento do Ibovespa daquela data até hoje)
    hit.addEventListener('click',function(e){if(!G||!G.S.length||svg.dataset.nosel)return;   // eixo x que não é o calendário (curva do Brent): não entra na seleção
      var r=svg.getBoundingClientRect();var mx=(e.clientX-r.left)*W/r.width;var o=G.d0+(mx-ML)/(W-ML-MR)*G.span;
      var s=G.S[0],i=0,best=1e18;for(var k=0;k<s.o.length;k++){var dd=Math.abs(s.o[k]-o);if(dd<best){best=dd;i=k;}}
      svg.dispatchEvent(new CustomEvent('pontoclique',{bubbles:true,detail:{data:s.pts[i][0],valor:s.pts[i][1]}}));});
    svg._render=render;
    // chips: data-a = anos (0 = máx); data-d = pregões (1, 5, 21); data-ytd = desde o 1º dia do ano
    // a janela começa exatamente no ponto-base (fechamento anterior): 1º ponto desenhado = base; N d = N pontos depois da base
    function anosDoChip(b){var s=data.series[0],o1=s.o[s.o.length-1],last=new Date((o1-719163)*86400000);
      function ate(o){var r=s.o[0];for(var k=0;k<s.o.length;k++){if(s.o[k]<=o)r=s.o[k];else break;}return r;}
      if(b.dataset.d){var n=+b.dataset.d,o0=s.o[Math.max(0,s.o.length-1-n)];return Math.max(o1-o0,0.5)/365.25;}
      if(b.dataset.ytd){var o0y=ate(ordDate(last.getUTCFullYear(),1)-1);return Math.max(o1-o0y,0.5)/365.25;}          // último ponto do ano anterior
      if(b.dataset.mtd){var o0m=ate(ordDate(last.getUTCFullYear(),last.getUTCMonth()+1)-1);return Math.max(o1-o0m,0.5)/365.25;}   // último ponto do mês anterior
      if(b.dataset.m){var o0mm=ate(o1-Math.round((+b.dataset.m)*365.25/12));return Math.max(o1-o0mm,0.5)/365.25;}
      return +b.dataset.a;}
    svg._anosDe=function(ds){return anosDoChip({dataset:ds});};
    // lista de ativos (select.ativo): troca a 1ª série pelo papel escolhido — série embutida em data.alts ou, para os papéis
    // do Ibovespa, no histórico de 5 anos já embutido em #ibov-dados (hist[cod]); mantém a janela atual
    var selA=svg.parentNode.querySelector('select.ativo');
    if(selA){selA.addEventListener('change',function(){var k=selA.value,pts=(data.alts||{})[k];
      if(!pts){try{var ID=window.__ibovDados||(window.__ibovDados=JSON.parse(document.getElementById('ibov-dados').textContent));pts=(ID.hist||{})[k];}catch(e){}}
      if(!pts||!pts.length)return;
      if(data.div&&data.div[k]){var d00=pts[0][0],dv=data.div[k].filter(function(x){return !x[2]||x[2]>=d00;}),out=[];pts.forEach(function(p){var v=null;for(var q=0;q<dv.length;q++){if(dv[q][0]<=p[0])v=dv[q][1];else break;}if(v&&v>0&&p[1]!=null)out.push([p[0],p[1]/v]);});pts=out;if(!pts.length)return;}
      if(data.medref){var vs=pts.map(function(p){return p[1];}).filter(function(v){return v!=null;}).sort(function(a,b){return a-b;});var md=vs[Math.floor(vs.length/2)];data.refs=[['mediana '+num(md,data.dec)+(data.suf||''),md,'var(--mut)']];}
      var s0=data.series[0];data.series=[{n:k,cor:s0.cor,pts:pts,o:pts.map(function(p){return ord(p[0]);})}].concat(data.series.slice(1));
      data.titulo=k+(data.tituloBase?' · '+data.tituloBase:'');render(svg._anos||0);});}
    var chips=svg.parentNode.querySelector('.janela');
    if(chips&&!svg.dataset.nosel){var bl=document.createElement('button');bl.className='limpar-sel';bl.type='button';bl.textContent='✕ seleção';bl.title='Limpa o intervalo selecionado por clique (ou tecle Esc, ou dê duplo clique no gráfico)';
      bl.style.display=(window.__sel&&window.__sel.t0)?'':'none';bl.addEventListener('click',function(ev){ev.stopPropagation();window.__selecionar(null);});chips.appendChild(bl);}
    hit.addEventListener('dblclick',function(){if(!svg.dataset.nosel)window.__selecionar(null);});
    function marca(b){if(!chips)return;chips.querySelectorAll('button:not(.limpar-sel)').forEach(function(x){x.classList.remove('on');});if(b)b.classList.add('on');}
    if(chips)chips.querySelectorAll('button:not(.limpar-sel)').forEach(function(b){b.addEventListener('click',function(){marca(b);
      // saindo do modo "hoje" (intraday) por outro chip: volta à série diária e ao seletor "diário"
      if(svg._intraday&&!b.dataset.hoje){data.series=data._orig||data.series;svg._intraday=false;if(res)res.querySelectorAll('button').forEach(function(x){x.classList.toggle('on',!x.dataset.r);});}
      if(b.dataset.hoje){var alt=(data.resol||{})['1 min'];if(!alt||!alt.length)return;var dd=String(alt[alt.length-1][0]).slice(0,10),dia=alt.filter(function(p){return String(p[0]).slice(0,10)===dd;});
        data._orig=data._orig||data.series;var s0=data._orig[0];
        data.series=[{n:s0.n+' · '+dd.slice(8)+'/'+dd.slice(5,7)+' (1 min)',cor:s0.cor,pts:dia,o:dia.map(function(p,i){return i;})}];
        svg._intraday=true;svg._anosDia=svg._anos;if(res)res.querySelectorAll('button').forEach(function(x){x.classList.toggle('on',x.dataset.r==='1 min');});
        render(0);
        // base = último fechamento diário ANTES do dia mostrado: a decomposição, os setores e a coluna Janela viram "1 d"
        var so=s0.o,k=so.length-1,od=ord(dd);while(k>0&&so[k]>=od)k--;svg._d0=so[k];
        svg.dispatchEvent(new CustomEvent('janela',{bubbles:true,detail:{anos:1/365.25,d0:so[k],d1:od}}));}
      else render(anosDoChip(b));
      // a janela do gráfico do Ibovespa do Painel comanda todos os outros gráficos de linha (mesmo chip; senão o equivalente em anos)
      if(svg.id==='painel-ibov'){var ds={};['d','mtd','ytd','m','a'].forEach(function(k){if(b.dataset[k]!==undefined)ds[k]=b.dataset[k];});if(b.dataset.hoje)ds={d:'1'};
        document.querySelectorAll('.lin svg.chart').forEach(function(o){if(o===svg||!o._render||o.dataset.nosel||o._intraday)return;
          var ch=o.parentNode.querySelector('.janela'),alvo=null;
          if(ch)ch.querySelectorAll('button').forEach(function(x){x.classList.remove('on');var ok=Object.keys(ds).length>0;Object.keys(ds).forEach(function(k){if(x.dataset[k]!==ds[k])ok=false;});['d','mtd','ytd','m','a'].forEach(function(k){if(ds[k]===undefined&&x.dataset[k]!==undefined)ok=false;});if(ok&&!x.disabled)alvo=x;});
          if(alvo)alvo.classList.add('on');
          o._render(o._anosDe(ds));});}});});
    // seletor de resolução (preço: diário / 5 min / 1 min): troca a 1ª série pela alternativa embutida; no intraday, sem chips de janela
    var res=svg.parentNode.querySelector('.resol');
    if(res){data._orig=data.series;res.querySelectorAll('button').forEach(function(b){b.addEventListener('click',function(){res.querySelectorAll('button').forEach(function(x){x.classList.remove('on');});b.classList.add('on');
      var r=b.dataset.r;
      if(!r){data.series=data._orig;svg._intraday=false;if(chips)chips.style.display='';render(svg._anosDia||+(svg.dataset.ini||0));return;}
      var alt=data.resol[r];if(!alt||!alt.length)return;
      var s0=data._orig[0];data.series=[{n:s0.n+' ('+r+')',cor:s0.cor,pts:alt,o:alt.map(function(p,i){return i;})}];   // intraday: x = nº da barra (pula noites e fins de semana)
      svg._intraday=true;svg._anosDia=svg._anos;if(chips)chips.style.display='none';render(0);});});}
    document.addEventListener('selecao',function(){render(svg._anos||0);});
    render(+(svg.dataset.ini||0));
  }
  // setores do Ibovespa: variação por janela (1 d, 5 d, MTD, YTD, 12 m, Janela) com o peso atual da carteira; papéis ao clicar.
  // Usa #ibov-dados (hist de 5 anos por papel, com o último ponto intraday); roda em tempo ocioso como a decomposição.
  var __setoresPerf=function(){var box=document.getElementById('setores-perf'),el=document.getElementById('ibov-dados');if(!box||!el)return;
    var D=window.__ibovDados||(window.__ibovDados=JSON.parse(el.textContent));var cont=box.querySelector('.cont');var estado={setor:null};
    var H={};Object.keys(D.hist||{}).forEach(function(c){H[c]=D.hist[c].map(function(p){return [ord(p[0]),p[1]];});});
    function brd(o){var d=new Date((o-719163)*86400000);return String(d.getUTCDate()).padStart(2,'0')+'/'+String(d.getUTCMonth()+1).padStart(2,'0')+'/'+String(d.getUTCFullYear()).slice(2);}
    function ret(c,o0,o1){var s=H[c];if(!s||s.length<2)return null;var b=null,e=null;for(var i=0;i<s.length;i++){if(s[i][0]<=o0)b=s[i][1];if(o1===null||s[i][0]<=o1)e=s[i][1];}
      if(b===null||e===null||!b)return null;return (e/b-1)*100;}
    function janelas(){var svg=document.getElementById('painel-ibov');var last=0;Object.keys(H).forEach(function(c){var s=H[c];if(s.length&&s[s.length-1][0]>last)last=s[s.length-1][0];});
      var dt=new Date((last-719163)*86400000);var y=dt.getUTCFullYear(),m=dt.getUTCMonth()+1;
      var cal=(D.cal||[]).map(ord).filter(function(o){return o<=last;});var n=cal.length;
      var j=[['1 d',cal[n-2]||last-1,null],['5 d',cal[n-6]||last-7,null],['MTD',ordDate(y,m)-1,null],['YTD',ordDate(y,1)-1,null],['12 m',last-365,null]];
      var sel=window.__sel||{},t0=null,t1=null,rot='';
      if(sel.t0){t0=ord(sel.t0);t1=sel.t1?ord(sel.t1):null;rot=brd(t0)+(t1?' – '+brd(t1):' – hoje');}
      else if(svg&&svg._d0!==undefined){t0=svg._d0;var ch=document.querySelector('.janela[data-for="painel-ibov"] button.on');rot=ch?ch.textContent:'';}
      if(t0!==null)j.push(['Janela'+(rot?' · '+rot:''),t0,t1]);
      return j;}
    function cel(v){return v===null||v===undefined?'<td>—</td>':'<td class="'+(v>0?'up':v<0?'dn':'')+'">'+(v>0?'+':'')+num(v,2)+'%</td>';}
    function render(){var J=janelas();var itens=D.itens||[];
      var cab='<thead><tr><th>'+(estado.setor?'Papel':'Setor')+'</th><th>Peso</th>'+J.map(function(x){return '<th>'+esc(x[0])+'</th>';}).join('')+'</tr></thead>';
      var rows=[];
      if(estado.setor){itens.filter(function(i){return i.setor===estado.setor;}).sort(function(a,b){return b.peso-a.peso;}).forEach(function(i){
          rows.push({k:i.cod,peso:i.peso,r:J.map(function(x){return ret(i.cod,x[1],x[2]);})});});}
      else{var g={};itens.forEach(function(i){var e=g[i.setor]||(g[i.setor]={peso:0,acc:J.map(function(){return [0,0];})});e.peso+=i.peso;
          J.forEach(function(x,k){var r=ret(i.cod,x[1],x[2]);if(r!==null){e.acc[k][0]+=i.peso*r;e.acc[k][1]+=i.peso;}});});
        Object.keys(g).forEach(function(s){rows.push({k:s,peso:g[s].peso,r:g[s].acc.map(function(a){return a[1]?a[0]/a[1]:null;})});});}
      var kj=J.length-1;rows.sort(function(a,b){return (b.r[kj]===null?-1e9:b.r[kj])-(a.r[kj]===null?-1e9:a.r[kj]);});
      var tb=rows.map(function(r){return '<tr '+(estado.setor?'':'data-setor="'+esc(r.k)+'"')+'><td class="tk">'+esc(estado.setor?r.k:((D.abrev||{})[r.k]||r.k))+'</td><td>'+num(r.peso,1)+'%</td>'+r.r.map(cel).join('')+'</tr>';}).join('');
      var volta=estado.setor?'<div style="margin:0 0 3px"><a href="#" class="volta">&larr; setores</a> · <b>'+esc(estado.setor)+'</b> · cada papel do setor (fechamentos B3, sem proventos)</div>':'';
      cont.innerHTML=volta+'<table class="mini" style="width:100%">'+cab+'<tbody>'+tb+'</tbody></table>';}
    box.addEventListener('click',function(e){var v=e.target.closest&&e.target.closest('.volta');if(v){e.preventDefault();estado.setor=null;render();return;}
      var tr=e.target.closest&&e.target.closest('tr[data-setor]');if(tr){estado.setor=tr.dataset.setor;render();}});
    document.addEventListener('janela',function(e){if(e.target&&e.target.id==='painel-ibov')render();});
    document.addEventListener('selecao',function(){render();});
    render();};
  if('requestIdleCallback' in window)requestIdleCallback(__setoresPerf,{timeout:5000});else setTimeout(__setoresPerf,200);

  // coluna "Janela" da tabela de variáveis do Painel: variação de cada variável na janela escolhida nos chips do gráfico
  // do Ibovespa (evento 'janela' do #painel-ibov). Base = último ponto da série completa (embutida no gráfico de detalhe
  // indicado em data-svg) até o início da janela; valor final = o "Último" da tabela.
  (function(){var tds=document.querySelectorAll('td.varjan');if(!tds.length)return;
    function serie(id){var g=document.getElementById(id);if(!g)return null;var sc=g.querySelector('script.data');if(!sc)return null;
      try{var s=JSON.parse(sc.textContent).series[0].pts;return s.map(function(p){return [ord(p[0]),p[1]];});}catch(e){return null;}}
    var cache={};
    function br(o){var dt=new Date((o-719163)*86400000);return String(dt.getUTCDate()).padStart(2,'0')+'/'+String(dt.getUTCMonth()+1).padStart(2,'0')+'/'+String(dt.getUTCFullYear()).slice(2);}
    function atualiza(e){var d0=e.detail.d0;var ch=document.querySelector('.janela[data-for="painel-ibov"] button.on');var rot=ch?ch.textContent:'';
      // seleção por clique no gráfico (1º = início, 2º = fim) tem prioridade sobre os chips: a coluna segue o intervalo marcado
      var sel=window.__sel||{};var t0=sel.t0?ord(sel.t0):null,t1=sel.t1?ord(sel.t1):null;
      if(t0!==null)rot=br(t0)+(t1!==null?' – '+br(t1):' – hoje');
      document.querySelectorAll('th.varjan-h').forEach(function(th){th.textContent='Janela'+(rot?' · '+rot:'');});
      // a janela começa no fechamento anterior do Ibovespa (d0); para cada série, a base é o último ponto ANTES do 1º pregão
      // do Ibovespa dentro da janela (assim S&P/Treasury em YTD partem de 31/12, dia em que a B3 não abre — igual à coluna YTD)
      var ib=cache['painel-ibov']||(cache['painel-ibov']=serie('painel-ibov'));var lim=d0+1;
      if(ib){for(var k=0;k<ib.length;k++)if(ib[k][0]>d0){lim=ib[k][0];break;}}
      // MTD/YTD são de calendário: base = último ponto antes do 1º dia do mês/ano corrente (câmbio cota em feriados)
      if(t0===null&&ch&&(ch.dataset.ytd||ch.dataset.mtd)&&e.detail.d1){var D1=new Date((e.detail.d1-719163)*86400000);lim=ch.dataset.ytd?ordDate(D1.getUTCFullYear(),1):ordDate(D1.getUTCFullYear(),D1.getUTCMonth()+1);}
      if(t0!==null)lim=t0+1;                       // seleção: base = último ponto até a data de início (igual ao gráfico)
      tds.forEach(function(td){var v=parseFloat(td.dataset.v);var taxa=td.dataset.taxa==='1';
        var s=cache[td.dataset.svg]||(cache[td.dataset.svg]=serie(td.dataset.svg));
        if(!s||isNaN(v)){td.textContent='—';td.className='varjan';return;}
        var base=null,bd=null;for(var i=0;i<s.length;i++){if(s[i][0]<lim&&s[i][1]!=null){base=s[i][1];bd=s[i][0];}else if(s[i][0]>=lim)break;}
        if(base===null){base=s[0][1];bd=s[0][0];}
        var vf=v,fd=null;                            // fim = 2º clique: último ponto da série até essa data; senão o "Último" da tabela
        if(t1!==null){vf=null;for(var j=0;j<s.length;j++){if(s[j][0]<=t1&&s[j][1]!=null){vf=s[j][1];fd=s[j][0];}else if(s[j][0]>t1)break;}}
        if(vf===null){td.textContent='—';td.className='varjan';return;}
        var x=taxa?(vf-base):(base?(vf/base-1)*100:null);if(x===null||!isFinite(x)){td.textContent='—';td.className='varjan';return;}
        td.title='de '+br(bd)+' a '+(fd!==null?br(fd):'hoje');
        td.textContent=(x>0?'+':'')+num(x,2)+(taxa?' p.p.':'%');td.className='varjan '+(x>0?'up':x<0?'dn':'');});}
    document.addEventListener('janela',function(e){if(e.target&&e.target.id==='painel-ibov')atualiza(e);});
    document.addEventListener('selecao',function(){var g=document.getElementById('painel-ibov');if(g&&g._d0!==undefined)atualiza({detail:{d0:g._d0}});});
    var g=document.getElementById('painel-ibov');if(g&&g._d0!==undefined)atualiza({detail:{d0:g._d0}});
  })();
  // seleção global de datas: 1º clique em qualquer gráfico de linha = início, 2º = fim (invertidos se vier antes), 3º recomeça
  window.__sel={t0:null,t1:null};
  window.__selecionar=function(d){var s=window.__sel;
    if(!d){s.t0=null;s.t1=null;}
    else if(!s.t0||s.t1){s.t0=d;s.t1=null;}
    else if(d===s.t0)return;
    else if(d<s.t0){s.t1=s.t0;s.t0=d;}
    else s.t1=d;
    document.querySelectorAll('.limpar-sel').forEach(function(b){b.style.display=s.t0?'':'none';});   // botão "✕ seleção" só aparece com seleção ativa
    document.dispatchEvent(new CustomEvent('selecao'));};
  document.addEventListener('keydown',function(e){if(e.key==='Escape')window.__selecionar(null);});   // Esc limpa a seleção em todos os gráficos
  document.addEventListener('pontoclique',function(e){window.__selecionar(e.detail.data);});
  // gráficos do Painel montam já; os demais só quando chegam perto da tela (IntersectionObserver): a página tem 80+ gráficos
  // e ~12 MB de dados embutidos — montar tudo no carregamento travava a rolagem no celular por dezenas de segundos
  var todos=[...document.querySelectorAll('svg.chart[data-x0]')],adiados=[];
  todos.forEach(function(svg){if(svg.closest('#painel'))setupLinhas(svg);else adiados.push(svg);});
  if('IntersectionObserver' in window){var io=new IntersectionObserver(function(es){es.forEach(function(en){if(!en.isIntersecting)return;var s=en.target;io.unobserve(s);if(!s._render)setupLinhas(s);});},{rootMargin:'900px 0px'});
    adiados.forEach(function(s){io.observe(s);});}
  else adiados.forEach(setupLinhas);
  // seletor global (trilho): aplica a janela a todos os gráficos de linha
  document.querySelectorAll('.janela-global button').forEach(function(b){b.addEventListener('click',function(){
    document.querySelectorAll('.janela-global button').forEach(function(x){x.classList.remove('on');});b.classList.add('on');
    var a=+b.dataset.a;document.querySelectorAll('.lin').forEach(function(w){var svg=w.querySelector('svg.chart');var ch=w.querySelector('.janela');if(!svg||!svg._render)return;
      var alvo=null;ch.querySelectorAll('button').forEach(function(x){x.classList.remove('on');if(+x.dataset.a===a&&!x.disabled)alvo=x;});
      if(!alvo)alvo=ch.querySelector('button[data-a="0"]');alvo.classList.add('on');svg._render(+alvo.dataset.a);});});});
  // decomposição do Ibovespa: chips trocam a janela (blocos data-j) dentro do container .dec
  function mostraJ(box,key){box.querySelectorAll('.janela button[data-j]').forEach(function(x){x.classList.toggle('on',x.dataset.j===key);});
    box.querySelectorAll('[data-j]:not(button)').forEach(function(el){el.style.display=el.dataset.j===key?(el.getAttribute('style')||'').indexOf('grid-template')>=0?'grid':'':'none';});}
  document.querySelectorAll('.dec').forEach(function(box){box.querySelectorAll('.janela button[data-j]').forEach(function(b){b.addEventListener('click',function(){mostraJ(box,b.dataset.j);});});});
  // clique no gráfico do Ibovespa (Painel): decomposição daquela data até hoje, calculada aqui com a identidade do índice.
  // Roda em tempo ocioso: o JSON de ~5 MB e o cálculo travavam a thread por segundos no celular; até lá o slot mostra "calculando…"
  var __decompIbov=function(){
    var el=document.getElementById('ibov-dados');if(!el)return;var D=window.__ibovDados||(window.__ibovDados=JSON.parse(el.textContent));
    var box=document.querySelector('.dec');var svg=document.getElementById('painel-ibov');if(!box||!svg)return;
    var ABREV=D.abrev||{};
    function precoEm(cod,d){var h=D.hist[cod]||[];for(var i=h.length-1;i>=0;i--)if(h[i][0]<=d)return h[i][1];return null;}
    function comEx(p){var com=p.com||null,exd=p.ex||null;   // B3: data-com -> ex = pregão seguinte; Yahoo: data ex -> com = pregão anterior
      if(!exd){if(!com)return null;for(var i=0;i<D.cal.length;i++)if(D.cal[i]>com){exd=D.cal[i];break;}}
      else if(!com){for(var i=D.cal.length-1;i>=0;i--)if(D.cal[i]<exd){com=D.cal[i];break;}}
      return exd?[com,exd]:null;}
    function qInicio(it,qt,t0,t){var q=qt,ex=true;(D.prov[it.cod]||[]).forEach(function(p){var ce=comEx(p);if(!ce)return;var com=ce[0],exd=ce[1];
        if(!(t0<exd&&exd<=t))return;
        if(p.fator!=null){var a=(p.acao||'').toUpperCase();if(a.indexOf('BONIFIC')>=0||a.indexOf('DESDOBR')>=0)q=q/(1+p.fator/100);else if(a.indexOf('GRUPAM')>=0&&p.fator)q=q*(p.fator>=1?p.fator:1/p.fator);return;}
        var Dv=p.valor||0,pc=p.pcum||(com?precoEm(it.cod,com):null);if(pc&&pc>Dv&&Dv>0)q=q/(pc/(pc-Dv));else if(Dv>0)ex=false;});
      if(it.classe==='UNT'&&!D.unit[it.cod])ex=false;return [q,ex];}
    function hbar(linhas,W,RH,ML,MR,chaves){var H=8+RH*linhas.length+4,vals=linhas.map(function(l){return l[1];});var lo=Math.min.apply(null,vals.concat([0])),hi=Math.max.apply(null,vals.concat([0])),sp=(hi-lo)||1;
      var X=function(v){return ML+(v-lo)/sp*(W-ML-MR);};var h=['<line class="axis" x1="'+X(0).toFixed(1)+'" x2="'+X(0).toFixed(1)+'" y1="4" y2="'+(H-4)+'"/>'];
      linhas.forEach(function(l,i){var y=8+RH*i,v=l[1],x0=X(Math.min(v,0)),x1=X(Math.max(v,0)),cor=v>=0?'var(--s1)':'var(--dn)';var ds=chaves?' data-setor="'+esc(chaves[i])+'"':'';
        h.push('<text class="tick"'+ds+' style="font-size:10.5px;fill:var(--ink);cursor:pointer" x="'+(ML-6)+'" y="'+(y+RH-4)+'" text-anchor="end">'+esc(l[0])+'</text><rect class="bar"'+ds+' x="'+x0.toFixed(1)+'" y="'+(y+1.5)+'" width="'+Math.max(x1-x0,0.8).toFixed(1)+'" height="'+(RH-3)+'" rx="2" style="fill:'+cor+';cursor:pointer"/>');
        var esq=v<0&&(x0-ML)>=34;h.push('<text class="cap" style="font-size:10px" x="'+((esq?x0-4:x1+4)).toFixed(1)+'" y="'+(y+RH-4)+'" text-anchor="'+(esq?'end':'start')+'">'+(v>0?'+':'')+num(v,2)+'</text>');});
      return '<svg class="chart" viewBox="0 0 '+W+' '+H+'">'+h.join('')+'</svg>';}
    function sinal(v,d,suf){return (v>0?'+':'')+num(v,d)+(suf||'');}
    function cls(v){return v>0?'up':(v<0?'dn':'');}
    function qAvanca(it,qs,s,t0){var q=qs,ex=true;(D.prov[it.cod]||[]).forEach(function(p){var ce=comEx(p);if(!ce)return;var com=ce[0],exd=ce[1];
        if(!(s<exd&&exd<=t0))return;
        if(p.fator!=null){var a=(p.acao||'').toUpperCase();if(a.indexOf('BONIFIC')>=0||a.indexOf('DESDOBR')>=0)q=q*(1+p.fator/100);else if(a.indexOf('GRUPAM')>=0&&p.fator)q=q/(p.fator>=1?p.fator:1/p.fator);return;}
        var Dv=p.valor||0,pc=p.pcum||(com?precoEm(it.cod,com):null);if(pc&&pc>Dv&&Dv>0)q=q*(pc/(pc-Dv));else if(Dv>0)ex=false;});
      if(it.classe==='UNT'&&!D.unit[it.cod])ex=false;return [q,ex];}
    function fotoQuadri(t0){var melhor=null;Object.keys(D.fotos).forEach(function(s){var a=s<t0?s:t0,b=s<t0?t0:s;if(D.rebal.some(function(r){return a<r&&r<=b;}))return;
        var dist=Math.abs(ord(s)-ord(t0));if(melhor===null||dist<melhor[0])melhor=[dist,s];});return melhor?[melhor[1],D.fotos[melhor[1]]]:[null,null];}
    function ibEm(d){for(var i=D.ib.length-1;i>=0;i--)if(D.ib[i][0]<=d)return D.ib[i][1];return null;}
    function precoDesde(cod,d){var h=D.hist[cod]||[];for(var i=0;i<h.length;i++)if(h[i][0]>=d)return h[i][1];return null;}
    // fator que leva o preço em b para a base de ações de a (desdobramento/bonificação multiplica, grupamento n:1 divide):
    // a variação exibida por papel não pode mostrar um desdobramento 1:5 como queda de 80%
    function fatorPreco(cod,a,b){var f=1;(D.prov[cod]||[]).forEach(function(p){if(p.fator==null)return;var ce=comEx(p);if(!ce)return;var exd=ce[1];if(!(a<exd&&exd<=b))return;
        var ac=(p.acao||'').toUpperCase();if(ac.indexOf('BONIFIC')>=0||ac.indexOf('DESDOBR')>=0)f*=1+p.fator/100;else if(ac.indexOf('GRUPAM')>=0&&p.fator)f/=(p.fator>=1?p.fator:1/p.fator);});return f;}
    function varPreco(cod,a,b){var pa=precoEm(cod,a),pb=precoEm(cod,b);return (pa&&pb)?pb*fatorPreco(cod,a,b)/pa-1:0;}
    // ---- decomposição ENCADEADA por quadrimestre: cada papel contribui só enquanto esteve no índice, com a composição
    // vigente em cada trecho; os trechos se encontram no fechamento do dia anterior a cada rebalanceamento (o redutor novo é
    // calibrado para o índice ser contínuo ali), então a soma dos Δ em pontos fecha com o índice mesmo cruzando rebalanceamentos.
    function itemDe(cod){for(var i=0;i<D.itens.length;i++)if(D.itens[i].cod===cod)return D.itens[i];
      var irmao=null;for(var j=0;j<D.itens.length;j++)if(D.itens[j].cod.slice(0,4)===cod.slice(0,4)){irmao=D.itens[j];break;}   // outra classe da mesma empresa (CYRE4 -> CYRE3)
      var cl=cod.slice(4)==='11'?'UNT':(cod.slice(4)==='3'?'ON':'PN');
      return {cod:cod,classe:cl,setor:(D.setor_ex&&D.setor_ex[cod])||(irmao&&irmao.setor)||'Ex-constituintes',peso:0};}
    function ultimoPreco(cod,b){var h=D.hist[cod]||[];for(var i=h.length-1;i>=0;i--)if(h[i][0]<=b)return h[i][0];return null;}
    function diaAntes(d){for(var i=D.cal.length-1;i>=0;i--)if(D.cal[i]<d)return D.cal[i];return null;}
    function decompEncadeada(t0,t){var rs=D.rebal.filter(function(r){return r>t0&&r<=t;});   // sem rebalanceamento: um trecho só
      var inicios=[t0].concat(rs.map(diaAntes)),fins=rs.map(diaAntes).concat([t]);var delta={},exAll=true,faltam=[],v0t=null,n=0,dbg=[],foto1=null;
      for(var k=0;k<inicios.length;k++){var a=inicios[k],b=fins[k];if(!a||!b||a>=b)continue;
        var ref=k===0?a:rs[k-1];var fq=fotoQuadri(ref);if(!fq[0])return null;   // trecho sem fotografia do quadrimestre: não dá para encadear
        var s0=fq[0],foto=fq[1],red=foto.redutor||D.red;var soma0=0;n++;if(!foto1)foto1=s0;
        // saídas no meio do trecho (OPA, incorporação, conversão de classe): o papel contribui até o último fechamento e,
        // dali em diante, o índice redistribui o valor dele nos demais (fator S = valor total / valor dos que ficam)
        var cods=Object.keys(foto.q),ult={},cortes=[];
        cods.forEach(function(cod){var L=ultimoPreco(cod,b);ult[cod]=L;if(L&&L>a&&L<b&&cortes.indexOf(L)<0)cortes.push(L);});
        cortes.sort();var pontos=[a].concat(cortes,[b]),S=1;
        function qEm(it,qs,x){if(s0===x)return [qs,true];if(s0>x)return qInicio(it,qs,x,s0);return qAvanca(it,qs,s0,x);}
        // papéis que saíram ENTRE a fotografia e o início do trecho (fotografia de maio, trecho começando em junho, AXIA6
        // convertida no meio): o índice já redistribuiu o valor deles; o mesmo fator S entra desde o início
        if(s0<a){var antes=[];cods.forEach(function(cod){var L=ult[cod];if(L&&L>s0&&L<a&&antes.indexOf(L)<0)antes.push(L);});antes.sort();
          antes.forEach(function(L){var vt=0,vf=0;cods.forEach(function(cod){if(!ult[cod]||ult[cod]<L)return;var p=precoEm(cod,L);if(!p)return;
            var v=qEm(itemDe(cod),foto.q[cod],L)[0]*p/red;vt+=v;if(ult[cod]>L)vf+=v;});if(vf>0)S*=vt/vf;});}
        var dbgT=[a,b,s0,cortes.slice()];
        for(var j=0;j<pontos.length-1;j++){var x=pontos[j],y=pontos[j+1],vy=0,vyFica=0;
          cods.forEach(function(cod){if(!ult[cod]||ult[cod]<x||(j>0&&ult[cod]===x))return;   // já saiu antes deste subtrecho
            var it=itemDe(cod),qs=foto.q[cod],px=precoEm(cod,x),py=precoEm(cod,y);
            if(!px&&j===0){px=precoDesde(cod,a);if(px)exAll=false;}   // papel novo (classe criada no rebalanceamento): 1º fechamento disponível
            if(!px||!py){if(faltam.indexOf(cod)<0)faltam.push(cod);return;}
            var r1=qEm(it,qs,x),qx=r1[0],ex=r1[1];var r3=qAvanca(it,qx,x,y),qy=r3[0];ex=ex&&r3[1];exAll=exAll&&ex;
            var vx=qx*px/red,vyi=qy*py/red;if(j===0)soma0+=S*vx;delta[cod]=(delta[cod]||0)+S*(vyi-vx);
            vy+=vyi;if(ult[cod]>y||y===b)vyFica+=vyi;});
          if(j===0)dbgT.push(soma0/ibEm(a)-1);if(y<b&&vyFica>0)S*=vy/vyFica;else dbgT.push(S*vy/ibEm(b)-1);}
        dbg.push(dbgT);if(k===0)v0t=soma0;}
      window.__ibovEncDbg=dbg;
      if(!v0t)return null;
      var pap=Object.keys(delta).map(function(cod){var it=itemDe(cod);return [cod,it.setor,it.peso||0,varPreco(cod,t0,t),delta[cod]/v0t*100];});
      return {pap:pap,exAll:exAll,faltam:faltam,n:n,foto:foto1};}
    function decomp(t0c,t1c){var cal=D.cal,t=cal[cal.length-1],t0=null;for(var i=cal.length-1;i>=0;i--)if(cal[i]<=t0c){t0=cal[i];break;}
      if(t1c){for(var i2=cal.length-1;i2>=0;i2--)if(cal[i2]<=t1c){t=cal[i2];break;}}
      if(!t0||t0>=t)return null;
      var enc=decompEncadeada(t0,t);
      if(enc){var pap=enc.pap;var set={};pap.forEach(function(p){var s=set[p[1]]||(set[p[1]]=[0,0]);s[0]+=p[2];s[1]+=p[4];});
        var lst=Object.keys(set).map(function(k){return [k,set[k][0],set[k][1]];}).sort(function(a,b){return b[2]-a[2];});
        var soma=pap.reduce(function(a,p){return a+p[4];},0);var ib0=null,ibt=null;for(var i=D.ib.length-1;i>=0;i--){if(ibt===null&&D.ib[i][0]<=t)ibt=D.ib[i][1];if(D.ib[i][0]<=t0){ib0=D.ib[i][1];break;}}
        var indice=(ib0&&ibt)?(ibt/ib0-1)*100:null;pap.sort(function(a,b){return b[4]-a[4];});
        return {t0:t0,t:t,setores:lst,papeis:pap,soma:soma,indice:indice,erro:indice===null?null:soma-indice,faltam:enc.faltam,
          metodo:(enc.exAll?'exato':'quase exato (units/proventos aprox.)')+(enc.n>1?' · encadeado em '+enc.n+' trechos de carteira':' · fotografia '+br(enc.foto))};}
      if(t!==cal[cal.length-1])return null;   // sem fotografia e fim no passado: a carteira atual não serve
      var fq=fotoQuadri(t0),s0=fq[0],foto0=fq[1];var cruza=D.rebal.some(function(r){return t0<r&&r<=t;})&&!foto0;var exato=!!foto0||!cruza;
      var redT=D.red||1,red0=(foto0&&foto0.redutor)||redT,pap=[],v0t=0,vtt=0,exAll=exato,faltam=[];
      if(foto0&&s0!==t0&&(s0<t0?s0:t0)<D.prov_ini)exAll=false;
      var atuais={};D.itens.forEach(function(it){atuais[it.cod]=1;});
      D.itens.forEach(function(it){var pt=precoEm(it.cod,t),p0=precoEm(it.cod,t0);if(!pt||(!p0&&!foto0)){faltam.push(it.cod);return;}var w=it.peso/100,qt=it.q||0;
        if(exato&&qt){var q0,ex=true;
          if(foto0){var qs=foto0.q[it.cod];if(qs==null||!p0){q0=0;p0=p0||0;}else if(s0===t0)q0=qs;else if(s0>t0){var r1=qInicio(it,qs,t0,s0);q0=r1[0];ex=r1[1];}else{var r2=qAvanca(it,qs,s0,t0);q0=r2[0];ex=r2[1];}}
          else{var r=qInicio(it,qt,t0,t);q0=r[0];ex=r[1];}
          exAll=exAll&&ex;var v0=q0*p0/red0,vt=qt*pt/redT;v0t+=v0;vtt+=vt;pap.push([it.cod,it.setor,it.peso,p0?varPreco(it.cod,t0,t):0,v0,vt]);}
        else{var rr=varPreco(it.cod,t0,t);pap.push([it.cod,it.setor,it.peso,rr,null,w*rr*100]);}});
      if(foto0){Object.keys(foto0.q).forEach(function(cod){if(atuais[cod])return;var p0=precoEm(cod,t0),v0=null;
        if(p0)v0=foto0.q[cod]*p0/red0;else if(foto0.peso&&foto0.peso[cod]!=null&&ibEm(s0)){v0=foto0.peso[cod]/100*ibEm(s0);exAll=false;}
        if(v0===null)return;v0t+=v0;pap.push([cod,'Saíram do índice',0,-1,v0,0]);});}
      var replica=null;if(exato&&v0t>0){pap=pap.map(function(p){return [p[0],p[1],p[2],p[3],(p[5]-p[4])/v0t*100];});replica=(vtt/v0t-1)*100;}else pap=pap.map(function(p){return [p[0],p[1],p[2],p[3],p[5]];});
      var set={};pap.forEach(function(p){var s=set[p[1]]||(set[p[1]]=[0,0]);s[0]+=p[2];s[1]+=p[4];});
      var lst=Object.keys(set).map(function(k){return [k,set[k][0],set[k][1]];}).sort(function(a,b){return b[2]-a[2];});
      var soma=pap.reduce(function(a,p){return a+p[4];},0);var ib0=null,ibt=null;for(var i=D.ib.length-1;i>=0;i--){if(ibt===null&&D.ib[i][0]<=t)ibt=D.ib[i][1];if(D.ib[i][0]<=t0){ib0=D.ib[i][1];break;}}
      var indice=(ib0&&ibt)?(ibt/ib0-1)*100:null;pap.sort(function(a,b){return b[4]-a[4];});
      return {t0:t0,t:t,setores:lst,papeis:pap,soma:soma,indice:indice,erro:indice===null?null:soma-indice,faltam:faltam,
        metodo:exato?((exAll?'exato':'quase exato (units/proventos aprox.)')+(foto0?' · fotografia '+br(s0):'')):'aprox. (cruza rebalanceamento sem fotografia)'};}
    function br(d){return d.slice(8)+'/'+d.slice(5,7)+'/'+d.slice(2,4);}
    function render(j){var sel=window.__sel||{};
      var dica=sel.t0?' · <a href="#" data-limpar="1" style="color:var(--acc)">limpar datas</a>':' · <span style="opacity:.8">clique no gráfico: 1º = início, 2º = fim</span>';
      var cab='<div class="mut" style="font-size:11px;margin:0 0 4px">De '+br(j.t0)+' a '+br(j.t)+': Ibovespa '+(j.indice===null?'—':sinal(j.indice,2,'%'))+' · soma '+sinal(j.soma,2,' p.p.')+' · erro '+(j.erro===null?'—':sinal(j.erro,2,' p.p.'))+' · '+j.metodo+(j.faltam.length?' · sem preço na data: '+j.faltam.join(', '):'')+(j.nota?' · '+j.nota:'')+dica+'</div>';
      var rhS=11;
      var vs=cab+hbar(j.setores.map(function(s){return [ABREV[s[0]]||s[0],s[2]];}),430,rhS,104,44,j.setores.map(function(s){return s[0];}));
      window.__ibovClique=j;
      // agrupa classes da mesma empresa e escolhe os nomes: mínimo 4, todo nome ≥ 0,5 p.p., máximo 8
      var g={};j.papeis.forEach(function(p){var k=p[0].slice(0,4);var e=g[k]||(g[k]={cls:[],setor:p[1],peso:0,wr:0,x:0});e.cls.push(p[0].slice(4));e.peso+=p[2];e.wr+=p[2]*p[3];e.x+=p[4];});
      var emp=Object.keys(g).map(function(k){var e=g[k];return [k+(e.cls.length>1?e.cls.sort().join('+'):e.cls[0]),e.setor,e.peso,e.peso?e.wr/e.peso:0,e.x];}).sort(function(a,b){return b[4]-a[4];});
      var pos=emp.filter(function(e){return e[4]>0;}),neg=emp.filter(function(e){return e[4]<0;}).reverse();
      function corta(l){var n=Math.max(4,l.filter(function(e){return Math.abs(e[4])>=0.5;}).length);return l.slice(0,Math.min(n,5));}
      var top=corta(pos),bot=corta(neg);var sum=function(l){return l.reduce(function(a,e){return a+e[4];},0);};
      var tp=sum(pos),tn=sum(neg),sp=sum(top),sn=sum(bot);
      var cabE='<div class="mut" style="font-size:10.5px;margin:0 0 4px">Mostrados: '+sinal(sp,2)+' de '+sinal(tp,2)+' p.p. (puxaram) e '+num(sn,2)+' de '+num(tn,2)+' (seguraram) = '+((tp||tn)?num((Math.abs(sp)+Math.abs(sn))/(Math.abs(tp)+Math.abs(tn))*100,0):'—')+'% do movimento bruto. Classes da mesma empresa somadas.</div>';
      function tab(l,tit){return '<table class="mini"><thead><tr><th>'+tit+'</th><th>Var.</th><th>p.p.</th></tr></thead><tbody>'+l.map(function(p){var v=p[1]==='Saíram do índice'?'<span class="mut">saiu</span>':'<span class="'+cls(p[3])+'">'+sinal(p[3]*100,1,'%')+'</span>';return '<tr><td class="tk">'+p[0]+'</td><td>'+v+'</td><td class="'+cls(p[4])+'">'+sinal(p[4],2)+'</td></tr>';}).join('')+'</tbody></table>';}
      var vp=cabE+'<div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">'+tab(top,'Puxaram')+tab(bot,'Seguraram')+'</div>';
      conteudo('setores',vs);conteudo('papeis',vp);}
    function conteudo(slot,html){var sl=box.querySelector('[data-slot="'+slot+'"]');var h2=sl.querySelector('h2');sl.innerHTML='';if(h2)sl.appendChild(h2);var d=document.createElement('div');d.innerHTML=html;sl.appendChild(d);}
    function aviso(txt){conteudo('setores','<div class="mut" style="font-size:11.5px">'+txt+'</div>');conteudo('papeis','');}
    // a decomposição segue a janela do gráfico: começa no 1º pregão dentro da janela (ou no ponto clicado, se houver)
    function decompJanela(){var cal=D.cal,t=cal[cal.length-1];var d0=svg._d0;var ini=null,sel=window.__sel||{},nota=null;
      // início = data selecionada (1º clique) se estiver dentro da janela; senão o último pregão até o começo da janela
      // (MTD parte do fechamento do mês anterior, YTD do ano anterior); antes dos fechamentos dos papéis, o 1º disponível.
      // fim = 2º clique (ou o último pregão)
      if(sel.t0&&ord(sel.t0)>=d0)ini=sel.t0;else{for(var i=cal.length-1;i>=0;i--)if(ord(cal[i])<=d0){ini=cal[i];break;}if(!ini)ini=cal[0];}
      if(ini<cal[0]){nota='sem fechamentos dos papéis antes de '+br(cal[0])+'; decomposição desde essa data';ini=cal[0];}
      var fim=sel.t1&&sel.t1<t?sel.t1:t;
      if(!ini||ini>=fim){aviso('Escolha um fim depois do início ('+br(ini)+').');return;}
      var j=decomp(ini,fim);if(!j){aviso('Sem decomposição para este intervalo (sem fotografia da carteira).');return;}
      if(ord(cal[0])>d0&&!sel.t0)nota='a janela começa antes dos fechamentos dos papéis; decomposição desde '+br(cal[0]);
      if(nota)j.nota=nota;
      render(j);}
    svg.addEventListener('janela',function(){decompJanela();});
    box.addEventListener('click',function(e){var el=e.target.closest&&e.target.closest('[data-limpar]');if(!el)return;e.preventDefault();window.__selecionar(null);});
    // clique num setor (barra ou rótulo): desce do setor para as empresas, na janela ativa
    box.addEventListener('click',function(e){var el=e.target.closest&&e.target.closest('[data-setor]');if(!el)return;var setor=el.dataset.setor;
      var j=window.__ibovClique;if(!j)return;
      // classes da mesma empresa somadas (BBDC3+4), como na tabela principal: peso somado, variação ponderada pelo peso
      var gs={};j.papeis.filter(function(p){return p[1]===setor;}).forEach(function(p){var k=p[0].slice(0,4);var e=gs[k]||(gs[k]={cls:[],peso:0,wr:0,x:0});e.cls.push(p[0].slice(4));e.peso+=p[2];e.wr+=p[2]*p[3];e.x+=p[4];});
      var pap=Object.keys(gs).map(function(k){var e=gs[k];return [k+(e.cls.length>1?e.cls.sort().join('+'):e.cls[0]),setor,e.peso,e.peso?e.wr/e.peso:0,e.x];}).sort(function(a,b){return b[4]-a[4];});var soma=pap.reduce(function(a,p){return a+p[4];},0);
      // desce do setor para as empresas: o gráfico de setores dá lugar às barras dos papéis do setor, na mesma caixa
      var cabS='<div class="mut" style="font-size:11px;margin:0 0 4px"><a href="#" data-volta="1" style="color:var(--acc)">&larr; setores</a> · <b style="color:var(--ink)">'+esc(setor)+'</b> · '+pap.length+' papéis · '+sinal(soma,2,' p.p.')+' de '+br(j.t0)+' a '+br(j.t)+'</div>';
      var rh=pap.length>14?11:13;var gS=hbar(pap.map(function(p){return [p[0],p[4]];}),430,rh,104,44);
      conteudo('setores',cabS+gS);
      // e a caixa "quem puxou" lista os mesmos papéis com peso e variação
      var rows=pap.map(function(p){return '<tr><td class="tk">'+p[0]+'</td><td>'+num(p[2],2)+'%</td><td class="'+cls(p[3])+'">'+sinal(p[3]*100,1,'%')+'</td><td class="'+cls(p[4])+'">'+sinal(p[4],2)+'</td></tr>';});
      var metade=Math.ceil(rows.length/2);function tb(r){return '<table class="mini"><thead><tr><th>Papel</th><th>Peso</th><th>Var.</th><th>p.p.</th></tr></thead><tbody>'+r.join('')+'</tbody></table>';}
      conteudo('papeis','<div class="mut" style="font-size:11px;margin:0 0 4px">'+esc(setor)+' · cada papel do setor</div><div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">'+tb(rows.slice(0,metade))+(rows.length>metade?tb(rows.slice(metade)):'')+'</div>');
      box.querySelector('[data-volta]').addEventListener('click',function(ev){ev.preventDefault();render(j);});
      e.preventDefault();});
    // o clique num ponto (deste ou de qualquer gráfico) entra na seleção global; cada gráfico se redesenha e o do Ibovespa
    // dispara 'janela', que refaz a decomposição para o intervalo selecionado
    if(svg._d0!==undefined)decompJanela();   // o gráfico já foi desenhado antes deste bloco existir
  };
  if('requestIdleCallback' in window)requestIdleCallback(__decompIbov,{timeout:4000});else setTimeout(__decompIbov,120);
  // tooltip simples em barras/pontos
  var t=document.createElement('div');t.className='tip';document.body.appendChild(t);
  document.querySelectorAll('[data-tip]').forEach(function(el){
    el.addEventListener('mousemove',function(e){t.style.display='block';t.textContent=el.dataset.tip;t.style.left=(e.pageX+12)+'px';t.style.top=(e.pageY-30)+'px';});
    el.addEventListener('mouseleave',function(){t.style.display='none';});});
})();
"""

PAGE = """<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Monitor de Cobertura</title>
<style>/*FONTS*/</style>
<style>/*CSS*/</style></head><body>
<nav class="rail" aria-label="Seções"><p class="brand">Monitor de Cobertura<small>Ferreira Lavourinha · book FL</small></p><span class="chip">v/*VERSAO*/ · /*DATA*/</span>
<div class="janela-global"><span>Janela dos gráficos</span><button data-a="1">1a</button><button data-a="2">2a</button><button data-a="3">3a</button><button data-a="5">5a</button><button data-a="10">10a</button><button data-a="0" class="on">máx</button></div>
/*RAIL*/
</nav><div class="progress"><i></i></div>
<main>
/*SLIDES*/
</main><script>/*JS*/</script></body></html>"""

_N = {"n": 0}


def versao() -> str:
    """Versão = config.VERSAO (maior) + número de commits + hash curto: muda a cada commit (inclusive os do bot no GitHub),
    então dá para saber exatamente qual build está no ar. Sem git, cai em config.VERSAO."""
    import subprocess
    try:
        n = subprocess.run(["git", "rev-list", "--count", "HEAD"], capture_output=True, text=True, cwd=config.RAIZ, timeout=20).stdout.strip()
        h = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=config.RAIZ, timeout=20).stdout.strip()
        return f"{config.VERSAO.split('.')[0]}.{n} · {h}" if n and h else config.VERSAO
    except Exception:
        return config.VERSAO


def carimbo_build() -> str:
    """Data e hora do build em Brasília (o GitHub Actions roda em UTC)."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/Sao_Paulo")).strftime("%d/%m/%Y %H:%M")
    except Exception:
        return datetime.now().strftime("%d/%m/%Y %H:%M")


def slide(sec: str, sid: str, titulo: str, corpo: str, lede: str = "", nota: str = "", cls: str = "", canto: str = "") -> tuple[str, str]:
    """Um slide da apresentação. Devolve (html, item do trilho). `canto` = HTML fixado no canto superior direito do cabeçalho."""
    _N["n"] += 1
    n = _N["n"]
    html = f'''<section class="slide {cls}" id="{sid}" data-sec="{sec}">
<header><div class="kicker">{sec} · {n:02d}</div><h1>{titulo}</h1>{f'<p class="lede">{lede}</p>' if lede else ''}{f'<div class="canto">{canto}</div>' if canto else ''}</header>
<div class="body">{corpo}</div>
<footer><span>{nota}</span><span class="n">{n:02d}</span></footer></section>'''
    return html, f'<a href="#{sid}" data-s="{sid}">{titulo}</a>'


# ------------------------------------------------------------------------------------ cobertura · comparativo (web)
# 11/12/2026: a tabela comparativa da cobertura (cobertura_web.py, laptop) entra CIFRADA, como a aba Cobertura do celular:
# rating, alvo e estimativa são research das casas e o site é público. Aqui só o texto cifrado, a trava e o JS que decifra
# (WebCrypto, mesma senha e mesma chave de localStorage do celular), ordena por coluna e filtra por setor.
COBW_CSS = r"""
.cobw-tiles{grid-template-columns:repeat(6,1fr);margin-bottom:14px}.cobw-tiles .tile{padding:12px 14px}.cobw-tiles .tile .v{font-size:24px}.cobw-tiles .tile .l,.cobw-tiles .tile .d{font-size:11.5px}
.cobw-tiles .tile .d{text-wrap:balance}.cobw-tiles .tile .d .it{white-space:nowrap}
.cobw-bar{display:flex;gap:6px 16px;align-items:center;flex-wrap:wrap;margin:0 0 10px}.cobw-bar .resol{display:flex;gap:4px;flex-wrap:wrap;margin:0}.cobw-bar .mut{font-size:12px}
.cobw-wrap{padding:6px 12px 8px;overflow-x:auto}
table.cobw{font-size:12.5px}table.cobw td,table.cobw th{padding:4px 6px}table.cobw th{font-size:10px;letter-spacing:.04em;cursor:pointer;user-select:none}
table.cobw th.l,table.cobw td.l{text-align:left}table.cobw th:hover{color:var(--ink)}
table.cobw tr.grp th{cursor:default;text-align:center;border-bottom:0;padding:4px 7px 0;color:var(--ink2);text-transform:none;letter-spacing:0;font-size:11px}
table.cobw tr.grp th+th{border-left:1px solid var(--grid)}
table.cobw th.asc::after{content:" \25B2";font-size:8px}table.cobw th.desc::after{content:" \25BC";font-size:8px}
/* colunas numéricas: a seta fica pendurada à direita do rótulo, fora do fluxo, e a coluna não muda de largura ao ordenar (right = padding lateral do th menos 1px) */
table.cobw th:not(.l){position:relative}table.cobw th:not(.l).asc::after,table.cobw th:not(.l).desc::after{position:absolute;top:0;bottom:0;right:5px;transform:translateX(100%);display:flex;align-items:center;font-size:7px}
table.cobw th:not(.l).asc::after{content:"\25B2"}table.cobw th:not(.l).desc::after{content:"\25BC"}
table.cobw tbody tr:hover{background:var(--chip)}table.cobw .tk small{font-size:11px}
table.cobw i.ext{font-style:normal;font-size:9px;letter-spacing:.04em;text-transform:uppercase;color:var(--mut);border:1px solid var(--ring);border-radius:4px;padding:0 4px;margin-left:5px;vertical-align:1px}
table.cobw i.hj{display:inline-block;width:6px;height:6px;border-radius:50%;background:var(--s2);margin-left:4px;vertical-align:1px}
/* selo JPM e ponto "relatório hoje" vão para a esquerda do número (direction:rtl só na célula que tem o selo): os números da coluna ficam alinhados à direita */
table.cobw td:not(.tk):has(>i){direction:rtl}table.cobw td:not(.tk)>i.ext{display:inline-block;margin:0 5px 0 0;line-height:1.3}table.cobw td:not(.tk)>i.hj{margin:0 4px 0 0}
.modo-a .cobw-m-r,.modo-r .cobw-m-a{display:none}
/* nas células, o modo inativo segue contando na largura (altura zero): a coluna não pula ao trocar α vs índice / retorno total */
table.cobw td>.cobw-m-a,table.cobw td>.cobw-m-r{display:block}table.cobw.modo-a td>.cobw-m-r,table.cobw.modo-r td>.cobw-m-a{height:0;overflow:hidden;visibility:hidden}
.fx{display:inline-block;position:relative;width:64px;height:4px;border-radius:2px;background:var(--axis);vertical-align:middle}
.fx i{position:absolute}.fx i.m{top:-3px;width:2px;height:10px;margin-left:-1px;background:var(--mut)}.fx i.h{top:-2px;width:8px;height:8px;margin-left:-4px;border-radius:50%;background:var(--s1);box-shadow:0 0 0 2px var(--sf)}
.sc{display:inline-block;min-width:36px;text-align:center;padding:1px 7px;border-radius:999px;font-weight:600}
.sc.sp{background:rgba(30,122,60,.14);color:var(--up)}.sc.sn{background:rgba(191,58,47,.13);color:var(--dn)}.sc.s0{background:var(--chip);color:var(--ink2)}
.trava-w[hidden]{display:none}.trava-w{max-width:460px;display:flex;flex-direction:column;gap:10px;font-size:14px}.trava-w p{margin:0;color:var(--ink2)}
.trava-w input[type=password]{font:inherit;padding:9px 12px;border:1px solid var(--axis);border-radius:10px;background:var(--bg);color:var(--ink)}
.trava-w label{font-size:12.5px;color:var(--ink2)}.trava-w button{font:inherit;align-self:flex-start;padding:7px 18px;border-radius:999px;border:1px solid var(--s1);background:var(--s1);color:#fff;cursor:pointer}
.trava-w .erro{color:var(--dn)}button.link{font:inherit;font-size:12px;background:none;border:0;padding:0;color:var(--mut);text-decoration:underline;cursor:pointer}
.flag-new{display:inline-block;font-family:var(--f-corpo);font-size:10.5px;font-weight:600;letter-spacing:.04em;text-transform:uppercase;color:#1c6b45;background:#e7f5ec;border:1px solid rgba(47,158,99,.35);border-radius:999px;padding:1px 8px 1px 7px;margin-left:10px;vertical-align:middle;line-height:1.5}
.flag-new::before{content:"";display:inline-block;width:6px;height:6px;border-radius:50%;background:#2f9e63;margin-right:5px;vertical-align:1px;animation:newpulse 1.6s ease-in-out infinite}
.rail .flag-new{font-size:9px;padding:0 6px;margin-left:6px}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]) .flag-new{color:#8fd9ae;background:rgba(47,158,99,.16);border-color:rgba(47,158,99,.45)}}
:root[data-theme="dark"] .flag-new{color:#8fd9ae;background:rgba(47,158,99,.16);border-color:rgba(47,158,99,.45)}
@keyframes newpulse{0%,100%{opacity:1}50%{opacity:.35}}@media (prefers-reduced-motion:reduce){.flag-new::before{animation:none}}
@media (max-width:1700px){table.cobw{font-size:12px}table.cobw td,table.cobw th{padding:4px 4px}table.cobw .tk small{display:none}.fx{width:44px}.sc{min-width:30px;padding:1px 5px}table.cobw th:not(.l).asc::after,table.cobw th:not(.l).desc::after{right:3px}}
@media (max-width:1500px){.cobw-tiles{grid-template-columns:repeat(3,1fr)}}
"""

COBW_JS = r"""<script>
(function(){
  /* selo "novo": some sozinho 10 dias depois de data-since */
  document.querySelectorAll('.flag-new[data-since]').forEach(function(e){var m=e.dataset.since.split('-');
    if((Date.now()-new Date(+m[0],m[1]-1,+m[2]))/864e5>10)e.remove();});
  var f=document.getElementById('cobw-trava'),bl=document.getElementById('cobw-blob');if(!f||!bl)return;
  var blob=JSON.parse(bl.textContent),corpo=document.getElementById('cobw-corpo'),rod=document.getElementById('cobw-rodape');
  function b64(s){var r=atob(s),u=new Uint8Array(r.length);for(var i=0;i<r.length;i++)u[i]=r.charCodeAt(i);return u;}
  async function abre(senha){
    var base=await crypto.subtle.importKey('raw',new TextEncoder().encode(senha),'PBKDF2',false,['deriveKey']);
    var k=await crypto.subtle.deriveKey({name:'PBKDF2',salt:b64(blob.sal),iterations:blob.iter,hash:'SHA-256'},base,{name:'AES-GCM',length:256},false,['decrypt']);
    return new TextDecoder().decode(await crypto.subtle.decrypt({name:'AES-GCM',iv:b64(blob.iv)},k,b64(blob.ct)));
  }
  function liga(){
    var t=document.getElementById('cobw-t');if(!t)return;
    var tb=t.tBodies[0],ths=[].slice.call(t.tHead.rows[t.tHead.rows.length-1].cells),modo='a',atual={i:-1,dir:-1};
    function val(td,hz){var v=td.getAttribute(hz?'data-'+modo:'data-v');if(v===null||v==='')return null;return isNaN(+v)?v:+v;}
    function ordena(i,dir){var hz=/^h\d$/.test(ths[i].dataset.k),rows=[].slice.call(tb.rows);
      rows.sort(function(x,y){var a=val(x.cells[i],hz),b=val(y.cells[i],hz);
        if(a===null&&b===null)return 0;if(a===null)return 1;if(b===null)return -1;
        if(typeof a==='string'||typeof b==='string')return dir*String(a).localeCompare(String(b),'pt-BR');return dir*(a-b);});
      rows.forEach(function(r){tb.appendChild(r);});
      ths.forEach(function(h,j){h.classList.toggle('asc',j===i&&dir>0);h.classList.toggle('desc',j===i&&dir<0);});atual={i:i,dir:dir};}
    ths.forEach(function(h,i){if(h.dataset.k==='score'){h.classList.add('desc');atual={i:i,dir:-1};}
      h.addEventListener('click',function(){ordena(i,atual.i===i?-atual.dir:(h.classList.contains('l')?1:-1));});});
    var cont=document.getElementById('cobw-n');
    function filtra(s){var n=0;[].forEach.call(tb.rows,function(r){var ok=!s||(s==='@ext'?r.dataset.ext==='1':r.dataset.setor===s);r.hidden=!ok;if(ok)n++;});
      if(cont)cont.textContent=n+(n===1?' papel':' papéis');}
    document.querySelectorAll('#cobw-set button').forEach(function(b){b.addEventListener('click',function(){
      document.querySelectorAll('#cobw-set button').forEach(function(x){x.classList.toggle('on',x===b);});filtra(b.dataset.set);});});
    document.querySelectorAll('#cobw-modo button').forEach(function(b){b.addEventListener('click',function(){modo=b.dataset.modo;
      document.querySelectorAll('#cobw-modo button').forEach(function(x){x.classList.toggle('on',x===b);});
      t.classList.toggle('modo-a',modo==='a');t.classList.toggle('modo-r',modo==='r');
      if(atual.i>=0&&/^h\d$/.test(ths[atual.i].dataset.k))ordena(atual.i,atual.dir);});});
    filtra('');
  }
  function mostra(h){corpo.innerHTML=h;corpo.hidden=false;f.hidden=true;rod.hidden=false;liga();}
  var g=null;try{g=localStorage.getItem('scr-nt');}catch(e){}
  if(g&&window.crypto&&crypto.subtle){abre(g).then(mostra).catch(function(){});}
  f.addEventListener('submit',function(ev){ev.preventDefault();
    var s=document.getElementById('cobw-senha').value.trim(),btn=f.querySelector('button');btn.disabled=true;btn.textContent='abrindo…';
    document.getElementById('cobw-erro').hidden=true;
    abre(s).then(function(h){if(document.getElementById('cobw-lembra').checked){try{localStorage.setItem('scr-nt',s);}catch(e){}}mostra(h);})
      .catch(function(){document.getElementById('cobw-erro').hidden=false;}).finally(function(){btn.disabled=false;btn.textContent='Abrir';});});
  document.getElementById('cobw-sair').addEventListener('click',function(){try{localStorage.removeItem('scr-nt');}catch(e){}
    corpo.innerHTML='';corpo.hidden=true;rod.hidden=true;f.hidden=false;});
})();
</script>"""


def slide_cobertura_web() -> tuple[str, str]:
    """Slide 'Cobertura · comparativo': todos os papéis da cobertura numa tabela (data/cobertura_web_cifrada.json)."""
    arq = config.DATA / "cobertura_web_cifrada.json"
    try:
        P = json.loads(arq.read_text(encoding="utf-8")) if arq.exists() else {}
    except (OSError, ValueError):
        P = {}
    novo = '<span class="flag-new" data-since="2026-12-11">novo</span>'
    lede = ("Todos os papéis da cobertura lado a lado: retorno contra o índice, P/L contra a própria história, "
            "o que as casas pensam e o score de revisões.")
    if not P.get("ct"):
        corpo = ('<div class="panel"><p class="note" style="font-size:15px">Tabela ainda não publicada: o laptop gera e cifra os dados '
                 '(cobertura_web.py, junto do alerta de documentos).</p></div>')
        return slide("Cobertura", "universo", "Cobertura · comparativo" + novo, corpo + COBW_JS, lede)
    blob = json.dumps({k: P[k] for k in ("iter", "sal", "iv", "ct")}).replace("</", "<\\/")
    at = P.get("atualizado") or ""
    quando = f"{at[8:10]}/{at[5:7]} {at[11:16]}" if len(at) >= 16 else "—"
    trava = ('<form id="cobw-trava" class="panel trava-w" autocomplete="on"><p>Conteúdo cifrado: rating, alvo e estimativa das casas não ficam '
             'abertos no site público. A senha é a mesma da aba Notícias do celular.</p>'
             '<input type="text" name="username" value="screening" autocomplete="username" hidden>'
             '<input id="cobw-senha" type="password" autocomplete="current-password" placeholder="senha" required>'
             '<label><input id="cobw-lembra" type="checkbox" checked> lembrar neste navegador</label>'
             '<button type="submit">Abrir</button><p id="cobw-erro" class="erro" hidden>Senha não confere.</p></form>')
    corpo = (f'{trava}<div id="cobw-corpo" hidden></div>'
             '<p id="cobw-rodape" class="carimbo" hidden><button type="button" id="cobw-sair" class="link">esquecer a senha neste navegador</button></p>'
             f'<script type="application/json" id="cobw-blob">{blob}</script>{COBW_JS}')
    nota = (f"{P.get('n', '—')} papéis · dados cifrados no laptop em {quando} (AES-256-GCM); o site guarda só o texto cifrado. "
            "Minha estimativa contra o consenso segue nos slides de cada empresa.")
    return slide("Cobertura", "universo", "Cobertura · comparativo" + novo, corpo, lede, nota)


def _ret(hist: list[list], preco: float | None, n: int) -> float | None:
    """Retorno do preço atual contra o fechamento n pregões atrás."""
    if not hist or not preco or len(hist) <= n:
        return None
    base = hist[-1 - n][1]
    return preco / base - 1 if base else None


def secao_macro(mercado_micro: dict) -> list[tuple[str, str]]:
    p = config.DATA / "macro.json"
    if not p.exists():
        return [slide("Macro", "capa", "Monitor de Cobertura", '<div class="empty">Sem dados macro. Rode <code>python coletar.py --so-macro</code>.</div>', cls="cover")]
    M = _macro_tempo_real(json.loads(p.read_text(encoding="utf-8")))
    a0, a1 = M["anos"]
    focus, sgs = M.get("focus", {}), M.get("sgs", {})
    S1, S2 = "var(--s1)", "var(--s2)"

    # --- mercado (tiles)
    tiles = []
    for nome, q in M.get("mercado", {}).items():
        dec = 2 if q["preco"] < 100 else 0
        tiles.append(f'<div class="tile"><div class="l">{nome}</div><div class="v">{num(q["preco"], dec)}</div><div class="d {dlt_cls(q["var_dia"])}">{pct(q["var_dia"])} no dia</div></div>')
    hora = max((q["hora"] for q in M.get("mercado", {}).values() if q.get("hora")), default="—")

    # --- realizado
    def ult(cod):
        s = sgs.get(str(cod), {}).get("serie") or []
        return s[-1] if s else None
    ipca_m = sgs.get("433", {}).get("serie") or []
    ipca12 = None
    if len(ipca_m) >= 12:
        acc = 1.0
        for _, v in ipca_m[-12:]:
            acc *= 1 + v / 100
        ipca12 = (acc - 1) * 100
    selic = ult(432)
    cambio = ult(1)
    pib = ult(7326)

    def foc(ind, ano):
        s = focus.get(ind, {}).get(str(ano)) or []
        return s
    def foc_delta(s, dias):
        if not s:
            return None
        alvo = (date.fromisoformat(s[-1][0]).toordinal() - dias)
        base = next((r[1] for r in reversed(s) if date.fromisoformat(r[0]).toordinal() <= alvo), None)
        return (s[-1][1] - base) if base is not None else None
    linhas = []
    for ind, real, real_lab, dec, suf in (("IPCA", ipca12, f"12m até {ipca_m[-1][0][:7] if ipca_m else '—'}", 2, "%"),
                                          ("Selic", selic and selic[1], f"meta em {selic[0] if selic else '—'}", 2, "%"),
                                          ("PIB Total", pib and pib[1], f"ano {pib[0][:4] if pib else '—'}", 1, "%"),
                                          ("Câmbio", cambio and cambio[1], f"PTAX {cambio[0] if cambio else '—'}", 2, "")):
        cel = [f'<td class="tk">{ind}</td><td>{num(real, dec, suf=suf)}<br><small class="mut">{real_lab}</small></td>']
        for ano in (a0, a1):
            s = foc(ind, ano)
            d4, d13 = foc_delta(s, 28), foc_delta(s, 91)
            cel.append(f'<td>{num(s[-1][1], dec, suf=suf) if s else "—"}</td>'
                       f'<td class="{dlt_cls(d4)}">{num(d4, 2, "+" if d4 and d4 > 0 else "") if d4 is not None else "—"}</td>'
                       f'<td class="{dlt_cls(d13)}">{num(d13, 2, "+" if d13 and d13 > 0 else "") if d13 is not None else "—"}</td>')
        linhas.append("<tr>" + "".join(cel) + "</tr>")
    data_focus = max((s[-1][0] for i in focus.values() for s in i.values() if s), default="—")
    tabela_focus = f'''<table><thead><tr><th>Indicador</th><th>Realizado</th><th>Focus {a0}</th><th>Δ 4 sem</th><th>Δ 3 m</th><th>Focus {a1}</th><th>Δ 4 sem</th><th>Δ 3 m</th></tr></thead><tbody>{"".join(linhas)}</tbody></table>
<p class="note">Mediana de todos os respondentes (Focus de {data_focus}). Δ = variação da mediana em pontos, sinal verde = subiu (não é juízo de valor).</p>'''

    # --- gráficos Focus (histórico completo desde config.FOCUS_DESDE)
    # formato mín–máx + média: um gráfico por indicador e ano (a banda não se sobrepõe)
    def g_banda(ind, ano, dec, suf, cor, cid, H=212):
        s = foc(ind, ano)
        pts = [[r[0], (r[3] if len(r) > 3 and r[3] is not None else r[1]), r[1], (r[4] if len(r) > 4 else None), (r[5] if len(r) > 5 else None), r[2]] for r in s]
        banda = [[r[0], r[4], r[5]] for r in s if len(r) > 5]
        return svg_linhas(cid, [(f"{ind} {ano}", cor, pts)], dec, suf=suf, titulo=f"{ind} {ano}: média (linha) e mínimo–máximo (sombra)",
                          bandas={0: banda}, extras=["mediana", "mín", "máx", "n"], H=H)
    g_focus_a = [f'<div>{g_banda(ind, ano, dec, suf, cor, f"fc-{ind[:4]}-{ano}")}</div>'
                 for ind, dec, suf in (("IPCA", 2, "%"), ("Selic", 2, "%")) for ano, cor in ((a0, S1), (a1, S2))]
    g_focus_b = [f'<div>{g_banda(ind, ano, dec, suf, cor, f"fc-{ind[:4]}-{ano}")}</div>'
                 for ind, dec, suf in (("PIB Total", 1, "%"), ("Câmbio", 2, "")) for ano, cor in ((a0, S1), (a1, S2))]
    legenda_anos = f'<div class="legend"><span><i style="background:{S1}"></i>{a0}</span><span><i style="background:{S2}"></i>{a1}</span><span><i style="background:{S1};opacity:.25"></i>faixa mínimo–máximo dos respondentes</span></div>'

    # --- Selic por reunião
    fs = M.get("focus_selic", [])
    W, H, ML, MR, MT, MB = 960, 220, 56, 16, 22, 34
    g_selic = ""
    if fs:
        vals = [r["mediana"] for r in fs] + ([selic[1]] if selic else [])
        lo, hi = min(vals) - 0.5, max(vals) + 0.5
        n = len(fs)
        X = lambda i: ML + (i + 0.5) / n * (W - ML - MR)
        Y = lambda v: MT + (hi - v) / (hi - lo) * (H - MT - MB)
        out = []
        for t in ticks(lo, hi, 4):
            out.append(f'<line class="grid" x1="{ML}" x2="{W - MR}" y1="{Y(t):.1f}" y2="{Y(t):.1f}"/><text class="tick" x="{ML - 6}" y="{Y(t) + 4:.1f}" text-anchor="end">{num(t, 2)}</text>')
        if selic:
            out.append(f'<line class="ref" style="stroke:var(--mut)" x1="{ML}" x2="{W - MR}" y1="{Y(selic[1]):.1f}" y2="{Y(selic[1]):.1f}"/><text class="reflab" x="{W - MR}" y="{Y(selic[1]) - 4:.1f}" text-anchor="end">Selic meta hoje {num(selic[1], 2)}%</text>')
        # degraus: cada reunião vale até a próxima
        d = ""
        for i, r in enumerate(fs):
            x0, x1 = X(i) - (W - ML - MR) / n / 2, X(i) + (W - ML - MR) / n / 2
            d += f"{'M' if i == 0 else 'L'}{x0:.1f},{Y(r['mediana']):.1f} L{x1:.1f},{Y(r['mediana']):.1f} "
        out.append(f'<path class="line" style="stroke:{S1}" d="{d}"/>')
        for i, r in enumerate(fs):
            out.append(f'<circle class="dot" data-tip="{r["reuniao"]}: {num(r["mediana"], 2)}% ({r["n"]} respondentes)" cx="{X(i):.1f}" cy="{Y(r["mediana"]):.1f}" r="4" style="fill:{S1}"/>'
                       f'<text class="tick" x="{X(i):.1f}" y="{H - 12}" text-anchor="middle">{r["reuniao"]}</text>')
            if i == 0 or i == n - 1 or r["mediana"] != fs[i - 1]["mediana"]:
                out.append(f'<text class="cap" x="{X(i):.1f}" y="{Y(r["mediana"]) - 9:.1f}" text-anchor="middle">{num(r["mediana"], 2)}</text>')
        g_selic = f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="Selic por reunião">{"".join(out)}</svg>'

    # --- juro real
    ntnb = M.get("ntnb", {})
    curva = [(v, t) for v, t in ntnb.get("curva", [])]
    n35 = M.get("ntnb_2035", [])
    ntnb35 = n35[-1][1] if n35 else None

    # --- Ibov = lucro / (Ke - g)
    pb = config.DATA / "bloomberg_macro.json"
    bbg = json.loads(pb.read_text(encoding="utf-8")) if pb.exists() else {}
    _vv = valuation_memo(M) or {}
    pe = config.IBOV_PE_FWD or bbg.get("ibov_pe_fwd") or _vv.get("ibov_hoje")
    ey = (1 / pe) if pe else None
    premio = (ey * 100 - ntnb35) if (ey and ntnb35) else None
    _fonte_pe = (("Bloomberg " + bbg.get("data", "")) if bbg.get("ibov_pe_fwd") and not config.IBOV_PE_FWD else
                 "config.IBOV_PE_FWD (manual)" if config.IBOV_PE_FWD else
                 (f'lucro BTG Stock Guide, agregado · <a href="#valuation">ver valuation</a>' if pe else "sem lucro das casas"))
    ibov_txt = (f'<div class="tiles"><div class="tile"><div class="l">P/L Ibov 12m à frente</div><div class="v">{num(pe, 1, suf="x")}</div><div class="d">{_fonte_pe}</div></div>'
                f'<div class="tile"><div class="l">Earnings yield (1/P/L)</div><div class="v">{pct(ey, 1, sinal=False)}</div><div class="d">lucro ÷ preço, nominal</div></div>'
                f'<div class="tile"><div class="l">NTN-B 2035 (juro real)</div><div class="v">{num(ntnb35, 2, suf="%")}</div><div class="d">Tesouro Direto {ntnb.get("data", "—")}</div></div>'
                f'<div class="tile"><div class="l">EY − NTN-B</div><div class="v">{num(premio, 1, suf=" pp")}</div><div class="d">prêmio implícito aproximado (EY nominal vs juro real)</div></div></div>'
                f'<p class="note">Modelo do esboço: Ibov = Lucro ÷ (Ke − g). Com P/L à frente e juro real observados, o que sobra é (Ke − g) implícito = earnings yield. '
                f'O P/L vem do lucro das casas (BTG Stock Guide) agregado pela carteira; a série diária está no slide de valuation.</p>')

    # --- atividade e crédito
    def serie(cod):
        return sgs.get(str(cod), {}).get("serie") or []
    g_ativ = [
        f'<div>{svg_linhas("ibc", [("IBC-Br", S1, serie(24364))], 1, titulo="IBC-Br (índice dessazonalizado)")}</div>',
        f'<div>{svg_linhas("cred", [("Crédito", S1, [[d, v / 1000] for d, v in serie(20539)])], 0, pref="R$ ", suf=" bi", titulo="Saldo de crédito total (R$ bi)")}</div>',
        f'<div>{svg_linhas("caged", [("CAGED", S1, [[d, v / 1e6] for d, v in serie(28763)])], 2, suf=" mi", titulo="CAGED: estoque de empregos formais (mi)")}</div>',
        f'<div>{svg_linhas("ipca", [("IPCA 12m", S1, _acum12(serie(433)))], 2, suf="%", titulo="IPCA acumulado 12 meses (%)")}</div>',
    ]
    g_merc = [f'<div>{svg_linhas("h-" + k.replace(" ", "").replace("/", ""), [(k, S1, pts)], 2 if k in ("USD/BRL", "VIX") else 0, titulo=k + " (série completa)", H=300 if i < 2 else 380)}</div>'
              for i, (k, pts) in enumerate(M.get("hist", {}).items())]
    g_juro = [f'<div>{svg_curva(curva, f"Curva NTN-B em {ntnb.get('data', '—')} (taxa real, % a.a.)", H=320)}</div>',
              f'<div>{svg_linhas("ntnb35", [("NTN-B 2035", S1, n35)], 2, suf="%", titulo="NTN-B 2035: juro real, histórico completo", H=320)}</div>']

    # --- movimentos recentes (avulsos + cobertura)
    mov = []
    for tk, q in M.get("movimentos", {}).items():
        h = M.get("mov_hist", {}).get(tk, [])
        mov.append((tk, q["preco"], q["var_dia"], _ret(h, q["preco"], 5), _ret(h, q["preco"], 20), q["hora"]))
    from fontes import b3
    for tk, mk in mercado_micro.items():
        intr = mk.get("intraday") or {}
        h = [[d, v] for d, v in b3.serie(tk)]
        if intr.get("preco"):
            fa = intr.get("fech_anterior")
            mov.append((tk + " (cobertura)", intr["preco"], (intr["preco"] / fa - 1) if fa else None, _ret(h, intr["preco"], 5), _ret(h, intr["preco"], 20), intr.get("hora")))
    linhas_mov = "".join(f'<tr><td class="tk">{t}</td><td>{num(p, 2)}</td><td class="{dlt_cls(d1)}">{pct(d1)}</td><td class="{dlt_cls(d5)}">{pct(d5)}</td><td class="{dlt_cls(d20)}">{pct(d20)}</td><td class="mut">{(h or "—")[11:]}</td></tr>'
                         for t, p, d1, d5, d20, h in mov)

    # --- capa: quatro números-herói
    mk = M.get("mercado", {})
    def hero(l, v, d=""):
        return f'<div class="tile hero"><div class="l">{l}</div><div class="v">{v}</div><div class="d">{d}</div></div>'
    ibv = mk.get("Ibovespa", {})
    heroes = (hero("Ibovespa", num(ibv.get("preco"), 0), f'<span class="{dlt_cls(ibv.get("var_dia"))}">{pct(ibv.get("var_dia"))}</span> no dia')
              + hero("Selic meta", num(selic[1] if selic else None, 2, suf="%"), f"Focus fim {a0}: {num(foc('Selic', a0)[-1][1] if foc('Selic', a0) else None, 2, suf='%')}")
              + hero("NTN-B 2035", num(ntnb35, 2, suf="%"), "juro real, " + str(ntnb.get("data", "—")))
              + hero("USD/BRL", num(mk.get("USD/BRL", {}).get("preco"), 2), f"Focus fim {a0}: {num(foc('Câmbio', a0)[-1][1] if foc('Câmbio', a0) else None, 2)}"))
    # painel de atualizações (direita da capa): fonte · periodicidade · última coleta · data do dado
    pest = config.DATA / "estado.json"
    est = json.loads(pest.read_text(encoding="utf-8")) if pest.exists() else {}
    from fontes import b3 as _b3
    serie_ref = max((s[-1][0] for tk in config.UNIVERSO for s in [_b3.serie(tk)] if s), default=None)
    prpm = config.RAIZ / "macro_bcb" / "rpm.json"
    rpm_data = json.loads(prpm.read_text(encoding="utf-8")).get("data") if prpm.exists() else None
    FONTES = [  # (nome no estado, rótulo, periodicidade, limite em dias, data do dado)
        ("cotações universo", "Cotações (Yahoo)", "a cada hora", 1, hora[5:10].replace("-", "/") if hora and hora != "—" else None),
        ("B3 COTAHIST", "Fechamento B3", "diário, 19h30", 4, serie_ref[5:].replace("-", "/") if serie_ref else None),
        ("B3 ações", "Nº de ações (B3)", "diário", 4, None),
        ("Tesouro NTN-B", "NTN-B (Tesouro)", "diário", 4, ntnb.get("data", "")[5:].replace("-", "/") or None),
        ("SGS diários", "Selic e PTAX (SGS)", "diário", 4, (selic[0][5:].replace("-", "/") if selic else None)),
        ("consenso Yahoo", "Consenso (Yahoo)", "diário", 4, None),
        ("consenso Bloomberg", "Consenso (Bloomberg)", "sob demanda", 30, None),
        ("minhas estimativas", "Minhas estimativas", "sob demanda", 999, None),
        ("Focus", "Focus (BCB)", "semanal, segunda", 9, data_focus[5:].replace("-", "/") if data_focus != "—" else None),
        ("Focus longo", "Focus, séries longas", "semanal", 9, None),
        ("SGS mensais", "SGS mensais", "mensal", 40, ipca_m[-1][0][:7] if ipca_m else None),
        ("realizado anual", "Realizado anual (SGS)", "mensal", 40, None),
        ("RPM", "RPM (BCB)", "trimestral", 120, rpm_data),
    ]
    agora = datetime.now()
    tr = []
    for chave, rotulo, per, lim, ref in FONTES:
        e = est.get(chave)
        if chave == "RPM":
            e = {"em": None, "ok": bool(rpm_data)}
        if not e:
            tr.append(f'<tr><td class="tk" style="opacity:.55">{rotulo}</td><td class="mut" style="text-align:left">{per}</td><td class="mut">nunca</td><td class="mut">—</td></tr>')
            continue
        em = e.get("em")
        try:
            idade = (agora - datetime.strptime(em, "%Y-%m-%d %H:%M")).days if em else 0
        except ValueError:
            idade = 999
        ok = e.get("ok", True)
        velho = idade > lim
        cor = "var(--dn)" if (not ok or velho) else "var(--up)"
        st = "falhou" if not ok else ("velho" if velho else "ok")
        col = (em[5:16].replace("-", "/") if em else "—")
        tr.append(f'<tr title="{e.get("msg", "")}"><td class="tk"><i style="display:inline-block;width:8px;height:8px;border-radius:50%;background:{cor};margin-right:8px;vertical-align:1px" aria-label="{st}"></i>{rotulo}</td>'
                  f'<td class="mut" style="text-align:left">{per}</td><td style="color:{cor if st != "ok" else "inherit"}">{col}</td><td class="mut">{ref or "—"}</td></tr>')
    painel_atual = (f'<div class="panel" style="padding:16px 18px"><h2 style="margin-bottom:10px">Atualizações</h2>'
                    f'<table class="compact"><thead><tr><th>Fonte</th><th style="text-align:left">Periodicidade</th><th>Última coleta</th><th>Dado de</th></tr></thead><tbody>{"".join(tr)}</tbody></table>'
                    f'<p class="note" style="font-size:11.5px;margin:10px 0 0">Ponto verde = dentro do prazo; vermelho = falhou ou passou do limite da janela. Colunas: quando o coletor rodou e a data de referência do dado.</p></div>')
    S = []
    S.append(slide_painel(M, sgs, mercado_micro, le_csv(MINHAS), le_csv(CONS), est))
    # slide Trades retirado em 30/10/2026: posições zeradas (trades.slide_trades segue em trades.py)
    op = slides_opiniao(M, sgs)                # Opinião qualificada (cartas e carteiras) vai para a última seção (30/10/2026)
    scb = slide_carteiras_btg()
    if scb:
        op.append(scb)
    scbh = slide_carteiras_btg_hist(M)
    if scbh:
        op.append(scbh)
    globals()['_OPINIAO'] = op
    capa_fontes = slide("Fontes", "capa", "Fontes e atualizações",
                   f'<div class="duo"><div><div class="heroes">{heroes}</div></div>{painel_atual}</div>',
                   f"Macro, setores e empresas cobertas. Preço, minha estimativa e consenso. Atualizado em {M.get('gerado_em', '—')}, cotações às {hora[11:]}.",
                   "Fontes: B3, BCB (Focus e SGS), Tesouro Transparente, Yahoo Finance, Bloomberg (quando disponível).", cls="cover")
    M["_capa_fontes"] = capa_fontes
    globals()['_M_CAPA'] = capa_fontes
    S.append(slide("Macro", "mercado", "Mercado agora",
                   f'<div class="tiles strip">{"".join(tiles)}</div><div class="grid2" style="margin-top:8px">{"".join(g_merc[:2])}</div>',
                   "Índices, câmbio, petróleo, volatilidade e juro americano, com atraso de ~15 minutos. Use o seletor de janela em cada gráfico ou o global no trilho.",
                   f"Yahoo Finance, última cotação {hora}. Ibovespa desde 1993 e S&P 500 desde 1970, fechamentos diários."))
    sd = slide_ibov_decomp(M.get("_ibov_decomp"))
    if sd:
        S.append(sd)
    sdy = slide_ibov_dy(M)
    if sdy:
        S.append(sdy)
    sfl = slide_fluxo_investidores(M)
    if sfl:
        S.append(sfl)
    svl = slide_volume(M)
    if svl:
        S.append(svl)
    spp = slide_papeis_ibov(M)
    if spp:
        S.append(spp)
    svv = slide_valuation(M)
    if svv:
        S.append(svv)
    sve = slide_valuation_empresa(M)
    if sve:
        S.append(sve)
    srh = slide_rpm_historico(M, sgs)
    if srh:
        S.append(srh)
    S += slides_juros(M, sgs)
    S += slides_fra(M, sgs)
    S.append(slide("Macro", "focus", "Focus vs realizado",
                   f'<div class="panel"><table class="big">{tabela_focus.split("<table>")[1].split("</table>")[0]}</table></div>',
                   f"Mediana do mercado para {a0} e {a1} contra o último dado observado.",
                   f"BCB, Focus de {data_focus}, todos os respondentes. Δ = variação da mediana em pontos; verde = subiu, sem juízo de valor."))
    S.append(slide("Macro", "revisoes", "Revisões do Focus · inflação e juros",
                   f'{legenda_anos}<div class="grid2">{"".join(g_focus_a)}</div>',
                   "Linha = média dos respondentes; sombra = do mais baixo ao mais alto. Quando a sombra estreita, o mercado converge. Diário desde " + config.FOCUS_DESDE[:7] + ".",
                   "BCB Olinda, ExpectativasMercadoAnuais, baseCalculo 0. Tooltip traz mediana, mínimo, máximo e nº de respondentes."))
    S.append(slide("Macro", "revisoes-b", "Revisões do Focus · atividade e câmbio",
                   f'{legenda_anos}<div class="grid2">{"".join(g_focus_b)}</div>',
                   "Mesmo formato: média e faixa mínimo–máximo, PIB e câmbio para " + f"{a0} e {a1}.",
                   "BCB Olinda, ExpectativasMercadoAnuais, baseCalculo 0."))
    S += slides_focus(M, sgs)
    S += slides_contas_nacionais(M)
    try:
        S += slides_ciclos(M, sgs)
    except Exception as e:
        print(f"ciclos do PIB: ERRO ({e})")
    S += slides_assertividade()
    S.append(slide("Macro", "selic", "Trajetória esperada da Selic",
                   f'<div class="panel">{g_selic}</div>',
                   "Mediana do Focus por reunião do Copom. Cada degrau é uma decisão esperada.",
                   "BCB Olinda, ExpectativasMercadoSelic. Linha cinza: Selic meta vigente."))
    S.append(slide("Macro", "juro-real", "Juro real",
                   f'<div class="grid2">{"".join(g_juro)}</div>',
                   "Curva das NTN-B hoje e o histórico completo do vencimento 2035.",
                   "Tesouro Transparente, taxa de compra da manhã do Tesouro Direto."))
    S.append(slide("Macro", "ibov-modelo", "Ibov = Lucro ÷ (Ke − g)",
                   f'<div class="formula">Ibov = Lucro ÷ (K<sub>e</sub> − g)</div>{ibov_txt.replace(chr(10), "")}',
                   "Com o P/L à frente e o juro real observados, o que sobra é o (Ke − g) implícito.",
                   "P/L do Ibov: config.IBOV_PE_FWD (manual) > ponte Bloomberg > lucro do BTG Stock Guide agregado pela carteira teórica."))
    S.append(slide("Macro", "mercado-5a", "Câmbio, petróleo e volatilidade",
                   f'<div class="grid3">{"".join(g_merc[2:])}</div>',
                   "USD/BRL, Brent e VIX, série completa. O seletor estreita a janela.", "Yahoo Finance, fechamentos diários."))
    S.append(slide("Macro", "atividade", "Atividade, inflação e crédito",
                   f'<div class="grid2">{"".join(g_ativ)}</div>',
                   "Séries completas do SGS para a janela configurada.", "BCB SGS: 24364, 20539, 28763, 433."))
    S.append(slide("Macro", "movimentos", "Movimentos recentes",
                   f'<div class="panel"><table class="big"><thead><tr><th>Papel</th><th>Preço</th><th>Dia</th><th>5 dias</th><th>20 dias</th><th>Hora</th></tr></thead><tbody>{linhas_mov}</tbody></table></div>',
                   "Papéis avulsos e cobertura. 5 e 20 dias contra o fechamento de 5 e 20 pregões atrás.",
                   "Sem fonte automática ainda: CDS Brasil (ponte Bloomberg), minério de ferro (TIO=F inconsistente), carteiras recomendadas e podcasts (curadoria manual)."))
    return S


def _acum12(mensal: list[list]) -> list[list]:
    out = []
    for i in range(11, len(mensal)):
        acc = 1.0
        for _, v in mensal[i - 11:i + 1]:
            acc *= 1 + v / 100
        out.append([mensal[i][0], (acc - 1) * 100])
    return out


def build() -> None:
    mercado = json.loads((config.DATA / "mercado.json").read_text(encoding="utf-8")) if (config.DATA / "mercado.json").exists() else {"tickers": {}}
    mercado = _mercado_tickers_tempo_real(mercado)      # cobertura: preço do vigia (hoje) sobre a cotação agendada do Yahoo
    minhas, cons = le_csv(MINHAS), le_csv(CONS)
    from fontes import b3
    hoje = date.today().isoformat()
    _N["n"] = 0
    linhas_resumo, slides_emp = [], []
    horas = []

    for tk, v in config.UNIVERSO.items():
        mk = mercado["tickers"].get(tk, {})
        intr = mk.get("intraday") or {}
        acoes = mk.get("acoes")
        serie = b3.serie(tk)
        preco = intr.get("preco") or (serie[-1][1] if serie else None)
        fech_ant = intr.get("fech_anterior") or (serie[-2][1] if len(serie) > 1 else None)
        var_dia = (preco / fech_ant - 1) if (preco and fech_ant) else None
        if intr.get("hora"):
            horas.append(intr["hora"])
        # variação no ano e 12m a partir do COTAHIST
        def _var(dias_ou_data):
            if not serie or not preco:
                return None
            base = next((p for d, p in reversed(serie) if d <= dias_ou_data), None)
            return (preco / base - 1) if base else None
        var_ano = _var(f"{hoje[:4]}-01-01") if serie and serie[0][0] < f"{hoje[:4]}-01-01" else None
        var_12m = _var(f"{int(hoje[:4]) - 1}{hoje[4:]}") if serie and serie[0][0] < f"{int(hoje[:4]) - 1}{hoje[4:]}" else None
        lab_ano, lab_12m = "No ano", "em 12m"
        if var_ano is None and serie and preco:   # série mais curta que o ano: variação desde o 1º pregão
            var_ano = preco / serie[0][1] - 1
            lab_ano = f"Desde {serie[0][0][8:10]}/{serie[0][0][5:7]}/{serie[0][0][2:4]}"
        if var_12m is None:
            lab_12m = "em 12m (série curta)"

        est = {}
        for ano in config.ANOS_FISCAIS:
            m = ultima(minhas, tk, ano)
            c = ultima(cons, tk, ano, prefer=("bloomberg", "yahoo"))
            def pl(r):
                if not r or not preco or not acoes:
                    return None
                eps = r["eps"] or (r["lucro"] * 1e6 / acoes if r["lucro"] else None)
                return preco / eps if eps and eps > 0 else None
            est[ano] = {"m": m, "c": c, "pl_m": pl(m), "pl_c": pl(c),
                        "delta": (m["lucro"] / c["lucro"] - 1) if (m and c and m["lucro"] and c["lucro"]) else None}
        a0, a1 = config.ANOS_FISCAIS
        tgt_m = next((est[a]["m"]["target"] for a in config.ANOS_FISCAIS if est[a]["m"] and est[a]["m"]["target"]), None)
        tgt_c = next((est[a]["c"]["target"] for a in config.ANOS_FISCAIS if est[a]["c"] and est[a]["c"]["target"]), None)
        up_m = (tgt_m / preco - 1) if (tgt_m and preco) else None
        up_c = (tgt_c / preco - 1) if (tgt_c and preco) else None
        fonte_c = (est[a0]["c"] or {}).get("fonte", "—")
        n_an = (est[a0]["c"] or {}).get("n_analistas")
        novo_m = any(est[a]["m"] and est[a]["m"]["data"] >= hoje[:8] for a in config.ANOS_FISCAIS)

        try:                                       # P/E 12 meses à frente: Stock Guide diário (lucros_casas) > trades.json multiplos_cobertura
            from fontes import lucros_casas as _lc
            pe12 = _lc.pl12_hoje(tk, preco, hoje)
            if not pe12:
                import trades as _tr
                _mc = (json.loads(_tr.ARQ.read_text(encoding="utf-8")).get("multiplos_cobertura") or {}).get(tk)
                pe12 = _tr.multiplo(_mc, preco, hoje, _tr._fx(hoje)) if _mc and preco else None
        except Exception:
            pe12 = None
        linhas_resumo.append(f'''<tr><td class="tk"><a href="#{tk}-preco" style="color:inherit;text-decoration:none">{tk}</a><small>{v["nome"]}</small></td>
<td>{num(preco, 2, "R$ ")}</td><td class="{dlt_cls(var_dia)}">{pct(var_dia)}</td><td class="{dlt_cls(var_ano)}">{pct(var_ano)}</td>
<td title="{(pe12 or {}).get("detalhe", "")}">{num((pe12 or {}).get("valor"), 1, suf="x")}</td>
<td>{num(est[a0]["pl_m"], 1, suf="x")}</td><td>{num(est[a0]["pl_c"], 1, suf="x")}</td><td>{num(est[a1]["pl_m"], 1, suf="x")}</td><td>{num(est[a1]["pl_c"], 1, suf="x")}</td>
<td class="{dlt_cls(est[a0]["delta"])}">{pct(est[a0]["delta"])}</td><td class="{dlt_cls(up_m)}">{pct(up_m)}</td><td class="{dlt_cls(up_c)}">{pct(up_c)}</td></tr>''')

        novo = "<span class=novo>novo</span>" if novo_m else ""

        # --- slides da empresa
        tiles = f'''<div class="tiles">
<div class="tile hero"><div class="l">{tk} · preço {"(" + intr["hora"][11:] + ", atraso ~15 min)" if intr.get("hora") else "(fechamento)"}</div><div class="v">{num(preco, 2, "R$ ")}</div><div class="d {dlt_cls(var_dia)}">{pct(var_dia)} no dia · {num(intr.get("min_dia"), 2)}–{num(intr.get("max_dia"), 2)}</div></div>
<div class="tile"><div class="l">{lab_ano} / 12 meses</div><div class="v {dlt_cls(var_ano)}">{pct(var_ano)}</div><div class="d {dlt_cls(var_12m)}">{pct(var_12m)} {lab_12m} · 52s {num(intr.get("min_52s"), 2)}–{num(intr.get("max_52s"), 2)}</div></div>
<div class="tile"><div class="l">P/L {a0} · minha / consenso</div><div class="v">{num(est[a0]["pl_m"], 1, suf="x")} <span class="mut">/</span> {num(est[a0]["pl_c"], 1, suf="x")}</div><div class="d">{a1}: {num(est[a1]["pl_m"], 1, suf="x")} / {num(est[a1]["pl_c"], 1, suf="x")}</div></div>
<div class="tile"><div class="l">Alvo · minha / consenso</div><div class="v">{num(tgt_m, 2)} <span class="mut">/</span> {num(tgt_c, 2)}</div><div class="d"><span class="{dlt_cls(up_m)}">{pct(up_m)}</span> / <span class="{dlt_cls(up_c)}">{pct(up_c)}</span> de upside</div></div>
<div class="tile"><div class="l">Consenso</div><div class="v">{n_an if n_an else "—"}</div><div class="d">analistas · fonte {fonte_c} · {(est[a0]["c"] or {}).get("data", "—")}</div></div>
</div>'''
        grafico_preco = svg_preco(f"px-{tk}", serie, intr, {"minha": tgt_m, "cons": tgt_c}, resol=mt5_intraday(tk))
        barras = []
        for campo, lab in (("lucro", "Lucro líquido"), ("ebitda", "EBITDA"), ("receita", "Receita líquida")):
            grupos = []
            for a in config.ANOS_FISCAIS:
                m, c = est[a]["m"], est[a]["c"]
                if (m and m[campo] is not None) or (c and c[campo] is not None):
                    grupos.append((str(a), m[campo] if m else None, c[campo] if c else None))
            if grupos:
                barras.append(f"<div>{svg_barras(lab, grupos, 'R$ mi')}</div>")
        legenda = f'<div class="legend"><span><i style="background:{COR["minha"]}"></i>Minha estimativa</span><span><i style="background:{COR["cons"]}"></i>Consenso</span></div>'
        aviso_m = "" if any(est[a]["m"] for a in config.ANOS_FISCAIS) else f'<p class="note">Sem estimativa minha para {tk}: preencha <code>estimativas/minhas.csv</code> (ou aponte o modelo Excel em <code>config.UNIVERSO["{tk}"]["modelo"]</code>).</p>'
        rev = "".join(f'<div>{svg_revisoes(a, [r for r in cons if r["ticker"] == tk], [r for r in minhas if r["ticker"] == tk])}</div>' for a in config.ANOS_FISCAIS)
        tabela = "".join(
            f'<tr><td>{r["ano"]}</td><td>{"Minha" if src == "m" else "Consenso"}</td><td>{num(r["receita"], 0)}</td><td>{num(r["ebitda"], 0)}</td><td>{num(r["lucro"], 0)}</td><td>{num(r["eps"], 2)}</td><td>{num(r["target"], 2)}</td><td>{r["data"]}</td><td class="mut">{r["fonte"]}</td></tr>'
            for a in config.ANOS_FISCAIS for src, r in (("m", est[a]["m"]), ("c", est[a]["c"])) if r)
        slides_emp.append((tk, [
            (f"{tk} · preço{novo}", f"{tk}-preco",
             f'{tiles}<div class="panel">{grafico_preco}</div>',
             f'{v["razao"]} · CVM {v["cod_cvm"]} · {num(acoes / 1e6 if acoes else None, 1)} mi ações. Fechamento B3 desde {serie[0][0][:7] if serie else "—"}, último ponto intraday.',
             "Série não ajustada por proventos. Linhas horizontais: preço-alvo meu e do consenso."),
            (f"{tk} · eu vs consenso", f"{tk}-consenso",
             f'{legenda}<div class="grid2">{"".join(barras)}</div>{aviso_m}<h2 style="font-size:14px;margin:22px 0 6px">Revisões ao longo do tempo</h2><div class="grid2">{rev}</div>',
             f"Um gráfico por métrica, barras lado a lado por ano fiscal (R$ milhões). Abaixo, cada coleta acrescenta um ponto ao consenso e cada versão do modelo, um ponto meu.",
             "Consenso Yahoo não traz EBITDA; Bloomberg traz. Prioridade Bloomberg > Yahoo."),
            (f"{tk} · estimativas", f"{tk}-tabela",
             f'<div class="panel"><table class="big"><thead><tr><th>Ano</th><th>Série</th><th>Receita</th><th>EBITDA</th><th>Lucro</th><th>EPS</th><th>Alvo</th><th>Data</th><th>Fonte</th></tr></thead><tbody>{tabela}</tbody></table></div>',
             "Últimas estimativas por ano fiscal, R$ milhões e R$ por ação.", ""),
        ]))

    # --- montagem: Macro -> Setorial -> Cobertura -> empresas
    S = secao_macro(mercado["tickers"])
    S.append(slide("Setorial", "setorial", "Setorial × Macro · Wrap-up × Consenso",
                   '<div class="panel"><p class="note" style="font-size:15px;max-width:720px">Camada ainda não construída. Desenho do esboço: para cada setor coberto, como o cenário macro bate nos drivers e onde a casa diverge do consenso.</p></div>',
                   "Entra depois da camada Micro."))
    S.append(slide_cobertura_web())      # 11/12/2026: comparativo cifrado no lugar do "Universo coberto" (só RDOR3 e SAUD3)
    for tk, lst in slides_emp:
        for titulo, sid, corpo, lede, nota in lst:
            S.append(slide(tk, sid, titulo, corpo, lede, nota))
    if M_capa := globals().get("_M_CAPA"):
        S.append(M_capa)
    S += globals().get("_OPINIAO") or []

    rail, sec_atual = [], None
    for html_s, item in S:
        sec = html_s.split('data-sec="')[1].split('"')[0]
        if sec != sec_atual:
            rail.append(f'<div class="sec">{sec}</div>')
            sec_atual = sec
        rail.append(item)
    fonts_css = (config.RAIZ / "assets" / "fonts.css").read_text(encoding="utf-8") if (config.RAIZ / "assets" / "fonts.css").exists() else ""
    css = CSS.replace("/*ITALICO*/", "").replace("/*FT*/", config.FONTE_TITULO).replace("/*FC*/", config.FONTE_CORPO) + COBW_CSS + ("\nbody,body *,svg text{font-style:italic}" if config.ESTILO_ITALICO else "")
    html = (PAGE.replace("/*FONTS*/", fonts_css).replace("/*CSS*/", css).replace("/*JS*/", JS).replace("/*VERSAO*/", versao())
            .replace("/*DATA*/", carimbo_build()).replace("/*RAIL*/", "".join(rail)).replace("/*SLIDES*/", "".join(h for h, _ in S)))
    SAIDA.write_text(html, encoding="utf-8")
    print(f"ok -> {SAIDA} ({len(html) // 1024} KB)")
    try:                                     # versão celular (output/mobile.html -> m.html no GitHub Pages)
        import mobile
        mobile.build_mobile()
    except Exception as e:
        print(f"versão celular: ERRO ({e})")


if __name__ == "__main__":
    build()
