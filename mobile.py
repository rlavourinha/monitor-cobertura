"""Screening · versão celular (iPhone): uma coluna, só o essencial, mesmos dados do painel completo.

Gera output/mobile.html (publicado como m.html no GitHub Pages). Chamado no fim de build.build(); também roda sozinho:
`python mobile.py`. Sem JS externo, sem fontes externas (fontes do sistema), SVG inline, modo escuro pelo sistema.

Três abas (30/11/2026), botões no topo, link direto por #main / #divida / #cvm (lembra a última aberta):
  Main          Hoje → Lá fora (lafora.py, só no dia de alerta) → Ibovespa minuto a minuto → Fora do padrão → Setores → Valuation → Fluxo → Liquidez → Curva DI → Curva DAP → Juro real 10 anos → Juros EUA
  Agenda        Macro (BCB, IBGE, Fed, BLS, BEA) + micro da cobertura (data/agenda.json, de agenda.py; 04/12/2026)
  Dívida Pública  Dívida pública → Contas nacionais
  CVM           Documentos da cobertura (data/documentos_recentes.json, do alerta local documentos_alerta.py)
  Notícias      Sell-side + jornais CIFRADOS (data/pesquisa_cifrada.json, de pesquisa_cifrada.py; senha só no laptop)
"""
from __future__ import annotations

import html
import json
import math
from datetime import date, datetime, timedelta

import config
import build as B
from fontes import b3

SAIDA = config.OUTPUT / "mobile.html"
ACOMPANHA = {"RENT3": "Localiza", "CYRE3": "Cyrela", "CURY3": "Cury"}   # fora da cobertura formal, mas acompanhados
MESES = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]


def _j(nome: str, default=None):
    p = config.DATA / nome
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default
    except Exception:
        return default


def _tile(l: str, v: str, d: str = "", cls: str = "") -> str:
    return f'<div class="tile"><div class="l">{l}</div><div class="v {cls}">{v}</div><div class="d">{d}</div></div>'


def _card(titulo: str, corpo: str, sub: str = "") -> str:
    return f'<section class="card"><h2>{titulo}{f"<small>{sub}</small>" if sub else ""}</h2>{corpo}</section>'


# ----------------------------------------------------------------------------------------------------- dados
def _ibov_hoje(M: dict) -> dict:
    """Ibovespa de hoje: proxy BOVA11 do vigia (r1, vrel, hora) e barras de 1 min de data/intraday_hoje.json."""
    A = _j("alertas_tempo_real.json", {}) or {}
    I = _j("intraday_hoje.json", {}) or {}
    hoje = date.today().isoformat()
    sessao = A.get("hora", "")[:10]
    try:
        from fontes import di
        d = date.today() - timedelta(days=1)
        while not di.util(d):
            d -= timedelta(days=1)
        ult_util = d.isoformat()
    except Exception:
        ult_util = ""
    # "hoje" = passada do vigia de hoje; "ultimo" = fora do pregão (fim de semana, feriado, antes das 10h): mostra o último pregão
    out = {"hoje": sessao == hoje, "ultimo": sessao != hoje and sessao == ult_util, "sessao": sessao, "hora": A.get("hora", ""),
           "ibov": A.get("ibov") or {}, "alertas": A.get("alertas") or [], "papeis": A.get("papeis") or {}, "frac": A.get("fracao_pregao"),
           "barras": [], "proxy": (I.get("proxy") or {}).get("IBOV")}
    out["rotulo"] = f'vigia {out["hora"][11:]}' if out["hoje"] else (f'fechamento {sessao[8:10]}/{sessao[5:7]}' if out["ultimo"] else "último fechamento")
    if I.get("data") == hoje:
        out["barras"] = (I.get("series") or {}).get("IBOV") or []
    h = [p for p in (M.get("hist", {}).get("Ibovespa") or []) if p[1] and p[0] < hoje]
    out["fech_ant"] = h[-1][1] if h else None
    out["fech_ant_data"] = h[-1][0] if h else None
    if out["barras"] and out["fech_ant"]:
        out["ultimo"] = out["barras"][-1][1]
        out["r1_pontos"] = out["ultimo"] / out["fech_ant"] - 1
    return out


def svg_intraday(barras: list, fech_ant: float | None, W=400, H=150) -> str:
    """Linha de 1 min do dia com o fechamento anterior tracejado; eixo de horas."""
    pts = [(datetime.fromisoformat(h), v) for h, v in barras if v]
    if len(pts) < 2:
        return '<p class="empty">Sem barras de hoje ainda.</p>'
    ML, MR, MT, MB = 8, 62, 10, 20
    ys = [v for _, v in pts] + ([fech_ant] if fech_ant else [])
    lo, hi = min(ys), max(ys)
    pad = (hi - lo) * 0.08 or 1
    lo, hi = lo - pad, hi + pad
    d = pts[0][0].replace(hour=10, minute=0, second=0); f = pts[0][0].replace(hour=17, minute=35, second=0)
    span = (f - d).total_seconds()
    X = lambda t: ML + max(0.0, min(1.0, (t - d).total_seconds() / span)) * (W - ML - MR)
    Y = lambda v: MT + (hi - v) / (hi - lo) * (H - MT - MB)
    path = " ".join(f"{'M' if i == 0 else 'L'}{X(t):.1f},{Y(v):.1f}" for i, (t, v) in enumerate(pts))
    cor = "var(--up)" if (fech_ant and pts[-1][1] >= fech_ant) else "var(--dn)"
    o = [f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="Ibovespa intraday">']
    for hh in (10, 11, 12, 13, 14, 15, 16, 17):
        x = X(d.replace(hour=hh))
        o.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{MT}" y2="{H - MB}" class="grid"/><text class="tick" x="{x:.1f}" y="{H - 5}" text-anchor="middle">{hh}h</text>')
    if fech_ant:
        y = Y(fech_ant)
        o.append(f'<line x1="{ML}" x2="{W - MR}" y1="{y:.1f}" y2="{y:.1f}" class="ref"/><text class="tick" x="{W - MR + 4}" y="{y + 4:.1f}">{B.num(fech_ant, 0)}</text>')
    o.append(f'<path class="line" style="stroke:{cor}" d="{path}"/>')
    xl, yl = X(pts[-1][0]), Y(pts[-1][1])
    o.append(f'<circle cx="{xl:.1f}" cy="{yl:.1f}" r="3.5" style="fill:{cor}"/><text class="endlab" x="{min(xl + 6, W - MR + 4):.1f}" y="{yl - 6:.1f}">{B.num(pts[-1][1], 0)}</text>')
    o.append("</svg>")
    return "".join(o)


def svg_volume(serie: list[list], mm21: list[list], W=400, H=150) -> str:
    """Volume diário por pregão e média de 21 pregões; eixo de anos (série longa) ou de trimestres (até ~1 ano), grade em R$ bi."""
    if len(serie) < 2:
        return ""
    ML, MR, MT, MB = 30, 50, 8, 18
    n = len(serie); hi = max(v for _, v in serie) * 1.05
    X = lambda i: ML + i / (n - 1) * (W - ML - MR)
    Y = lambda v: MT + (hi - v) / hi * (H - MT - MB)
    o = [f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="Volume diário da B3">']
    passo = 20 if hi > 60 else 10
    for t in range(0, int(hi) + 1, passo):
        o.append(f'<line x1="{ML}" x2="{W - MR}" y1="{Y(t):.1f}" y2="{Y(t):.1f}" class="grid"/><text class="tick" x="{ML - 4}" y="{Y(t) + 4:.1f}" text-anchor="end">{t}</text>')
    curta = len(serie) <= 300     # até ~1 ano: rótulos por trimestre (mês/ano)
    marca = None
    for i, (d, _) in enumerate(serie):
        m = d[:7] if curta else d[:4]
        if m != marca:
            marca = m
            if not curta:
                o.append(f'<text class="tick" x="{X(i) + 2:.1f}" y="{H - 5}">{m[2:]}</text>')
            elif i > 0 and int(m[5:]) % 3 == 1:
                o.append(f'<line x1="{X(i):.1f}" x2="{X(i):.1f}" y1="{MT}" y2="{H - MB}" class="grid"/><text class="tick" x="{X(i):.1f}" y="{H - 5}" text-anchor="middle">{m[5:]}/{m[2:4]}</text>')
    for pts, cor, w in ((serie, "var(--mut)", 0.8), (mm21, "var(--s2)", 1.8)):
        path = " ".join(f"{'M' if i == 0 else 'L'}{X(i):.1f},{Y(v):.1f}" for i, (_, v) in enumerate(pts))
        o.append(f'<path class="line" style="stroke:{cor};stroke-width:{w}" d="{path}"/>')
    for v, cor, dy in ((serie[-1][1], "var(--mut)", -4), (mm21[-1][1], "var(--s2)", 10)):
        o.append(f'<text class="endlab" x="{W - MR + 4}" y="{Y(v) + dy:.1f}" style="fill:{cor}">{B.num(v, 1)}</text>')
    o.append("</svg>")
    return "".join(o)


def svg_spark(pts: list[list], cor: str, dec: int, W=150, H=40) -> str:
    pts = [p for p in pts if p[1] is not None]
    if len(pts) < 2:
        return ""
    ys = [p[1] for p in pts]; lo, hi = min(ys), max(ys); pad = (hi - lo) * 0.1 or 1; lo, hi = lo - pad, hi + pad
    n = len(pts)
    X = lambda i: 2 + i / (n - 1) * (W - 4); Y = lambda v: 3 + (hi - v) / (hi - lo) * (H - 6)
    path = " ".join(f"{'M' if i == 0 else 'L'}{X(i):.1f},{Y(p[1]):.1f}" for i, p in enumerate(pts))
    return f'<svg class="spark" viewBox="0 0 {W} {H}"><path class="line" style="stroke:{cor}" d="{path}"/><circle cx="{X(n - 1):.1f}" cy="{Y(pts[-1][1]):.1f}" r="2.5" style="fill:{cor}"/></svg>'


def svg_hbar(linhas: list[tuple[str, float]], W=400, RH=22, ML=132, dec=2, suf=" p.p.", chaves: list[str] | None = None) -> str:
    if not linhas:
        return ""
    vmax = max(abs(v) for _, v in linhas) or 1
    H = RH * len(linhas) + 4
    x0 = ML + (W - ML - 60) / 2
    o = [f'<svg class="chart" viewBox="0 0 {W} {H}">']
    o.append(f'<line x1="{x0:.1f}" x2="{x0:.1f}" y1="0" y2="{H}" class="grid"/>')
    for i, (lab, v) in enumerate(linhas):
        y = i * RH + 3
        w = abs(v) / vmax * (W - ML - 60) / 2
        x = x0 if v >= 0 else x0 - w
        ds = f' data-setor="{html.escape(chaves[i])}"' if chaves else ""
        o.append(f'<g{ds} class="{"row" if chaves else ""}"><rect x="0" y="{y}" width="{W}" height="{RH}" style="fill:transparent"/>')
        o.append(f'<text class="lab" x="{ML - 6}" y="{y + RH - 8}" text-anchor="end">{html.escape(lab)}</text>')
        o.append(f'<rect x="{x:.1f}" y="{y + 3}" width="{max(w, 1):.1f}" height="{RH - 9}" rx="3" style="fill:{"var(--up)" if v >= 0 else "var(--dn)"}"/>')
        # valor sempre do lado direito do eixo: depois da barra (positivo) ou logo à direita do eixo (negativo), sem invadir o rótulo
        o.append(f'<text class="tick" x="{(x0 + w + 5) if v >= 0 else (x0 + 5):.1f}" y="{y + RH - 8}" text-anchor="start">{("+" if v > 0 else "") + B.num(v, dec)}{suf}</text></g>')
    o.append("</svg>")
    return "".join(o)


def svg_curva_di(vert: dict, ant: dict | None = None, W=400, H=150, maxa: float = 10, ticks=(1, 2, 3, 5, 7, 10)) -> str:
    """Curva de hoje (cheia) e a do pregão anterior (tracejada) nos mesmos vértices; rótulos = taxa de hoje.
    `maxa`/`ticks` = alcance do eixo x em anos (DI: 10; DAP/juro real: 30)."""
    pts = [(float(k[:-1]), v["taxa"]) for k, v in vert.items() if not k.startswith("_") and isinstance(v, dict) and v.get("taxa")]
    pts.sort()
    if len(pts) < 3:
        return ""
    pa = sorted((float(k[:-1]), v) for k, v in (ant or {}).items() if v)
    ML, MR, MT, MB = 40, 16, 16, 22
    ys = [v for _, v in pts] + [v for _, v in pa]
    lo, hi = min(ys), max(ys); pad = (hi - lo) * 0.25 or 0.2; lo, hi = lo - pad, hi + pad
    X = lambda a: ML + a / maxa * (W - ML - MR); Y = lambda v: MT + (hi - v) / (hi - lo) * (H - MT - MB)
    path = " ".join(f"{'M' if i == 0 else 'L'}{X(a):.1f},{Y(v):.1f}" for i, (a, v) in enumerate(pts))
    o = [f'<svg class="chart" viewBox="0 0 {W} {H}">']
    for a in ticks:
        o.append(f'<text class="tick" x="{X(a):.1f}" y="{H - 6}" text-anchor="middle">{a}a</text>')
    if len(pa) >= 2:
        pth = " ".join(f"{'M' if i == 0 else 'L'}{X(a):.1f},{Y(v):.1f}" for i, (a, v) in enumerate(pa))
        o.append(f'<path class="line ref" style="stroke:var(--mut);stroke-width:1.5" d="{pth}"/>')
    o.append(f'<path class="line" style="stroke:var(--s1)" d="{path}"/>')
    for a, v in pts:
        o.append(f'<circle cx="{X(a):.1f}" cy="{Y(v):.1f}" r="3" style="fill:var(--s1)"/><text class="tick" x="{X(a):.1f}" y="{Y(v) - 7:.1f}" text-anchor="middle">{B.num(v, 2)}</text>')
    o.append("</svg>")
    return "".join(o)


def tabela_di(vert: dict, ant: dict, d_ant: str | None) -> str:
    """Vértice · hoje · ontem · Δ em bps."""
    linhas = []
    for k, v in vert.items():
        if k.startswith("_") or not isinstance(v, dict) or not v.get("taxa"):
            continue
        t, o = v["taxa"], (ant or {}).get(k)
        d = (t - o) * 100 if o else None
        linhas.append(f'<tr><td>{k[:-1].replace(".", ",")} ano{"s" if float(k[:-1]) > 1 else ""}</td><td>{B.num(t, 2)}</td><td>{B.num(o, 2)}</td>'
                      f'<td class="{B.dlt_cls(-d) if d is not None else ""}">{("+" if d > 0 else "") + B.num(d, 0) if d is not None else "—"}</td></tr>')
    if not linhas:
        return ""
    cab = f'{d_ant[8:10]}/{d_ant[5:7]}' if d_ant else "ontem"
    return f'<table><thead><tr><th>Vértice</th><th>Hoje</th><th>{cab}</th><th>Δ bps</th></tr></thead><tbody>{"".join(linhas)}</tbody></table>'


# ----------------------------------------------------------------------------------------------------- blocos
def bloco_hoje(M: dict, IB: dict, DI: dict) -> str:
    mk = M.get("mercado", {})
    def mkt(nome, dec=2, pref="", suf="", rotulo=None):
        q = mk.get(nome) or {}
        f = q.get("fonte") or ""
        tag = (" · " + f.split("/")[1]) if f.startswith("vigia/") else (" · Yahoo" if "yahoo" in f else "")
        return _tile(rotulo or nome, B.num(q.get("preco"), dec, pref, suf), f'{B.pct(q.get("var_dia"))} · {(q.get("hora") or "")[11:16]}{tag}', B.dlt_cls(q.get("var_dia")))
    ib = IB.get("ibov") or {}
    if IB.get("hoje") and ib.get("r1") is not None:
        v = IB.get("ultimo"); r1 = IB.get("r1_pontos", ib["r1"])
        t_ib = _tile("Ibovespa", B.num(v, 0) if v else B.pct(r1), f'{B.pct(r1)} · vol {("≈ R$ " + B.num(ib["b3_proj"] / 1e9, 1) + " bi (" + B.num(ib["fin_proj"] / ib["fin_med"], 2, suf="x") + ")") if (ib.get("b3_proj") and ib.get("fin_med")) else (B.num(ib.get("vrel"), 2, suf="x") + " da média")} · {IB["hora"][11:]}', B.dlt_cls(r1))
    else:
        t_ib = mkt("Ibovespa", 0)
    vert = DI.get("vertices") or {}
    def di(k):
        v = (vert.get(k) or {}).get("taxa")
        return B.num(v, 2, suf="%")
    n35 = M.get("ntnb_2035") or []
    dap = mk.get("Juro real 2035 (DAP)") or {}
    if dap.get("preco"):
        t_real = _tile("Juro real 2035", B.num(dap["preco"], 2, suf="%"), f'{("+" if (dap.get("preco") - (dap.get("fech_anterior") or dap["preco"])) * 100 >= 0 else "")}{B.num((dap["preco"] - (dap.get("fech_anterior") or dap["preco"])) * 100, 0)} bps · {(dap.get("hora") or "")[11:16]} · DAP K35', "")
    else:
        t_real = _tile("NTN-B 2035", B.num(n35[-1][1], 2, suf="%") if n35 else "—", f'real · Tesouro {n35[-1][0][8:10] + "/" + n35[-1][0][5:7] if n35 else ""}')
    tiles = (t_ib + mkt("S&P 500", 0, rotulo="S&P 500 (futuro)") + mkt("USD/BRL", 3, rotulo="Dólar (futuro)") + mkt("Brent (US$)", 1)
             + _tile("DI 1 ano", di("1a"), f'DI 10 anos {di("10a")} · {(DI.get("hora") or "")[11:16]}')
             + t_real + mkt("VIX", 1) + mkt("Treasury 10a (%)", 2, suf="%"))
    return _card("Hoje" if IB.get("hoje") else "Último pregão", f'<div class="tiles">{tiles}</div>', IB["rotulo"])


def bloco_intraday(IB: dict) -> str:
    if not IB.get("barras"):
        return ""
    sub = f'1 min · {IB["barras"][-1][0][11:16]}' + (f' · proxy {IB["proxy"]}' if IB.get("proxy") else "")
    nota = f'<p class="nota">Fechamento anterior {B.num(IB.get("fech_ant"), 0)} ({(IB.get("fech_ant_data") or "")[8:10]}/{(IB.get("fech_ant_data") or "")[5:7]}). Pontos reescalados do {IB.get("proxy") or "índice"}; o feed do índice à vista do MT5 não é confiável.</p>'
    return _card("Ibovespa hoje", svg_intraday(IB["barras"], IB.get("fech_ant")) + nota, sub)


def bloco_alertas(IB: dict) -> str:
    if not (IB.get("hoje") or IB.get("ultimo")):
        return _card("Fora do padrão", '<p class="empty">Sem passada do vigia hoje.</p>')
    al = IB.get("alertas") or []
    ib = IB.get("ibov") or {}
    vol = (f'vol. projetado R$ {B.num(ib["fin_proj"] / 1e9, 1)} bi ({B.num(ib["fin_proj"] / ib["fin_med"], 2, suf="x")})' if (ib.get("fin_proj") and ib.get("fin_med"))
           else f'vol {B.num(ib.get("vrel"), 2, suf="x")}')
    lin = f'Ibov {B.pct(ib.get("r1"))} · {vol} · {B.num((IB.get("frac") or 0) * 100, 0)}% do pregão'
    if not al:
        return _card("Fora do padrão", f'<p class="empty">Nenhum papel fora do padrão às {IB["hora"][11:]}.</p><p class="nota">{lin}</p>', IB["rotulo"])
    rows = "".join(f'<li><b>{a["cod"]}</b><span class="{B.dlt_cls(a.get("r1"))}">{B.pct(a.get("r1"))}</span><small>{html.escape(a.get("txt", ""))}</small></li>' for a in al[:14])
    return _card("Fora do padrão", f'<ul class="lista">{rows}</ul><p class="nota">{lin}. Oscilação ≥ 2σ (60 pregões) ou volume projetado ≥ 2× a média de 21.</p>', f'{len(al)} · {IB["rotulo"]}')


def bloco_cobertura(mercado: dict, minhas: list, cons: list, IB: dict) -> str:
    TR = B._tempo_real_papeis()
    a0 = config.ANOS_FISCAIS[0]
    rows = []
    for tk in list(config.UNIVERSO) + list(ACOMPANHA):
        s = b3.serie(tk)
        q = TR.get(tk) or {}
        intr = (mercado.get("tickers", {}).get(tk) or {}).get("intraday") or {}
        preco = q.get("preco") or intr.get("preco") or (s[-1][1] if s else None)
        hora = q.get("hora") or intr.get("hora") or ""
        ant = [v for d, v in s if d < (hora[:10] or date.today().isoformat())]
        fech_ant = ant[-1] if ant else None
        var = (preco / fech_ant - 1) if (preco and fech_ant) else None
        ano = next((v for d, v in s if d >= f"{date.today().year}-01-01"), None)
        var_ano = (preco / ano - 1) if (preco and ano) else None
        m = B.ultima(minhas, tk, a0); c = B.ultima(cons, tk, a0, prefer=("bloomberg", "yahoo"))
        tm = (m or {}).get("target"); tc = (c or {}).get("target")
        alvo = []
        if tm:
            alvo.append(f'meu {B.num(tm, 2)} (<span class="{B.dlt_cls(tm / preco - 1)}">{B.pct(tm / preco - 1 if preco else None)}</span>)')
        if tc:
            alvo.append(f'cons. {B.num(tc, 2)} (<span class="{B.dlt_cls(tc / preco - 1)}">{B.pct(tc / preco - 1 if preco else None)}</span>)')
        sp = [[d, v] for d, v in s[-60:]]
        if preco and sp and hora[:10] > sp[-1][0]:
            sp.append([hora[:10], preco])
        nome = config.UNIVERSO.get(tk, {}).get("nome") or ACOMPANHA.get(tk, tk)
        rows.append(f'<li><div class="r1"><b>{tk}</b><small>{html.escape(nome)}</small><span class="px">{B.num(preco, 2, "R$ ")}</span>'
                    f'<span class="{B.dlt_cls(var)}">{B.pct(var)}</span></div>'
                    f'<div class="r2">{svg_spark(sp, "var(--s1)", 2)}<span><small>ano {B.pct(var_ano)}</small><br><small>{" · ".join(alvo) or "sem alvo"}</small></span></div></li>')
    return _card("Cobertura", f'<ul class="cob">{"".join(rows)}</ul><p class="nota">Preço do vigia (MT5) no pregão; sparkline de 60 pregões (COTAHIST, sem ajuste). Alvo meu: estimativas/minhas.csv; consenso Bloomberg ou Yahoo.</p>', "RDOR3 · SAUD3 + acompanhados")


def bloco_trades(M: dict) -> str:
    """Trades executados (trades.json): resultado do book e de cada trade, marcado pelo vigia no pregão."""
    try:
        import trades
        R = trades.marca(ibov_hist=(M.get("hist") or {}).get("Ibovespa"))
    except Exception as e:
        return ""
    T = [x for x in R["trades"] if x.get("preco_atual") is not None and not x.get("saida")]   # só o que está aberto
    if not T:
        return ""
    bk, cv = R["book"], R["curva"]
    def sg(v, dec=0, suf=""):
        return B.num(v, dec, "+" if (v or 0) > 0 else "", suf)
    tiles = (_tile("Realizado", f'R$ {sg(bk.get("realizado"))}', f'{bk.get("n_encerrados", 0)} trades zerados', B.dlt_cls(bk.get("realizado")))
             + _tile("Em aberto", f'R$ {sg(bk["resultado"])}', f'{sg((bk["ret"] or 0) * 100, 2, "%")} do bruto · {bk["n_abertos"]} abertos', B.dlt_cls(bk["resultado"]))
             + _tile("Resultado do dia", f'R$ {sg(bk.get("res_dia"))}', "contra o fechamento anterior", B.dlt_cls(bk.get("res_dia")))
             + _tile("Comprado / vendido", f'{B.num(bk["comprado"] / 1000, 0)} / {B.num(bk["vendido"] / 1000, 0)} mil', f'CDI {sg(cv["cdi"][-1][1], 2, "%") if cv.get("cdi") else "—"} · Ibov {sg(cv["ibov"][-1][1], 1, "%") if cv.get("ibov") else "—"} no período'))
    rows = "".join(f'<tr><td><b>{x["ticker"]}</b> <small class="{"up" if x["sinal"] > 0 else "dn"}">{x["lado"][:4]}</small></td><td>{B.num(x["preco_atual"], 2)}</td>'
                   f'<td class="{B.dlt_cls(x.get("dia"))}">{B.pct(x.get("dia"))}</td><td class="{B.dlt_cls(x["ret"])}">{B.pct(x["ret"])}</td><td class="{B.dlt_cls(x["resultado"])}">{sg(x["resultado"])}</td><td>{B.num((x.get("mult") or {}).get("valor"), 1, suf="x") if x.get("mult") else "—"}</td></tr>'
                   for x in sorted(T, key=lambda x: -x["resultado"]))
    tab = f'<table><thead><tr><th>Trade</th><th>Preço</th><th>Dia</th><th>Entrada</th><th>R$</th><th>Múlt.</th></tr></thead><tbody>{rows}</tbody></table>'
    hora = R["hora"]
    return _card("Trades", f'<div class="tiles">{tiles}</div>{tab}<p class="nota">Posições da corretora (trades.json) marcadas pelo vigia{" às " + hora[11:16] if hora else " no fechamento"}; vendido com sinal invertido. Sem custos nem aluguel.</p>', f'{len(T)} trades')


def bloco_setores(C: dict, IB: dict) -> str:
    itens = C.get("itens") or []
    if not itens or not (IB.get("hoje") or IB.get("ultimo")):
        return ""
    P = IB.get("papeis") or {}
    contrib: dict[str, float] = {}; peso_ok = 0.0; movs = []
    for it in itens:
        q = P.get(it["cod"]) or {}
        r1 = q.get("r1")
        if r1 is None:
            continue
        w = float(it.get("peso") or 0)
        contrib[it["setor"]] = contrib.get(it["setor"], 0.0) + w * r1
        peso_ok += w; movs.append((it["cod"], r1, w * r1))
    if not contrib:
        return ""
    linhas = sorted(contrib.items(), key=lambda x: -x[1])
    movs.sort(key=lambda x: -x[2])
    top = "".join(f'<li><b>{c}</b><span class="{B.dlt_cls(r)}">{B.pct(r)}</span><small>{("+" if k > 0 else "")}{B.num(k, 2)} p.p.</small></li>' for c, r, k in movs[:4] + movs[-4:][::-1])
    tot = sum(contrib.values())
    # papéis de cada setor: dia (vigia), 5 pregões e ano (COTAHIST) — acordeão nativo, sem JS obrigatório
    hoje = date.today().isoformat(); ano0 = f"{date.today().year}-01-01"
    def jan(it):
        q = P.get(it["cod"]) or {}
        preco, r1 = q.get("preco"), q.get("r1")
        s = [(d, v) for d, v in b3.serie(it["cod"]) if d < hoje and v]
        r5 = (preco / s[-5][1] - 1) if (preco and len(s) >= 5) else None
        base = next((v for d, v in reversed(s) if d < ano0), None)
        ry = (preco / base - 1) if (preco and base) else None
        return r1, r5, ry
    det = []
    for setor, c in linhas:
        its = sorted([it for it in itens if it["setor"] == setor and (P.get(it["cod"]) or {}).get("r1") is not None], key=lambda i: -float(i.get("peso") or 0))
        rows = ""
        for it in its:
            r1, r5, ry = jan(it)
            rows += (f'<tr><td>{it["cod"]}</td><td>{B.num(float(it.get("peso") or 0), 1)}%</td><td class="{B.dlt_cls(r1)}">{B.pct(r1)}</td>'
                     f'<td class="{B.dlt_cls(r5)}">{B.pct(r5)}</td><td class="{B.dlt_cls(ry)}">{B.pct(ry)}</td><td>{("+" if (float(it.get("peso") or 0) * r1) > 0 else "")}{B.num(float(it.get("peso") or 0) * r1, 2)}</td></tr>')
        det.append(f'<details data-setor="{html.escape(setor)}"><summary><span>{html.escape(setor)}</span><small>{len(its)} {'papel' if len(its) == 1 else 'papéis'}</small><b class="{B.dlt_cls(c)}">{("+" if c > 0 else "")}{B.num(c, 2)} p.p.</b></summary>'
                   f'<table><thead><tr><th>Papel</th><th>Peso</th><th>Dia</th><th>5 d</th><th>Ano</th><th>p.p.</th></tr></thead><tbody>{rows}</tbody></table></details>')
    js = ("<script>document.querySelectorAll('svg g[data-setor]').forEach(function(g){g.addEventListener('click',function(){"
          "var d=[].slice.call(document.querySelectorAll('details[data-setor]')).filter(function(x){return x.dataset.setor===g.dataset.setor;})[0];if(!d)return;"
          "document.querySelectorAll('details[data-setor]').forEach(function(x){if(x!==d)x.open=false;});d.open=true;d.scrollIntoView({behavior:'smooth',block:'center'});});});</script>")
    return _card("Ibov por setor" + (" hoje" if IB.get("hoje") else f' · {IB["sessao"][8:10]}/{IB["sessao"][5:7]}'), svg_hbar(linhas, chaves=[s for s, _ in linhas]) + f'<ul class="lista dupla">{top}</ul>'
                 + f'<p class="nota">Contribuição = peso × variação do papel; soma {("+" if tot > 0 else "")}{B.num(tot, 2)} p.p. com {B.num(peso_ok, 0)}% da carteira cotada. Toque num setor (barra ou lista) para ver os papéis.</p>'
                 + "".join(det) + js, IB["rotulo"])


def bloco_fluxo() -> str:
    from fontes import b3_bdi
    F = _j("fluxo_investidores.json", {}) or {}
    serie = b3_bdi.serie_diaria(F) if F else []          # diário coletado + histórico de terceiros (antes era só o histórico, parava no mês anterior)
    if not serie:
        return ""
    by = {r["data"]: r for r in serie}
    ds = [r["data"] for r in serie][-6:]
    mes = ds[-1][:7]
    tipos = ("estrangeiro", "institucional", "pessoa física", "inst. financeira", "outros")   # as 5 categorias da B3: a linha soma zero
    mtd = {k: sum((by[d].get(k) or 0) for d in by if d.startswith(mes)) / 1e3 for k in tipos}
    rows = "".join(f'<tr><td>{d[8:10]}/{d[5:7]}</td>' + "".join(f'<td class="{B.dlt_cls(by[d].get(k))}">{B.num((by[d].get(k) or 0) / 1e3, 2)}</td>' for k in tipos) + "</tr>" for d in ds[::-1])
    rows = f'<tr class="tot"><td>{MESES[int(mes[5:]) - 1]}/{mes[2:4]} até aqui</td>' + "".join(f'<td class="{B.dlt_cls(v)}">{B.num(v, 1)}</td>' for v in mtd.values()) + "</tr>" + rows
    return _card("Fluxo na B3 (R$ bi)", f'<table><thead><tr><th>Dia</th><th>Estr.</th><th>Inst.</th><th>PF</th><th>IF</th><th>Outros</th></tr></thead><tbody>{rows}</tbody></table><p class="nota">Saldo diário por tipo de investidor (B3): estrangeiro, institucional, pessoa física, instituição financeira e outros (empresas, governo, clubes). Cada linha soma zero: todo negócio tem um comprador e um vendedor. Publicado com 2 dias de atraso.</p>', f'até {ds[-1][8:10]}/{ds[-1][5:7]}')


def bloco_liquidez(IB: dict) -> str:
    try:
        from fontes import b3_volume
        S = b3_volume.serie()
    except Exception:
        S = []
    if not S:
        return ""
    d, r = S[-1]
    liq = lambda x: x["total"] - x.get("indice", 0)          # sem o IBOV11 (exercício de opções de Ibovespa no vencimento)
    serie = [[dd, liq(x) / 1e9] for dd, x in S]
    m21 = sum(v for _, v in serie[-22:-1]) / 21
    ano = [v for dd, v in serie if dd[:4] == d[:4]]
    ant = [v for dd, v in serie if dd[:4] == str(int(d[:4]) - 1)]
    ib = IB.get("ibov") or {}
    ex = f' · fora R$ {B.num(r["indice"] / 1e9, 1)} bi de exercício de opções de Ibovespa' if r.get("indice", 0) > 1e9 else ""
    tiles = (_tile(f"B3 à vista {d[8:10]}/{d[5:7]}", B.num(serie[-1][1], 1, "R$ ", " bi"), f'{B.num(serie[-1][1] / m21, 2, suf="x")} da média de 21 pregões{ex}')
             + _tile(f"Média {d[:4]}", B.num(sum(ano) / len(ano), 1, "R$ ", " bi"), f'{len(ano)} pregões' + (f' · {int(d[:4]) - 1}: R$ {B.num(sum(ant) / len(ant), 1)} bi' if ant else ""))
             + (_tile("B3 hoje (projetado)", B.num(ib["b3_proj"] / 1e9, 1, "R$ ", " bi"),
                      f'papéis do Ibov R$ {B.num(ib["fin_proj"] / 1e9, 1)} bi ({B.num(ib["fin_proj"] / ib["fin_med"], 2, suf="x")} a média de 21) · até agora R$ {B.num(ib["fin_acum"] / 1e9, 1)} bi')
                if (IB.get("hoje") and ib.get("b3_proj") and ib.get("fin_med") and ib.get("fin_acum"))
                else _tile("Ibov hoje (projetado)", B.num(ib.get("vrel"), 2, suf="x") if IB.get("hoje") else "—", "volume dos papéis do índice vs média de 21, projetado para o pregão"))
             + _tile("Negócios", B.num(r["negocios"] / 1e6, 2, suf=" mi"), f'{int(r["papeis"])} códigos negociados'))
    mm21 = [[serie[i][0], sum(v for _, v in serie[max(0, i - 20):i + 1]) / len(serie[max(0, i - 20):i + 1])] for i in range(len(serie))]
    g = svg_volume(serie[-252:], mm21[-252:])                  # últimos 12 meses (pedido 14/10: a série desde 2019 ficava longa demais no celular)
    return _card("Liquidez", f'<div class="tiles">{tiles}</div>{g}<p class="nota">Volume diário de toda a B3 à vista (cinza) e média de 21 pregões (laranja), R$ bi, últimos 12 meses. '
                 'Sem o IBOV11: no vencimento de opções de Ibovespa o exercício entra como negócio à vista e infla o dia.</p>')


def bloco_ust() -> str:
    """Curva de Treasuries (U.S. Treasury): hoje vs 1 semana, 1 mês e 1 ano; Δ em bps por vértice numa tabela curta."""
    from fontes import ust
    D = ust.ler()
    S = D.get("serie") or {}
    if len(S) < 260:
        return ""
    rot = D.get("rotulos") or ust.ROTULOS
    ds = list(S)
    d0 = ds[-1]
    def antes(dias):
        alvo = (date.fromisoformat(d0) - timedelta(days=dias)).isoformat()
        return next((d for d in reversed(ds) if d <= alvo), None)
    VERDE, AMBAR = "#1baf7a", "#c98500"                      # o CSS do celular não tem --s3/--s4/--axis
    g = B.svg_curva_ust(W=400, H=170, cab=False).replace("var(--axis)", "var(--mut)").replace("var(--s3)", VERDE).replace("var(--s4)", AMBAR)
    cores = [("hoje", "var(--s1)", d0), ("dia ant.", AMBAR, ds[-2] if len(ds) > 1 else None), ("1 semana", "var(--s2)", antes(7)),
             ("1 mês", VERDE, antes(30)), ("1 ano", "var(--mut)", antes(365))]
    leg = "".join(f'<span style="margin-right:10px;white-space:nowrap"><i style="display:inline-block;width:12px;height:0;border-top:{"3px dashed" if l in ("dia ant.", "1 ano") else "3px solid"} {c};vertical-align:3px;margin-right:4px"></i>{l} {d[8:]}/{d[5:7]}{"/" + d[2:4] if l == "1 ano" else ""}</span>' for l, c, d in cores if d)
    h = S[d0]
    rows = ""
    for k in ("2a", "10a", "30a"):
        i = rot.index(k)
        cel = "".join(f'<td class="{B.dlt_cls(-(h[i] - S[d][i]))}">{(h[i] - S[d][i]) * 100:+.0f}</td>' if d and S[d][i] is not None and h[i] is not None else "<td>—</td>" for _, _, d in cores[1:])
        rows += f'<tr><td>{k}</td><td>{B.num(h[i], 2)}%</td>{cel}</tr>'
    i2, i10 = rot.index("2a"), rot.index("10a")
    s2s10 = (h[i10] - h[i2]) * 100
    tab = f'<table><thead><tr><th>Prazo</th><th>Hoje</th><th>Δ 1 dia</th><th>Δ 1 sem</th><th>Δ 1 mês</th><th>Δ 1 ano</th></tr></thead><tbody>{rows}</tbody></table>'
    return _card("Juros americanos", f'<p class="nota" style="margin-top:0">{leg}</p>{g}{tab}<p class="nota">Treasuries nominais (par yield, U.S. Treasury). Δ em bps. Inclinação 2a–10a: {s2s10:+.0f} bps.</p>', f"{d0[8:]}/{d0[5:7]}")


def bloco_juro_real(M: dict) -> str:
    """Juro real de 10 anos: Brasil (NTN-B com duration constante de 10 anos) × EUA (TIPS) × Reino Unido (BoE), série inteira
    desde 2006, e tabela com o nível de hoje e as variações; prêmio do Brasil sobre o TIPS na última linha."""
    br = [[r[0], r[1]] for r in (M.get("ntnb_d10") or [])]
    if len(br) < 2:
        return ""
    VERDE = "#1baf7a"
    tips = [r for r in (M.get("tips10") or []) if r[0] >= br[0][0]]
    uk = [r for r in (M.get("uk_real10") or []) if r[0] >= br[0][0]]
    prem, med = B.premio_real(M)
    S = [("Brasil", "var(--s1)", br), ("EUA (TIPS)", "var(--s2)", tips), ("Reino Unido", VERDE, uk)]
    S = [x for x in S if x[2]]
    W, H, ML, MR, MT, MB = 400, 170, 26, 44, 8, 18
    t0, t1 = date.fromisoformat(br[0][0]), date.fromisoformat(max(x[2][-1][0] for x in S))
    lo = min(0, min(v for _, _, p in S for _, v in p)); hi = max(v for _, _, p in S for _, v in p) * 1.05
    X = lambda d: ML + (date.fromisoformat(d) - t0).days / max(1, (t1 - t0).days) * (W - ML - MR)
    Y = lambda v: MT + (hi - v) / (hi - lo) * (H - MT - MB)
    o = [f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="Juro real de 10 anos: Brasil, EUA e Reino Unido">']
    for t in range(int(lo) - (lo < 0), int(hi) + 1, 2):
        if lo <= t <= hi:
            o.append(f'<line x1="{ML}" x2="{W - MR}" y1="{Y(t):.1f}" y2="{Y(t):.1f}" class="grid"/><text class="tick" x="{ML - 4}" y="{Y(t) + 4:.1f}" text-anchor="end">{t}</text>')
    for a in range(t0.year + 1, t1.year + 1, 4):
        o.append(f'<text class="tick" x="{X(f"{a}-01-01"):.1f}" y="{H - 5}" text-anchor="middle">{str(a)[2:]}</text>')
    for _, cor, p in S:
        passo = max(1, len(p) // 900)                       # ~900 pontos por linha bastam na largura do celular
        pts = p[::passo] + ([p[-1]] if (len(p) - 1) % passo else [])
        o.append(f'<path class="line" style="stroke:{cor};stroke-width:1.4" d="{" ".join(f"{chr(77) if i == 0 else chr(76)}{X(d):.1f},{Y(v):.1f}" for i, (d, v) in enumerate(pts))}"/>')
    ys = sorted(((Y(p[-1][1]), cor, p[-1][1]) for _, cor, p in S), key=lambda x: x[0])
    ult = -99
    for y, cor, v in ys:                                     # rótulos de fim de linha sem sobreposição
        y = max(y, ult + 12); ult = y
        o.append(f'<text class="endlab" x="{W - MR + 4}" y="{y + 4:.1f}" style="fill:{cor}">{B.num(v, 2)}</text>')
    o.append("</svg>")
    leg = "".join(f'<span style="margin-right:10px;white-space:nowrap"><i style="display:inline-block;width:12px;height:3px;background:{c};vertical-align:3px;margin-right:4px"></i>{n}</span>' for n, c, _ in S)
    def antes(p, dias):
        alvo = (date.fromisoformat(p[-1][0]) - timedelta(days=dias)).isoformat()
        return next((v for d, v in reversed(p) if d <= alvo), None)
    def linha(nome, p, suf="%"):
        h = p[-1][1]
        cel = "".join(f'<td class="{B.dlt_cls(-(h - a))}">{(h - a) * 100:+.0f}</td>' if a is not None else "<td>—</td>"
                      for a in (p[-2][1] if len(p) > 1 else None, antes(p, 30), antes(p, 365)))
        return f'<tr><td>{nome}</td><td>{B.num(h, 2)}{suf}</td>{cel}</tr>'
    rows = "".join(linha(n, p) for n, _, p in S) + (linha("Prêmio BR−EUA", prem, " p.p.") if prem else "")
    tab = f'<table><thead><tr><th></th><th>Hoje</th><th>Δ 1 dia</th><th>Δ 1 mês</th><th>Δ 1 ano</th></tr></thead><tbody>{rows}</tbody></table>'
    d = br[-1][0]
    return _card("Juro real 10 anos", f'<p class="nota" style="margin-top:0">{leg}</p>{"".join(o)}{tab}'
                 f'<p class="nota">% a.a. acima da inflação. Brasil: NTN-B com juros semestrais interpolada no ponto de duration de 10 anos (Tesouro Direto, taxa da manhã). '
                 f'EUA: TIPS de 10 anos (FRED). Reino Unido: curva real spot de 10 anos do Bank of England (gilts indexados ao RPI). '
                 f'Δ em bps. Prêmio BR−EUA médio desde 2006: {B.num(med, 1)} p.p.</p>', f"{d[8:]}/{d[5:7]}")


def svg_linhas_m(S: list[tuple[str, str, list[list]]], W=340, H=160, dec=1, passo_anos=4, zero=False, rotulo="") -> str:
    """Linhas estáticas para o celular (série inteira, sem interação): eixo de anos, grade e rótulo de fim de linha.
    S = [(nome, cor, [[data ISO, v], ...]), ...]; 4º item opcional = estilo CSS extra da linha."""
    S = [s for s in S if len(s[2]) > 1]
    if not S:
        return ""
    ML, MR, MT, MB = 30, 44, 8, 18
    t0 = min(date.fromisoformat(s[2][0][0]) for s in S); t1 = max(date.fromisoformat(s[2][-1][0]) for s in S)
    vs = [v for s in S for _, v in s[2]]
    lo, hi = min(vs + ([0] if zero else [])), max(vs + ([0] if zero else []))
    pad = (hi - lo) * 0.06 or 1; lo, hi = lo - pad, hi + pad
    X = lambda d: ML + (date.fromisoformat(d) - t0).days / max(1, (t1 - t0).days) * (W - ML - MR)
    Y = lambda v: MT + (hi - v) / (hi - lo) * (H - MT - MB)
    passo = next(p for p in (1, 2, 2.5, 5, 10, 20, 25, 50, 100) if (hi - lo) / p <= 5)
    o = [f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="{rotulo}">']
    t = math.ceil(lo / passo) * passo
    while t <= hi:
        o.append(f'<line x1="{ML}" x2="{W - MR}" y1="{Y(t):.1f}" y2="{Y(t):.1f}" class="{"ref" if zero and abs(t) < 1e-9 else "grid"}"/>'
                 + (f'<text class="tick" x="{ML - 4}" y="{Y(t) + 4:.1f}" text-anchor="end">{B.num(t, 0 if passo >= 1 else 1)}</text>'
                    if Y(t) < H - MB - 6 else ""))                    # colado no eixo x: só a grade (o rótulo bateria no ano)
        t += passo
    for a in range(t0.year + 1, t1.year + 1, passo_anos):
        o.append(f'<text class="tick" x="{X(f"{a}-01-01"):.1f}" y="{H - 5}" text-anchor="middle">{str(a)[2:]}</text>')
    for s in S:
        o.append(f'<path class="line" style="stroke:{s[1]};stroke-width:1.5;{s[3] if len(s) > 3 else ""}" '
                 f'd="{" ".join(f"{chr(77) if i == 0 else chr(76)}{X(d):.1f},{Y(v):.1f}" for i, (d, v) in enumerate(s[2]))}"/>')
    ult = -99
    for y, cor, v in sorted(((Y(s[2][-1][1]), s[1], s[2][-1][1]) for s in S), key=lambda x: x[0]):
        y = max(y, ult + 14); ult = y                       # endlab de 12 px: 14 px de folga entre rótulos
        o.append(f'<text class="endlab" x="{W - MR + 4}" y="{y + 4:.1f}" style="fill:{cor}">{B.num(v, dec)}</text>')
    o.append("</svg>")
    return "".join(o)


def _legenda_m(S) -> str:
    return '<p class="nota" style="margin:2px 0 0">' + "".join(
        f'<span style="margin-right:10px;white-space:nowrap"><i style="display:inline-block;width:12px;height:3px;background:{c};vertical-align:3px;margin-right:4px"></i>{n}</span>'
        for n, c, *_ in S) + "</p>"


def bloco_contas_nacionais(M: dict) -> str:
    """Contas Nacionais Trimestrais do IBGE: PIB (t/t−1, contra o ano anterior, 4 trimestres), componentes, investimento e
    poupança; mesmos dados dos slides contas-* do Painel (data/contas_nacionais.json)."""
    from fontes import ibge
    D = ibge.ler()
    T = D.get("taxas") or {}
    if not T.get("4t", {}).get("pib"):
        return ""
    I, R, tq = ibge.indicadores(D), D["rotulos"], ibge.tri(D["ultimo"])
    ult = lambda k, v, n=0: (T[v].get(k) or [[None, None]] * (n + 1))[-1 - n][1]
    sg = lambda v, dec=1: B.num(v, dec, "+" if v and v > 0 else "", "%") if v is not None else "—"
    inv, poup, fin = I.get("inv_4t") or [], I.get("poup_4t") or [], I.get("fin_4t") or []
    fp = (M.get("focus_todos") or {}).get("PIB Total") or {}
    a0 = str((M.get("anos") or [date.today().year])[0])
    f0 = (fp.get(a0) or [[None, None]])[-1][1]; f1 = (fp.get(str(int(a0) + 1)) or [[None, None]])[-1][1]
    tiles = (_tile(f"PIB t/t−1 ({tq})", sg(ult("pib", "tt")), f"dessaz.; anterior {sg(ult('pib', 'tt', 1))}", B.dlt_cls(ult("pib", "tt")))
             + _tile("PIB 4 trimestres", sg(ult("pib", "4t")), f"contra {tq[:2]}{int(tq[2:]) - 1:02d}: {sg(ult('pib', 'aa'))}")
             + _tile("Investimento", B.num(inv[-1][1], 1, suf="% PIB") if inv else "—", "FBCF, 4 trimestres")
             + _tile("Poupança", B.num(poup[-1][1], 1, suf="% PIB") if poup else "—",
                     (f"necessidade de financ. {B.num(-fin[-1][1], 1, suf='%')}" if fin[-1][1] < 0 else f"capacidade de financ. {B.num(fin[-1][1], 1, suf='%')}") if fin else ""))
    S1 = [("acumulado em 4 tri", "var(--ink)", T["4t"]["pib"]), ("contra o ano anterior", "var(--s1)", T["aa"]["pib"], "stroke-width:1")]
    g1 = svg_linhas_m(S1, zero=True, rotulo="PIB: crescimento em volume")
    rows = []
    for k in ["pib", "agro", "industria", "servicos", "familias", "governo", "fbcf", "exportacao", "importacao"]:
        if T["tt"].get(k):
            v = [ult(k, "tt"), ult(k, "aa"), ult(k, "4t")]
            nome = "<b>PIB</b>" if k == "pib" else R[k].replace("Investimento (FBCF)", "Investimento").replace("Consumo das famílias", "Famílias").replace("Consumo do governo", "Governo")
            rows.append(f'<tr><td>{nome}</td>{"".join(f"<td class={chr(34)}{B.dlt_cls(x)}{chr(34)}>{sg(x)}</td>" for x in v)}</tr>')
            if k == "servicos":
                rows.append('<tr><td colspan="4" style="color:var(--mut);font-size:12px;padding-top:8px">Demanda</td></tr>')
            if k == "pib":
                rows.append('<tr><td colspan="4" style="color:var(--mut);font-size:12px;padding-top:8px">Oferta</td></tr>')
    tab = f'<table><thead><tr><th></th><th>t/t−1</th><th>a/a</th><th>4 tri</th></tr></thead><tbody>{"".join(rows)}</tbody></table>'
    S2 = [("investimento", "#1baf7a", inv), ("poupança", "var(--s1)", poup)]
    g2 = svg_linhas_m(S2, rotulo="Investimento e poupança, % do PIB")
    foco = f"Focus PIB {a0}: {B.num(f0, 1, suf='%')} · {int(a0) + 1}: {B.num(f1, 1, suf='%')}. " if f0 is not None else ""
    return _card("Contas nacionais", f'<div class="tiles">{tiles}</div><p class="nota" style="margin:10px 0 0"><b>PIB, crescimento em volume (%)</b></p>'
                 f'{_legenda_m(S1)}{g1}{tab}<p class="nota" style="margin:12px 0 0"><b>Investimento e poupança (% do PIB, 4 trimestres)</b></p>{_legenda_m(S2)}{g2}'
                 f'<p class="nota">{foco}IBGE, Contas Nacionais Trimestrais (SIDRA 5932, 1846 e 2072), desde 1996. t/t−1 com ajuste sazonal; a/a = contra o mesmo '
                 f'trimestre do ano anterior; 4 tri = acumulado em 4 trimestres. Investimento = FBCF ÷ PIB; a diferença para a poupança é o financiamento externo.</p>', tq)


def bloco_divida(M: dict) -> str:
    """Dívida pública: bruta (DBGG) e líquida (DLSP) em % do PIB, a dinâmica r − g e o Focus por ano de referência
    (mesmos dados dos slides focus-divida e divida-rg do Painel)."""
    sgs = M.get("sgs") or {}
    db, dl = (sgs.get("13762") or {}).get("serie") or [], (sgs.get("4513") or {}).get("serie") or []
    if len(db) < 13:
        return ""
    D = B._divida_rg(sgs)
    u = D[-1] if D else None
    mes = f"{db[-1][0][5:7]}/{db[-1][0][2:4]}"
    sg = lambda v, dec=1, suf=" p.p.": B.num(v, dec, "+" if v and v > 0 else "", suf)
    tiles = (_tile("Dívida bruta", B.num(db[-1][1], 1, suf="% PIB"), f"{sg(db[-1][1] - db[-13][1])} em 12 meses")
             + _tile("Dívida líquida", B.num(dl[-1][1], 1, suf="% PIB"), f"{sg(dl[-1][1] - dl[-13][1])} em 12 meses" if len(dl) > 13 else ""))
    if u:
        tiles += (_tile("r − g", sg(u["rg"]), f"r {B.num(u['r'], 1, suf='%')} · g {B.num(u['g'], 1, suf='%')}")
                  + _tile("Primário que falta", sg(u["est"] - u["prim"], 1, " p.p."), f"efetivo&nbsp;{B.num(u['prim'], 1, suf='%')} · estabiliza&nbsp;{B.num(u['est'], 1, suf='%')}"))
    S1 = [("bruta (DBGG)", "var(--ink)", db), ("líquida (DLSP)", "var(--s1)", dl)]
    dirp = config.DATA / "focus_longo"
    a0 = (M.get("anos") or [date.today().year])[0]
    rows = []
    for ano in range(a0, a0 + 5):
        cel = []
        for ind in ("Dívida bruta do governo geral", "Dívida líquida do setor público"):
            f = dirp / f"{ind.replace(' ', '_')}_{ano}.json"
            s = [r for r in (json.loads(f.read_text(encoding="utf-8")) if f.exists() else []) if r[1] is not None]
            if not s:
                cel += ["<td>—</td>", "<td>—</td>"]; continue
            alvo = (date.fromisoformat(s[-1][0]) - timedelta(days=91)).isoformat()
            a3 = next((r[1] for r in reversed(s) if r[0] <= alvo), None)
            d3 = round(s[-1][1] - a3, 1) + 0.0 if a3 is not None else None
            cel += [f"<td>{B.num(s[-1][1], 1, suf='%')}</td>", f'<td class="{B.dlt_cls(-(d3 or 0))}">{sg(d3, 1, "") if d3 is not None else "—"}</td>']
        rows.append(f"<tr><td>{ano}</td>{''.join(cel)}</tr>")
    tab = ('<table><thead><tr><th>Focus</th><th>Bruta</th><th>Δ 3m</th><th>Líquida</th><th>Δ 3m</th></tr></thead><tbody>' + "".join(rows) + "</tbody></table>")
    # alavancagem: dívida em R$ × PIB nominal (crescimento de 12 meses) e os últimos 8 trimestres
    P = B._divida_pib(sgs)
    alav = ""
    if P:
        g = [("dívida bruta (R$)", "var(--s2)", [[f"{x['m']}-01", x["g_db"]] for x in P]), ("PIB nominal", "var(--s1)", [[f"{x['m']}-01", x["g_pib"]] for x in P])]
        tri = [x for x in P if x["m"][5:] in ("03", "06", "09", "12")][-8:][::-1]
        cel = lambda v, suf="%", sinal=1: f'<td class="{B.dlt_cls(sinal * v)}">{sg(v, 1, suf)}</td>'
        tab_a = ('<table><thead><tr><th>Tri</th><th>Bruta a/a</th><th>PIB a/a</th><th>Bruta ÷ PIB</th><th>Δ 12m</th></tr></thead><tbody>'
                 + "".join(f'<tr><td>{int(x["m"][5:]) // 3}T{x["m"][2:4]}</td><td>{sg(x["g_db"], 1, "%")}</td>{cel(x["g_pib"])}<td>{B.num(x["dbp"], 1, suf="%")}</td>{cel(x["d_dbp"], "", -1)}</tr>' for x in tri)
                 + "</tbody></table>")
        u2 = P[-1]
        alav = (f'<h3 class="sub" style="margin:16px 0 6px">Dívida × PIB · crescimento em 12 meses</h3>'
                f'<div class="tiles">{_tile("Dívida bruta (R$)", sg(u2["g_db"], 1, "%"), B.num(u2["db"] / 1e6, 2, "R$&nbsp;", "&nbsp;tri"))}'
                f'{_tile("PIB nominal", sg(u2["g_pib"], 1, "%"), B.num(u2["pib"] / 1e6, 2, "R$&nbsp;", "&nbsp;tri em 12m"))}</div>'
                f'{_legenda_m(g)}{svg_linhas_m(g, passo_anos=3, zero=True, rotulo="Dívida × PIB")}{tab_a}')
    return _card("Dívida pública", f'<div class="tiles">{tiles}</div>{_legenda_m(S1)}{svg_linhas_m(S1, passo_anos=3, rotulo="Dívida pública")}{tab}{alav}'
                 f'<p class="nota">BCB SGS 13762 (DBGG, metodologia 2008) e 4513 (DLSP), % do PIB, mensal. r = juro implícito (NFSP nominal − primário, '
                 f'sobre a dívida bruta média de 12 meses); g = PIB nominal de 12 meses; primário que estabiliza = d × (r − g)/(1 + g). '
                 f'Focus: mediana por ano de referência; Δ 3m em p.p. (vermelho = expectativa de dívida subiu). Dívida × PIB: 13761 (DBGG, R$) e 4382 (PIB de 12 meses, R$ correntes; '
                 f'o último mês é estimativa do BCB); Δ 12m da razão em p.p., vermelho = alavancagem subiu.</p>', mes)


def bloco_di(DI: dict) -> str:
    vert = DI.get("vertices") or {}
    if not vert:
        return ""
    from fontes import di
    d_ant, ant = di.vertices_anterior((DI.get("hora") or "")[:10] or None, contratos_base=vert.get("_contratos"))
    sub = f'{(DI.get("hora") or "")[11:16]} · tracejado = {d_ant[8:10]}/{d_ant[5:7]}' if d_ant else "% a.a."
    return _card("Curva DI", svg_curva_di(vert, ant) + tabela_di(vert, ant, d_ant)
                 + '<p class="nota">Vértices de prazo constante interpolados (flat-forward) dos contratos líquidos (B3 via MT5). Ontem = fechamento D1 dos mesmos contratos. Δ em pontos-base; verde = taxa caiu.</p>', sub)


def bloco_dap(DP: dict) -> str:
    """Curva de juro real (futuros DAP = cupom de IPCA, a NTN-B sintética): mesmo formato do card da curva DI."""
    vert = DP.get("vertices") or {}
    if not vert:
        return ""
    from fontes import dap
    d_ant, ant = dap.vertices_anterior((DP.get("hora") or "")[:10] or None, contratos_base=vert.get("_contratos"))
    sub = f'{(DP.get("hora") or "")[11:16]} · tracejado = {d_ant[8:10]}/{d_ant[5:7]}' if d_ant else "% a.a. + IPCA"
    return _card("Curva de juro real (DAP)", svg_curva_di(vert, ant, maxa=30, ticks=(2, 5, 10, 15, 20, 30)) + tabela_di(vert, ant, d_ant)
                 + '<p class="nota">Cupom de IPCA (DAP, B3 via MT5) = juro real da NTN-B sintética, % a.a. acima do IPCA. Vértices de prazo constante (flat-forward) dos contratos com negócio ou bid/ask vivo; a ponta de 2045-2055 vem do meio do spread. Δ em pontos-base; verde = taxa caiu.</p>', sub)


# ----------------------------------------------------------------------------------------------------- página
CSS = r"""
:root{color-scheme:light dark;--bg:#f4f1ea;--sf:#fbfaf6;--ink:#15171b;--ink2:#4b4e54;--mut:#8a8d92;--grid:#e6e2d8;--ring:rgba(21,23,27,.09);--s1:#2f5fd0;--s2:#e06a2a;--up:#1f8a4c;--dn:#c8362b;--chip:#ebe7dd}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#0e1013;--sf:#161920;--ink:#f1eee6;--ink2:#c2bfb6;--mut:#858892;--grid:#262a32;--ring:rgba(255,255,255,.09);--s1:#5b8cff;--s2:#ff8a4c;--up:#4cc06a;--dn:#ff6b5e;--chip:#1e222b}}
:root[data-theme="dark"]{--bg:#0e1013;--sf:#161920;--ink:#f1eee6;--ink2:#c2bfb6;--mut:#858892;--grid:#262a32;--ring:rgba(255,255,255,.09);--s1:#5b8cff;--s2:#ff8a4c;--up:#4cc06a;--dn:#ff6b5e;--chip:#1e222b}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.4 -apple-system,"SF Pro Text","Segoe UI",system-ui,sans-serif;padding:env(safe-area-inset-top) env(safe-area-inset-right) env(safe-area-inset-bottom) env(safe-area-inset-left)}
main{max-width:560px;margin:0 auto;padding:0 16px 40px}
header.top{position:sticky;top:0;z-index:2;background:color-mix(in srgb,var(--bg) 88%,transparent);backdrop-filter:blur(10px);padding:12px 0 8px;display:flex;align-items:baseline;gap:8px;flex-wrap:wrap}
header.top h1{font:600 20px/1.2 -apple-system,"SF Pro Display",system-ui,sans-serif;margin:0;letter-spacing:-.01em}
.chip{font:12px/1 system-ui;background:var(--chip);color:var(--ink2);padding:5px 8px;border-radius:999px;white-space:nowrap}
header.top a{margin-left:auto;font-size:13px;color:var(--s1);text-decoration:none}
.card{background:var(--sf);border:1px solid var(--ring);border-radius:16px;padding:14px 14px 10px;margin:12px 0}
.card h2{font:600 15px/1.2 -apple-system,system-ui,sans-serif;margin:0 0 10px;display:flex;align-items:baseline;gap:8px}
.card h2 small{font-weight:400;color:var(--mut);font-size:12px;margin-left:auto}
.tiles{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.tile{background:var(--bg);border-radius:12px;padding:9px 10px;min-height:64px}
.tile .l{font-size:12px;color:var(--mut);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tile .v{font:600 20px/1.15 -apple-system,"SF Pro Display",system-ui,sans-serif;font-variant-numeric:tabular-nums;margin:2px 0}
.tile .d{font-size:12px;color:var(--ink2);line-height:1.25}
.up{color:var(--up)}.dn{color:var(--dn)}.flat{color:var(--ink2)}
.chart{width:100%;height:auto;display:block}
.chart .line{fill:none;stroke-width:2;stroke-linejoin:round;stroke-linecap:round}.chart .grid{stroke:var(--grid);stroke-width:1}.chart .ref{stroke:var(--mut);stroke-width:1;stroke-dasharray:4 4}
.chart .tick{font-size:11px;fill:var(--mut)}.chart .cap{font-size:11px;fill:var(--ink2);paint-order:stroke;stroke:var(--sf);stroke-width:3px}.chart .dot{stroke:var(--sf);stroke-width:1.2}.chart .lab{font-size:12px;fill:var(--ink2)}.chart .endlab{font-size:12px;font-weight:600;fill:var(--ink)}
.spark{width:150px;height:40px;flex:none}.spark .line{fill:none;stroke-width:1.6}
ul.lista{list-style:none;margin:0;padding:0}ul.lista li{display:grid;grid-template-columns:72px 64px 1fr;gap:6px;align-items:baseline;padding:8px 0;border-top:1px solid var(--grid);font-variant-numeric:tabular-nums}
ul.lista li:first-child{border-top:0}ul.lista li b{font-weight:600}ul.lista li small{color:var(--ink2);font-size:13px;line-height:1.3}
ul.lista.dupla li{grid-template-columns:72px 64px 1fr;padding:5px 0}
ul.cob{list-style:none;margin:0;padding:0}ul.cob li{padding:9px 0;border-top:1px solid var(--grid)}ul.cob li:first-child{border-top:0}
.cob .r1{display:flex;align-items:baseline;gap:8px;font-variant-numeric:tabular-nums}.cob .r1 b{font-size:16px}.cob .r1 small{color:var(--mut);font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1}
.cob .r1 .px{font-weight:600}.cob .r2{display:flex;gap:10px;align-items:center;margin-top:4px}.cob .r2 small{color:var(--ink2);font-size:12.5px}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums;font-size:14px}th{font-weight:500;color:var(--mut);text-align:right;padding:4px 0;border-bottom:1px solid var(--grid)}th:first-child,td:first-child{text-align:left}td{text-align:right;padding:6px 0;border-top:1px solid var(--grid)}tr.tot td{font-weight:600;border-top:0}
.nota{font-size:12px;color:var(--mut);margin:8px 0 2px;line-height:1.35}.empty{color:var(--mut);margin:6px 0}
svg g.row{cursor:pointer}svg g.row:active rect:first-child{fill:var(--chip)}
details{border-top:1px solid var(--grid)}details summary{list-style:none;display:flex;align-items:baseline;gap:8px;padding:10px 0;cursor:pointer;font-variant-numeric:tabular-nums;-webkit-tap-highlight-color:transparent}
details summary::-webkit-details-marker{display:none}details summary::before{content:"›";color:var(--mut);width:10px;display:inline-block;transition:transform .15s}details[open] summary::before{transform:rotate(90deg)}
details summary span{flex:1;font-weight:600}details summary small{color:var(--mut);font-size:12px}details summary b{font-weight:600}details table{margin:0 0 8px;font-size:13.5px}details td,details th{padding:4px 0}
footer{font-size:12px;color:var(--mut);padding:8px 2px 0;line-height:1.4}footer a{color:var(--s1)}
.vset summary .n{font-size:15px}.vset summary .n,.vcab .n{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.vset summary>b,.vset summary>span:not(.n),.vcab>b,.vcab>span:not(.n){width:48px;flex:none;text-align:right}
.vcab{display:flex;gap:8px;font-size:12px;color:var(--mut);padding:8px 0 4px 18px}.vcab b{font-weight:500}.vset table{font-size:13px;margin:0 0 10px}
h3.sub{font:600 13px/1.2 -apple-system,system-ui,sans-serif;color:var(--ink2);margin:14px 0 4px}
"""

def bloco_valuation(M: dict) -> str:
    """Múltiplos 12m à frente do Ibov (BTG Stock Guide + PL da CVM) e por setor; tocar no setor abre as empresas (<details>)."""
    try:
        V = B.valuation_memo(M)
    except Exception:
        V = None
    if not V or not V.get("ibov_hoje"):
        return ""
    ib, ini = V["ibov"], V["ini"]
    dd = f"{ini[8:]}/{ini[5:7]}"
    dx = lambda v: B.num(v, 1, "+" if (v or 0) > 0 else "", "x")
    x1 = lambda v: B.num(v, 1, suf="x")
    ntnb = ((M.get("ntnb_2035") or [[None, None]])[-1] or [None, None])[1]
    ey = 1 / V["ibov_hoje"]
    tiles = (_tile("Ibov P/L 12m", x1(V["ibov_hoje"]), f'{dx(V["ibov_hoje"] - ib[0][1])} desde {dd}' if ib else "")
             + _tile("Ex-Petro e Vale", x1(V["ibov_ex_hoje"]), f'EV/EBITDA {x1(V.get("ibov_ev"))}')
             + _tile("P/VP · DY 12m", f'{B.num(V.get("ibov_pvp"), 2, suf="x")}', f'DY {B.pct(V.get("ibov_dy"), 1, sinal=False)}')
             + _tile("Earnings yield", B.pct(ey, 1, sinal=False), f'EY − NTN-B 2035: {B.num(ey * 100 - ntnb, 1, suf=" pp")}' if ntnb else ""))
    lin = {r["cod"]: r for r in V["linhas"]}
    a1 = V["ano0"] + 1
    def emp(tk):
        r = lin[tk]
        fonte = '<small> JPM</small>' if r.get("base") == "JPM" else ""
        return (f'<tr><td>{tk}</td><td><b>{x1(r["pl12"])}</b>{fonte}</td><td>{x1(r["ev12"])}</td><td>{B.num(r["pvp"], 2, suf="x")}</td>'
                f'<td>{B.pct(r["dy12"], 0, sinal=False)}</td><td class="{B.dlt_cls(r["rev"])}">{B.pct(r["rev"], 0)}</td></tr>')
    sets = ""
    for r in V["setores"]:
        d_pl = (r["pl"] - r["pl_ini"]) if (r["pl"] and r["pl_ini"]) else None
        # 02/12/2026: empresa a empresa voltou ao aberto (pedido dele; o desktop já mostra o mesmo guia do BTG aberto)
        filhos = "".join(emp(tk) for tk in sorted(r["tks"], key=lambda t: lin[t]["pl12"] or 999))
        filhos += "".join(emp(tk).replace(f"<td>{tk}</td>", f"<td>{tk}<small> fora</small></td>", 1) for tk in sorted(r.get("fora") or [], key=lambda t: lin[t]["pl12"] or 999))
        sets += (f'<details class="vset"><summary><span class="n">{html.escape(r["setor"])}</span><b>{x1(r["pl"])}</b>'
                 f'<span class="{B.dlt_cls(-d_pl if d_pl is not None else None)}">{dx(d_pl)}</span><span class="{B.dlt_cls(r["rev"])}">{B.pct(r["rev"])}</span></summary>'
                 f'<table><thead><tr><th>Papel</th><th>P/L</th><th>EV/EB.</th><th>P/VP</th><th>DY</th><th>Rev.</th></tr></thead><tbody>{filhos}</tbody></table></details>')
    RV = V.get("revisoes") or {}
    jan = "1 mês" if any(m["cel"].get("1 mês") for m in RV.get("mapa", [])) else "1 sem"
    COR = {"cortes disseminados": "var(--dn)", "corte pontual": "var(--dn)", "upgrades disseminados": "var(--up)", "upgrade pontual": "var(--up)"}
    rv = sorted([(m["setor"], m["cel"][jan]) for m in RV.get("mapa", []) if m["cel"].get(jan) and m["cel"][jan]["rot"] != "estável"], key=lambda x: x[1]["inten"])
    li_rv = "".join(f'<li><b>{html.escape(st)}</b><span style="color:{COR[c["rot"]]}">{B.pct(c["inten"])}</span><small>{c["rot"]} · ↓{len(c["dn"])} ↑{len(c["up"])} de {c["n"]}'
                    f'{" · " + c["drv"] if c.get("drv") else ""}</small></li>' for st, c in rv) or '<li><small>nenhum setor com revisão ≥ 1%</small></li>'
    def _ev(e):
        k = "ano1" if "ano1" in e["var"] else "ano0"
        v = e["var"][k]
        r = e.get("relatorio")
        return (f'<li><b>{e["tk"]}</b><span class="{B.dlt_cls(v)}">{B.pct(v, 0) if v is not None else "n.s."}</span>'
                f'<small>{e["data"][8:]}/{e["data"][5:7]} · {html.escape((r["empresa"] + ": " + (r["titulo"] or ""))[:60]) if r else "sem relatório identificado"}</small></li>')
    li_ev = "".join(_ev(e) for e in (RV.get("eventos") or [])[:5])
    bloco_rv = (f'<h3 class="sub">Revisões de lucro {V["ano0"] + 1} · {jan}</h3><ul class="lista dupla">{li_rv}</ul>'
                + (f'<h3 class="sub">Maiores revisões do mês</h3><ul class="lista dupla">{li_ev}</ul>' if li_ev else ""))
    cab = f'<div class="vset vcab"><span class="n">Setor (toque abre)</span><b>P/L</b><span>Δ</span><span>Rev. {str(a1)[2:]}</span></div>'
    return _card("Valuation · múltiplos 12m", f'<div class="tiles">{tiles}</div>{cab}{sets}{bloco_rv}'
                 f'<p class="nota">Preço de tela ÷ lucro, EBITDA e dividendo de {a1 - 1} e {a1} do BTG Stock Guide, interpolados por dias até 31/12; P/VP com o PL dos controladores do último ITR (CVM). '
                 f'Agregados com as quantidades teóricas da carteira do Ibovespa. Δ e revisão desde {dd}; Δ negativo = ficou mais barato.</p>',
                 (f'preços {V["tempo_real"][11:16]} · ' if V.get("tempo_real") else "") + f'guia {V["guia"][8:]}/{V["guia"][5:7]}')


def _ord(d: str) -> int:
    from datetime import date as _d
    return _d.fromisoformat(d[:10]).toordinal()


def _dm(d: str) -> str:
    return f"{d[8:10]}/{d[5:7]}/{d[2:4]}"


def _ajusta_recompra(tk: str, compras: list, hist: dict) -> tuple[list, list, int]:
    """Põe compras e preços na base de ações de HOJE e separa o que não é recompra de mercado.
    1) Desdobramento/grupamento: o histórico (COTAHIST) e os formulários vêm crus; salto de um dia com razão >1.8 ou <0.55
       = evento societário (Vivo 2:1 em 15/04/2025). Antes dele: preço ÷ fator e quantidade × fator (mesma regra do dossiê).
    2) Fora de mercado: compra a mais de 8% do fechamento de TODAS as classes da empresa (ON/PN/unit) = exercício de opção
       de plano de remuneração a preço fixo (Localiza R$ 19.43 e R$ 26.37; Itaú R$ 29), não recompra. Bradesco compra ON e PN:
       por isso compara com todas as classes."""
    import bisect
    precos = [list(x) for x in (hist.get(tk) or [])]
    sp = []
    for i in range(1, len(precos)):
        a, b = precos[i - 1][1], precos[i][1]
        if a and b and (a / b > 1.8 or a / b < 0.55):
            sp.append((precos[i][0], round(a / b) if a / b > 1.8 else 1 / round(b / a)))
    fator = lambda d: __import__("math").prod(f for ds, f in sp if d < ds)
    precos = [[d, p / fator(d)] for d, p in precos]
    adj = [[d, q * fator(d), p / fator(d)] for d, q, p in compras]
    raiz = tk[:4]
    classes = {k: v for k, v in hist.items() if k[:4] == raiz}
    idx = {k: ([d for d, _ in v], v) for k, v in classes.items()}
    out, fora = [], 0
    for d, q, p in adj:
        refs = []
        for ds, v in idx.values():
            i = bisect.bisect_right(ds, d) - 1
            if i >= 0 and v[i][1]:
                refs.append(v[i][1] / fator(d))
        if refs and min(abs(p / r - 1) for r in refs) > 0.08:
            fora += 1
            continue
        out.append([d, q, p])
    return out, precos, fora


def svg_exec_programa(compras: list, pg: dict, ult_mes: str, W=340, H=150) -> str:
    """Atividade do programa vigente (o gráfico do dossiê CVM): ações compradas acumuladas desde o início, dia a dia (pontos =
    pregões com compra), contra o teto (tracejado) e a validade (borda direita). A curva fica plana da última compra até o fim
    do último formulário entregue; dali até hoje ainda não há dado (formulário do mês sai até o dia 10 do seguinte)."""
    from datetime import date as _d
    ini, fim, cap = pg.get("inicio") or pg.get("data_aprovacao"), pg.get("fim"), pg.get("qtd_max")
    if not ini:
        return ""
    hoje = _d.today().isoformat()
    fim_eixo = max(fim or hoje, hoje)
    cs = [(d, q) for d, q, p in compras if ini <= d <= (fim or hoje)]
    acc, pts = 0, [(ini, 0)]
    for d, q in cs:
        acc += q
        pts.append((d, acc))
    cobre = cs[-1][0] if cs else ini
    if ult_mes:
        import calendar
        y, m = int(ult_mes[:4]), int(ult_mes[5:7])
        cobre = f"{ult_mes}-{calendar.monthrange(y, m)[1]:02d}"
    cobre = min(max(cobre, ini), hoje)
    if cobre > pts[-1][0]:
        pts.append((cobre, acc))
    ML, MR, MT, MB = 34, 70, 12, 20
    x0, x1 = _ord(ini), _ord(fim_eixo)
    ymax = max(cap or 0, acc, 1) * 1.08
    X = lambda d: ML + (_ord(d) - x0) / max(1, x1 - x0) * (W - ML - MR)
    Y = lambda v: H - MB - v / ymax * (H - MT - MB)
    o = [f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="execução do programa de recompra">']
    for k in (0, 0.5, 1):
        v = ymax / 1.08 * k if cap else ymax * k
        o.append(f'<line class="grid" x1="{ML}" x2="{W - MR}" y1="{Y(v):.1f}" y2="{Y(v):.1f}"/><text class="tick" x="{ML - 4}" y="{Y(v) + 4:.1f}" text-anchor="end">{v / 1e6:.0f}M</text>')
    if cap:
        o.append(f'<line class="ref" style="stroke:#c98500" x1="{ML}" x2="{W - MR}" y1="{Y(cap):.1f}" y2="{Y(cap):.1f}"/>'
                 f'<text class="cap" x="{W - MR + 4}" y="{Y(cap) + 4:.1f}">teto {cap / 1e6:.0f} mi</text>')
    if fim:
        o.append(f'<line class="ref" style="stroke:var(--dn)" x1="{X(fim):.1f}" x2="{X(fim):.1f}" y1="{MT}" y2="{H - MB}"/>')
    o.append(f'<line class="ref" x1="{X(hoje):.1f}" x2="{X(hoje):.1f}" y1="{MT}" y2="{H - MB}"/><text class="tick" x="{X(hoje):.1f}" y="{MT - 2}" text-anchor="middle">hoje</text>')
    path = "M" + " L".join(f"{X(pts[i][0]):.1f},{Y(pts[i - 1][1] if i else 0):.1f} L{X(pts[i][0]):.1f},{Y(pts[i][1]):.1f}" for i in range(len(pts)))
    o.append(f'<path class="line" style="stroke:var(--up)" d="{path}"/>')
    acc2 = 0
    for d, q in cs:
        acc2 += q
        o.append(f'<circle class="dot" cx="{X(d):.1f}" cy="{Y(acc2):.1f}" r="2.6" style="fill:var(--up)"><title>{_dm(d)}: {q / 1e6:.2f} mi (acum. {acc2 / 1e6:.1f} mi)</title></circle>')
    ya = Y(acc) + 4
    if cap and abs(ya - (Y(cap) + 4)) < 26:                 # não encosta no rótulo do teto: desce abaixo dele
        ya = Y(cap) + 4 + 16
    o.append(f'<text class="endlab" x="{W - MR + 4}" y="{ya:.1f}">{acc / 1e6:.1f} mi</text>'
             + (f'<text class="tick" x="{W - MR + 4}" y="{ya + 13:.1f}">{acc / cap * 100:.0f}% do teto</text>' if cap else ""))
    o.append(f'<text class="tick" x="{ML}" y="{H - 4}">{_dm(ini)}</text>'
             + (f'<text class="tick" x="{X(fim):.1f}" y="{H - 4}" text-anchor="end">validade {_dm(fim)}</text>' if fim else ""))
    o.append("</svg>")
    return "".join(o)


def resumo_exec_programa(compras: list, pg: dict, ult_mes: str, precos: list, circ: float | None) -> str:
    """09/12/2026 (pedido: "em Localiza não consegui interpretar quanto a empresa executou"): o gráfico de acumulado ganha o
    resumo em números — executado (ações, % do teto, R$, preço médio), o que falta (ações, R$ ao preço de hoje, meses de
    prazo, ritmo necessário contra o do último mês) e a tabela mês a mês. Tudo dos formulários da CVM 44 até `ult_mes`."""
    from datetime import date as _d
    ini, fim, cap = pg.get("inicio") or pg.get("data_aprovacao"), pg.get("fim"), pg.get("qtd_max")
    if not ini:
        return ""
    hoje = _d.today().isoformat()
    cs = [(d, q, p) for d, q, p in compras if ini <= d <= (fim or hoje)]
    q_ex = sum(q for _, q, _ in cs)
    rs_ex = sum(q * p for _, q, p in cs)
    pm = rs_ex / q_ex if q_ex else None
    p_hoje = precos[-1][1] if precos else None
    mes = lambda ym: "jan fev mar abr mai jun jul ago set out nov dez".split()[int(ym[5:7]) - 1] + "/" + ym[2:4]
    ate = f" até {mes(ult_mes)}" if ult_mes else ""
    lin = [f'<b>Executado{ate}:</b> {q_ex / 1e6:.1f} mi ações'
           + (f' ({q_ex / cap * 100:.0f}% do teto de {cap / 1e6:.0f} mi)' if cap else "")
           + (f' · R$ {rs_ex / 1e6:.0f} mi a R$ {pm:.2f} por ação, em média' if pm else " · nenhuma compra no programa")]
    if cap:
        falta = max(0.0, cap - q_ex)
        meses = None
        if fim and fim > hoje:
            meses = max(0.5, (_ord(fim) - _ord(hoje)) / 30.44)
        f_txt = f'<b>Falta:</b> {falta / 1e6:.1f} mi ações'
        if p_hoje:
            f_txt += f' (≈ R$ {falta * p_hoje / 1e9:.2f} bi a R$ {p_hoje:.2f}, preço de hoje)'
        if meses:
            f_txt += f' · {meses:.0f} meses de prazo = {falta / meses / 1e6:.1f} mi/mês para completar'
        elif fim:
            f_txt += " · prazo encerrado"
        lin.append(f_txt)
    if circ and q_ex:
        lin.append(f'Comprado até aqui = {q_ex / circ * 100:.1f}% das ações em circulação na aprovação ({circ / 1e6:.0f} mi).')
    por = {}
    for d, q, p in cs:
        m = por.setdefault(d[:7], [0, 0.0, 0])
        m[0] += q; m[1] += q * p; m[2] += 1
    if ult_mes and por and ult_mes in por and len(por) >= 1 and cap:
        ritmo = por[ult_mes][0]
        lin.append(f'Ritmo de {mes(ult_mes)}: {ritmo / 1e6:.1f} mi ações no mês.')
    tab = ""
    if por:
        # 10/12/2026 (pedido: "tabela da RDOR está com outubro apenas"): todo mês do programa com formulário entregue vira linha,
        # inclusive sem compra (RDOR set/26 e nov/26) — senão a tabela parece parada no último mês com compra.
        yms, ym = [], ini[:7]
        while ym <= max(ult_mes or "", max(por)):
            yms.append(ym)
            y, m_ = int(ym[:4]), int(ym[5:7]) + 1
            ym = f"{y + (m_ > 12)}-{(m_ - 1) % 12 + 1:02d}"
        blocos = []                                          # meses vazios seguidos viram uma linha só ("dez/25 a out/26")
        for ym in reversed(yms):
            if ym in por or not blocos or blocos[-1][0] != "vazio":
                blocos.append(["cheio", ym] if ym in por else ["vazio", ym, ym])
            else:
                blocos[-1][1] = ym
        rows = "".join(
            (f'<tr><td>{mes(b[1])}</td><td>{(v := por[b[1]])[0] / 1e6:.2f} mi</td><td>R$ {v[1] / 1e6:.1f} mi</td>'
             f'<td>R$ {v[1] / v[0]:.2f}</td><td>{v[2]}</td></tr>') if b[0] == "cheio" else
            (f'<tr class="mut"><td colspan="5" style="text-align:left">{mes(b[1])}'
             + (f' a {mes(b[2])}' if b[1] != b[2] else "") + ' · sem compra</td></tr>')
            for b in blocos)
        tab = ('<table class="ctab rex"><thead><tr><th>Mês</th><th>Ações</th><th>Valor</th><th>Preço médio</th><th>Pregões</th></tr></thead>'
               f'<tbody>{rows}</tbody></table>')
    return '<p class="dlin">' + "<br>".join(lin) + '</p>' + tab


def svg_timing_recompra(compras: list, precos: list, desde: str, W=340, H=150) -> tuple[str, str]:
    """Timing de compra × preço (o 2º gráfico do dossiê): fechamento diário e as compras da tesouraria (bolha = volume em R$)
    na janela dos formulários; tracejado = preço médio pago. Devolve (svg, frase com o percentil do preço médio)."""
    pr = [(d, p) for d, p in precos if d >= desde and p]
    cs = [(d, q, p) for d, q, p in compras if d >= desde]
    if len(pr) < 20 or not cs:
        return "", ""
    pm = sum(q * p for _, q, p in cs) / sum(q for _, q, _ in cs)
    perc = sum(1 for _, p in pr if p < pm) / len(pr) * 100
    ML, MR, MT, MB = 34, 10, 10, 20
    x0, x1 = _ord(pr[0][0]), _ord(pr[-1][0])
    lo = min(min(p for _, p in pr), min(p for _, _, p in cs)) * 0.96
    hi = max(max(p for _, p in pr), max(p for _, _, p in cs)) * 1.03
    X = lambda d: ML + (_ord(d) - x0) / max(1, x1 - x0) * (W - ML - MR)
    Y = lambda v: H - MB - (v - lo) / (hi - lo) * (H - MT - MB)
    o = [f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="timing das compras contra o preço">']
    for k in (0, 0.5, 1):
        v = lo + (hi - lo) * k
        o.append(f'<line class="grid" x1="{ML}" x2="{W - MR}" y1="{Y(v):.1f}" y2="{Y(v):.1f}"/><text class="tick" x="{ML - 4}" y="{Y(v) + 4:.1f}" text-anchor="end">{v:.0f}</text>')
    o.append('<path class="line" style="stroke:var(--mut);stroke-width:1.2" d="M' + " L".join(f"{X(d):.1f},{Y(p):.1f}" for d, p in pr) + '"/>')
    vmax = max(q * p for _, q, p in cs)
    for d, q, p in cs:
        if d > pr[-1][0]:
            continue
        r = 2 + 5 * ((q * p) / vmax) ** 0.5
        o.append(f'<circle cx="{X(d):.1f}" cy="{Y(p):.1f}" r="{r:.1f}" style="fill:var(--up);fill-opacity:.45;stroke:var(--up);stroke-width:1">'
                 f'<title>{_dm(d)}: {q / 1e6:.2f} mi a R$ {p:.2f}</title></circle>')
    o.append(f'<line class="ref" style="stroke:var(--up)" x1="{ML}" x2="{W - MR}" y1="{Y(pm):.1f}" y2="{Y(pm):.1f}"/>'
             f'<line x1="{ML + 4}" x2="{ML + 18}" y1="{MT + 4}" y2="{MT + 4}" style="stroke:var(--up);stroke-dasharray:4 4"/>'
             f'<text class="cap" x="{ML + 22}" y="{MT + 8}">médio pago R$ {pm:.2f}</text>')   # legenda no canto: não cobre as bolhas
    anos = sorted({d[:4] for d, _ in pr})
    for a in anos[1:]:
        o.append(f'<text class="tick" x="{X(a + "-01-01"):.1f}" y="{H - 4}" text-anchor="middle">{a}</text>')
    o.append("</svg>")
    rot = "comprou na baixa" if perc <= 40 else ("comprou na alta" if perc >= 60 else "comprou no meio da faixa")
    frase = (f"Preço médio pago R$ {pm:.2f}: o papel esteve mais barato que isso em {perc:.0f}% dos pregões desde "
             f"{_dm(pr[0][0])} ({rot}).")
    return "".join(o), frase


YH_GLOBAIS = {"TEF": "TEF.MC"}             # ticker do histórico de preço (cobertura_yahoo.json) quando difere


def svg_recompra_global(execs: list, progs: list, precos: list, moeda: str, W=340, H=170) -> str:
    """Globais (09/12/2026): preço diário (linha cinza), janelas dos programas (faixa âmbar, do anúncio ao fim), preço médio
    pago em cada período (traço verde do início ao fim do período) e, na faixa de baixo, o valor recomprado por período."""
    from datetime import date as _d
    if len(precos) < 20:
        return ""
    ini, hoje = precos[0][0], _d.today().isoformat()
    ex = [e for e in execs if (e.get("fim") or "") >= ini]
    ML, MR, MT, MB, BAND = 34, 10, 10, 18, 34
    x0, x1 = _ord(ini), _ord(hoje)
    pm = [e["_pm"] for e in ex if e.get("_pm")]
    lo = min([p for _, p in precos] + pm) * 0.95
    hi = max([p for _, p in precos] + pm) * 1.04
    yb = H - MB                                    # base das barras de valor
    ytop = H - MB - BAND - 6                       # base do painel de preço
    X = lambda d: ML + (_ord(max(min(d, hoje), ini)) - x0) / max(1, x1 - x0) * (W - ML - MR)
    Y = lambda v: ytop - (v - lo) / (hi - lo) * (ytop - MT)
    o = [f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="recompra contra o preço">']
    for p in progs:
        a, b = p.get("inicio") or p.get("anuncio"), p.get("fim") or hoje
        if a and b >= ini:
            o.append(f'<rect x="{X(a):.1f}" y="{MT}" width="{max(1.5, X(b) - X(a)):.1f}" height="{ytop - MT:.1f}" '
                     f'style="fill:#c98500;fill-opacity:.10"><title>programa {html.escape(_fmt_val(p.get("valor_max"), p.get("moeda_valor") or moeda))} '
                     f'{_dm(a)} a {_dm(b) if p.get("fim") else "hoje"}</title></rect>')
            if p.get("anuncio") and p["anuncio"] >= ini:
                o.append(f'<line class="ref" style="stroke:#c98500" x1="{X(p["anuncio"]):.1f}" x2="{X(p["anuncio"]):.1f}" y1="{MT}" y2="{ytop}"/>')
    for k in (0, 0.5, 1):
        v = lo + (hi - lo) * k
        o.append(f'<line class="grid" x1="{ML}" x2="{W - MR}" y1="{Y(v):.1f}" y2="{Y(v):.1f}"/><text class="tick" x="{ML - 4}" y="{Y(v) + 4:.1f}" text-anchor="end">{v:.0f}</text>')
    o.append('<path class="line" style="stroke:var(--mut);stroke-width:1.2" d="M' + " L".join(f"{X(d):.1f},{Y(p):.1f}" for d, p in precos) + '"/>')
    vmax = max([e.get("_val") or 0 for e in ex] + [1])
    for e in ex:
        a, b = max(e["ini"], ini), e["fim"]
        if e.get("_pm"):
            o.append(f'<line x1="{X(a):.1f}" x2="{max(X(b), X(a) + 2):.1f}" y1="{Y(e["_pm"]):.1f}" y2="{Y(e["_pm"]):.1f}" '
                     f'style="stroke:var(--up);stroke-width:3;stroke-linecap:round"><title>{_dm(e["ini"])} a {_dm(e["fim"])}: '
                     f'preço médio {e["_pm"]:.2f}</title></line>')
        if e.get("_val"):
            h = e["_val"] / vmax * BAND
            acs = f" · {e['acoes'] / 1e6:.2f} mi ações" if e.get("acoes") else ""
            o.append(f'<rect x="{X(a):.1f}" y="{yb - h:.1f}" width="{max(1.5, X(b) - X(a) - 1):.1f}" height="{h:.1f}" style="fill:var(--up);fill-opacity:.55">'
                     f'<title>{_dm(e["ini"])} a {_dm(e["fim"])}: {_fmt_val(e["_val"], e.get("moeda_valor") or moeda)}'
                     f'{acs}</title></rect>')
    o.append(f'<line class="grid" x1="{ML}" x2="{W - MR}" y1="{yb}" y2="{yb}"/>'
             f'<text class="tick" x="{ML - 4}" y="{yb - BAND + 8}" text-anchor="end">{_fmt_val(vmax, moeda, curto=True)}</text>')
    for a in sorted({d[:4] for d, _ in precos})[1:]:
        o.append(f'<text class="tick" x="{X(a + "-01-01"):.1f}" y="{H - 4}" text-anchor="middle">{a}</text>')
    o.append("</svg>")
    return "".join(o)


def _fmt_val(v, moeda: str, curto: bool = False) -> str:
    if v is None:
        return "—"
    s = {"USD": "US$", "EUR": "€", "BRL": "R$"}.get(moeda or "", moeda or "")
    if abs(v) >= 1e9:
        return f"{s} {v / 1e9:.1f} bi" if not curto else f"{v / 1e9:.1f}bi"
    return f"{s} {v / 1e6:.0f} mi" if not curto else f"{v / 1e6:.0f}mi"


def bloco_recompra_globais(G: dict) -> str:
    """Recompra das globais (SEC), recompra_globais.py (09/12/2026). Uma linha por empresa: programa vigente, recompra dos
    últimos 12 meses e, aberta, o gráfico e a tabela por período com o link do arquivamento."""
    E = (G or {}).get("empresas") or {}
    if not E:
        return _card("Recompra das globais (SEC)", '<p class="nota">Sem dados (recompra_globais.py roda 1x/dia no laptop).</p>')
    Y = _j("cobertura_yahoo.json", {}) or {}
    from datetime import date as _d, timedelta as _td
    hoje = _d.today().isoformat()
    corte12 = (_d.today() - _td(days=365)).isoformat()
    linhas = []
    for tk, e in E.items():
        moeda = e.get("moeda") or "USD"
        progs = sorted(e.get("programas") or [], key=lambda p: p.get("anuncio") or p.get("inicio") or "")
        execs = []
        for x in sorted(e.get("execucao") or [], key=lambda x: x.get("ini") or ""):
            if not x.get("ini") or not x.get("fim"):
                continue
            x = dict(x)
            q, p, v = x.get("acoes"), x.get("preco_medio"), x.get("valor")
            x["_pm"] = p or ((v / q) if (v and q and (x.get("moeda_valor") or moeda) == moeda) else None)
            x["_val"] = v or ((q * p) if (q and p) else None)
            execs.append(x)
        vig = [p for p in progs if p.get("status") == "vigente"]
        moeda_v = (execs[-1].get("moeda_valor") if execs else None) or moeda    # XP/Inter informam em R$ (DMPL/fluxo do 6-K)
        v12 = sum(x["_val"] or 0 for x in execs if x["fim"] > corte12 and (x.get("moeda_valor") or moeda) == moeda_v)
        ult = max((x["fim"] for x in execs if x.get("_val")), default="")
        rot = '<span class="sc sp">vigente</span>' if vig else ('<span class="sc s0">sem programa</span>' if progs else '<span class="sc s0">—</span>')
        det = []
        precos = [(d, p) for d, p in ((Y.get(YH_GLOBAIS.get(tk, tk)) or {}).get("hist") or []) if p]
        g = svg_recompra_global(execs, progs, precos, moeda)
        if g:
            det.append('<h4>Recompra × preço</h4>' + g + '<p class="nota">Linha cinza = preço; faixa âmbar = vigência de programa '
                       '(traço = anúncio); traço verde = preço médio pago no período; barras = valor recomprado por período.</p>')
        for p in progs[::-1][:4]:
            a = p.get("anuncio") or p.get("inicio")
            det.append('<p class="dlin">' + f'<b>{html.escape(p.get("status") or "")}</b> · '
                       + (f'anunciado {_dm(a)} · ' if a else "")
                       + (f'até {_fmt_val(p["valor_max"], p.get("moeda_valor") or moeda)}' if p.get("valor_max") else (f'até {p["qtd_max"] / 1e6:.1f} mi ações' if p.get("qtd_max") else "limite não informado"))
                       + (f' · {_dm(p["inicio"])} a {_dm(p["fim"])}' if p.get("inicio") and p.get("fim") else (f' · até {_dm(p["fim"])}' if p.get("fim") else ""))
                       + (f' · executado {_fmt_val(p["executado_valor"], p.get("moeda_valor") or moeda)}' if p.get("executado_valor") else "")
                       + (f' · saldo {_fmt_val(p["saldo_valor"], p.get("moeda_valor") or moeda)} em {_dm(p["saldo_em"])}' if p.get("saldo_valor") is not None and p.get("saldo_em") else "")
                       + (f'<br><span class="mut">{html.escape(p["nota"])}</span>' if p.get("nota") else "")
                       + (f' · <a href="{html.escape(p["fonte"], quote=True)}" target="_blank" rel="noopener noreferrer nofollow">SEC</a>' if str(p.get("fonte") or "").startswith("https://www.sec.gov/") else "")
                       + '</p>')
        tab = "".join(f'<tr><td>{_dm(x["ini"])}–{_dm(x["fim"])}</td><td>{"—" if not x.get("acoes") else format(x["acoes"] / 1e6, ".2f") + " mi"}</td>'
                      f'<td>{"—" if not x.get("_pm") else format(x["_pm"], ".2f")}</td><td>{_fmt_val(x["_val"], x.get("moeda_valor") or moeda)}'
                      + (f' <a href="{html.escape(x["fonte"], quote=True)}" target="_blank" rel="noopener noreferrer nofollow">↗</a>' if str(x.get("fonte") or "").startswith("https://www.sec.gov/") else "")
                      + '</td></tr>' for x in execs[::-1][:12])
        if tab:
            det.append('<h4>Execução por período</h4><table class="ctab"><thead><tr><th>Período</th><th>Ações</th><th>Preço médio</th>'
                       f'<th>Valor</th></tr></thead><tbody>{tab}</tbody></table>')
        if e.get("nota"):
            det.append(f'<p class="nota">{html.escape(e["nota"])}</p>')
        linhas.append((-v12, f'<details class="cob"><summary class="cr rr"><span class="tk">{tk}</span>{rot}'
                       f'<span>{_fmt_val(v12, moeda_v) if v12 else "—"}<small>12 meses</small></span>'
                       f'<span>{_dm(ult) if ult else "—"}<small>último período</small></span></summary>{"".join(det)}</details>'))
    cab = '<div class="cr rr cab"><span>Papel</span><span>Programa</span><span>Recompra</span><span>Até</span></div>'
    at = (G or {}).get("gerado") or ""
    nota = ('<p class="nota">Fonte: SEC (EDGAR). 10-Q/10-K trazem a tabela mensal de compras do emissor; 20-F, o Item 16E (mensal, '
            'anual); emissor estrangeiro (Nubank, XP, Inter) informa o trimestre nas demonstrações do 6-K. Lido pelo Opus, com o link '
            'do arquivamento em cada linha. Telefónica: só o 20-F (a CNMV é o regulador primário). O mês corrente só aparece no '
            'próximo arquivamento.</p>')
    return _card("Recompra das globais (SEC)", cab + "".join(h for _, h in sorted(linhas)) + nota,
                 f"dados de {at[8:10]}/{at[5:7]}" if at else "")


def bloco_recompra(R: dict, P: dict) -> str:
    """Aba Recompra (30/11/2026): por empresa da cobertura, o programa vigente (Opus sobre os documentos da CVM,
    recompra_programas.py) e a tesouraria por trimestre (ITR/DFP). Compra líquida estimada no trimestre = Δ ações em
    tesouraria + ações canceladas (queda do capital); entrega a planos de remuneração não aparece (estimativa por baixo).
    Dado público da CVM: aba aberta."""
    T = R.get("tesouraria") or {}
    progs = (P or {}).get("empresas") or {}
    docs = R.get("programas") or []
    C = _j("ibov_comp.json", {}) or {}
    hist = C.get("hist") or {}
    DIA = _j("recompra_diaria.json", {}) or {}               # execução diária (formulários VLMO individuais), recompra_diaria.py
    if not T:
        return _card("Recompra", '<p class="nota">Sem dados (recompra_cobertura.py roda 1x/dia no laptop).</p>')

    def preco_medio(tk, ini, fim):
        h = [p for d, p in (hist.get(tk) or []) if ini < d <= fim and p]
        return sum(h) / len(h) if h else None

    def mi(x, d=1):
        return "—" if x is None else f"{x / 1e6:.{d}f} mi"          # sem separador de milhar (lê-se errado em pt-BR)

    linhas_tk = []
    tot_rs_12m, n_vig, n_compra = 0.0, 0, 0
    # 07/12/2026: selo "✓ nov" no papel quando o formulário CVM 44 (VLMO) do mês anterior já saiu. A entrega vai até o dia 10
    # do mês seguinte, então em dezembro o esperado é o de novembro. Fonte: ultimo_mes do recompra_diaria.json (IPE, 07:05).
    hj = date.today()
    ref44 = f"{hj.year - (hj.month == 1)}-{(hj.month - 2) % 12 + 1:02d}"
    mes44 = "jan fev mar abr mai jun jul ago set out nov dez".split()[int(ref44[5:]) - 1]
    n44 = 0
    for tk in sorted(T, key=lambda t: t):
        s = T[tk]
        q = []                                   # [(data, compra_estimada, tesouraria, capital)]
        for i, (dt, tes, on, pn, cap, doc) in enumerate(s):
            if i == 0:
                q.append((dt, None, tes, cap)); continue
            _, tes0, _, _, cap0, _ = s[i - 1]
            canc = max(0.0, cap0 - cap) if (cap0 and cap) else 0.0
            q.append((dt, max(0.0, (tes - tes0) + canc), tes, cap))
        ult4 = [x for x in q[-4:] if x[1] is not None]
        compra12 = sum(x[1] for x in ult4)
        rs12 = 0.0
        for i, (dt, cmp, _, _) in enumerate(q[-4:]):
            if cmp:
                k = len(q) - 4 + i
                pm = preco_medio(tk, q[k - 1][0] if k > 0 else "", dt)
                rs12 += cmp * pm if pm else 0
        tes_hoje, cap_hoje = (q[-1][2], q[-1][3]) if q else (None, None)
        pg = progs.get(tk) or {}
        vig = bool(pg.get("vigente"))
        n_vig += vig
        n_compra += compra12 > 0
        tot_rs_12m += rs12
        maxc = max([x[1] or 0 for x in q[-8:]] + [1])
        barras = "".join(f'<i title="{x[0][:7]}: {mi(x[1], 2)}" style="height:{(x[1] or 0) / maxc * 100:.0f}%"></i>' for x in q[-8:])
        rot = (f'<span class="sc sp">vigente</span>' if vig else '<span class="sc s0">sem programa</span>' if pg else '<span class="sc s0">—</span>')
        det = []
        if pg:
            exe = (f' · executado {mi(pg.get("executado"))} até {(pg.get("executado_ate") or "")[8:10]}/{(pg.get("executado_ate") or "")[5:7]}'
                   if pg.get("executado") else "")
            det.append(f'<h4>Programa {"vigente" if vig else "(nenhum vigente)"}</h4><p class="dlin">'
                       + (f'aprovado em {pg["data_aprovacao"][8:10]}/{pg["data_aprovacao"][5:7]}/{pg["data_aprovacao"][2:4]}' if pg.get("data_aprovacao") else "data de aprovação não informada")
                       + (f' ({html.escape(pg["orgao"])})' if pg.get("orgao") else "")
                       + (f' · até {mi(pg["qtd_max"])} ações {html.escape(pg.get("especie") or "")}' if pg.get("qtd_max") else "")
                       + (f' ({pg["pct_free_float"]:.1f}% do free float)' if pg.get("pct_free_float") else "")
                       + (f' · prazo {pg["inicio"][8:10]}/{pg["inicio"][5:7]}/{pg["inicio"][2:4]} a {pg["fim"][8:10]}/{pg["fim"][5:7]}/{pg["fim"][2:4]}' if pg.get("inicio") and pg.get("fim") else (f' · até {pg["fim"][8:10]}/{pg["fim"][5:7]}/{pg["fim"][2:4]}' if pg.get("fim") else ""))
                       + exe + (f'<br>objetivo: {html.escape(pg["objetivo"])}' if pg.get("objetivo") else "")
                       + (f'<br>anterior: {html.escape(pg["anterior"])}' if pg.get("anterior") else "")
                       + (f'<br><span class="mut">{html.escape(pg["nota"])}</span>' if pg.get("nota") else "")
                       + (f'<br><a href="{html.escape(pg["fonte"], quote=True)}" target="_blank" rel="noopener noreferrer nofollow">documento de origem (CVM)</a>' if str(pg.get("fonte") or "").startswith("https://www.rad.cvm.gov.br/") else "")
                       + '</p>')
        cd, precos_aj, n_fora = _ajusta_recompra(tk, (DIA.get("compras") or {}).get(tk) or [], hist)
        um = (DIA.get("ultimo_mes") or {}).get(tk) or ""
        if pg.get("vigente") and (pg.get("inicio") or pg.get("data_aprovacao")):
            g = svg_exec_programa(cd, pg, um)
            if g:
                det.append('<h4>Execução do programa vigente</h4>' + resumo_exec_programa(cd, pg, um, precos_aj, pg.get("acoes_circulacao")) + g
                           + f'<p class="nota">Ações compradas acumuladas, dia a dia, pelos formulários mensais da CVM (negociação pela '
                             f'própria companhia){f"; último formulário: {um[5:7]}/{um[:4]}" if um else "; nenhum formulário com compra no período"}. '
                             f'Tracejado âmbar = teto do programa; vermelho = validade.</p>')
        desde = f"{(DIA.get('anos') or [2024])[0]}-01-01"
        gt, frase = svg_timing_recompra(cd, precos_aj, desde)
        fora_txt = (f" {n_fora} compra{'s' if n_fora > 1 else ''} a preço fora de mercado (exercício de opção de plano de "
                    f"remuneração) ficou de fora." if n_fora else "")
        if gt:
            det.append('<h4>Timing das compras × preço</h4>' + gt + f'<p class="nota">{frase} Bolha = volume em R$ do dia; '
                       f'preços e quantidades ajustados por desdobramento/grupamento.{fora_txt}</p>')
        elif cd:
            tq = sum(q for d, q, p in cd if d >= desde)
            det.append(f'<p class="nota">Compras diárias desde {desde[:4]}: {tq / 1e6:.1f} mi ações (sem série de preço para o timing).</p>')
        tab = "".join(f'<tr><td>{x[0][8:10]}/{x[0][5:7]}/{x[0][2:4]}</td><td>{mi(x[2], 2)}</td><td>{"—" if x[1] is None else mi(x[1], 2)}</td></tr>' for x in q[-8:][::-1])
        det.append(f'<h4>Tesouraria por trimestre (ITR/DFP)</h4><div class="rbar">{barras}</div>'
                   f'<table class="ctab"><thead><tr><th>Data</th><th>Em tesouraria</th><th>Compra estimada</th></tr></thead><tbody>{tab}</tbody></table>')
        ds = [d for d in docs if d.get("tk") == tk and d.get("tipo") in ("aprovacao", "encerramento", "cancelamento", "execucao", "alienacao")][-5:][::-1]
        if ds:
            det.append('<h4>Documentos recentes</h4><ul class="docs">' + "".join(
                f'<li class="doc"><span class="tk">{d["data"][8:10]}/{d["data"][5:7]}</span><div><div class="dt">{html.escape(d["categoria"])} · {html.escape(d["tipo"])}</div>'
                f'<div class="tt"><a href="{html.escape(d["link"], quote=True)}" target="_blank" rel="noopener noreferrer nofollow">{html.escape(d["assunto"][:110] or "documento")}</a></div></div></li>'
                for d in ds) + '</ul>')
        pct_tes = (tes_hoje / cap_hoje * 100) if (tes_hoje is not None and cap_hoje) else None
        ok44 = um >= ref44
        n44 += ok44
        # 12/12/2026 (pedido): coluna com o volume comprado no ÚLTIMO formulário CVM 44 entregue (mês `um`). É dado realizado
        # (compras dia a dia, já sem exercício de opção a preço fixo), diferente do "Compra 4 tri", que é estimativa pela tesouraria.
        cm = [(q_, p_) for d_, q_, p_ in cd if um and d_[:7] == um]
        q_um, rs_um = sum(q_ for q_, _ in cm), sum(q_ * p_ for q_, p_ in cm)
        mes_um = ("jan fev mar abr mai jun jul ago set out nov dez".split()[int(um[5:7]) - 1] if um else "")
        pre_um = f"{mes_um} · " if (um and um != ref44) else ""          # só mostra o mês quando não é o esperado
        if not um:
            cel44 = '<span class="mut">—</span>'
        elif not q_um:
            cel44 = f'<span>0<small>{pre_um}sem compra</small></span>'
        else:
            cel44 = (f'<span>{mi(q_um, 1 if q_um >= 1e7 else 2)}<small>{pre_um}R$ {rs_um / 1e6:.{0 if rs_um >= 1e7 else 1}f} mi</small></span>')
        selo44 = f'<small class="c44" title="formulário CVM 44 de {mes44} já entregue">✓ {mes44}</small>' if ok44 else ""
        linhas_tk.append((-(rs12 or compra12), f'<details class="cob"><summary class="cr rr r5"><span class="tk">{tk}{selo44}</span>{rot}{cel44}'
                          f'<span>{mi(compra12)}<small>{"R$ " + format(rs12 / 1e6, ".0f") + " mi" if rs12 else ""}</small></span>'
                          f'<span>{mi(tes_hoje)}<small>{f"{pct_tes:.1f}% capital" if pct_tes is not None else ""}</small></span></summary>{"".join(det)}</details>'))
    corpo = "".join(h for _, h in sorted(linhas_tk))
    tiles = (_tile("Programas vigentes", f"{n_vig}", f"de {len(T)} empresas")
             + _tile("Compraram em 12 meses", f"{n_compra}", f"R$ {tot_rs_12m / 1e9:.1f} bi estimados"))
    linha44 = (f'<p class="nota c44n">CVM 44 de {mes44} (prazo dia 10/{hj.month:02d}): <b>{n44} de {len(T)}</b> entregues'
               + (" · ✓ no papel = já saiu" if n44 else "") + '.</p>')
    cab = linha44 + '<div class="cr rr r5 cab"><span>Papel</span><span>Programa</span><span>Últ. CVM 44</span><span>Compra 4 tri</span><span>Tesouraria</span></div>'
    at = R.get("atualizado") or ""
    nota = ('<p class="nota">Programa vigente: lido pelo Opus nos documentos da CVM (fato relevante, comunicado, ata, Anexo G), com o link do '
            'documento de origem para conferir. Últ. CVM 44: ações que a companhia comprou no mês do último formulário mensal '
            'entregue (realizado, dia a dia; exercício de opção de plano de remuneração a preço fixo fica de fora); o mês só aparece '
            'quando não é o esperado. Tesouraria: composição do capital do ITR/DFP (trimestral). Compra estimada no trimestre = '
            'variação das ações em tesouraria + ações canceladas (queda do capital); entrega a planos de remuneração não aparece, então é '
            'estimativa POR BAIXO. R$ = quantidade × preço médio do trimestre (só papéis do Ibov). Bancos como o Itaú compram e cancelam '
            'rápido: a tesouraria fica perto de zero. O VLMO estruturado da CVM não traz a tesouraria (só insiders).</p>')
    return _card("Recompra da cobertura", f'<div class="tiles">{tiles}</div>{cab}{corpo}{nota}',
                 f"dados de {at[8:10]}/{at[5:7]} {at[11:16]}" if at else "")


CVM_SOM = {"Fato Relevante", "Comunicado ao Mercado", "Aviso aos Acionistas"}   # mesmos do alerta (documentos_alerta.py)


def _doc_insider(d: dict) -> bool:
    """Negociação de administradores/controladores: VLMO na CVM; Form 3/4/5 e 144 na SEC (30/11/2026)."""
    if d.get("ambiente") == "CVM":
        return "valores mobili" in (d.get("categoria") or "").lower() and "negociad" in (d.get("categoria") or "").lower()
    return (d.get("form") or "").split("/")[0] in ("3", "4", "5", "144")


def _doc_relevante(d: dict) -> bool:
    if d.get("ambiente") == "CVM":
        return d.get("categoria") in CVM_SOM
    return any((d.get("form") or "").upper().startswith(f) for f in ("8-K", "6-K", "SC 13D"))


def bloco_cvm(R: dict) -> tuple[str, int]:
    """Aba CVM: fatos relevantes, comunicados e filings SEC da cobertura (data/documentos_recentes.json, gravado pelo
    alerta local de 10 em 10 min). Agrupado por dia; o resto (atas, resultado, 10-Q) atrás de um botão. Devolve (html, nº de
    relevantes de hoje) para o selo do botão da aba."""
    docs = R.get("documentos") or []
    hoje = date.today().isoformat()
    ontem = (date.today() - timedelta(days=1)).isoformat()
    sete = (date.today() - timedelta(days=7)).isoformat()
    rel_hoje = sum(1 for d in docs if d.get("data") == hoje and _doc_relevante(d))
    fr7 = sum(1 for d in docs if (d.get("data") or "") >= sete and d.get("categoria") == "Fato Relevante")
    emp7 = len({d.get("ticker") for d in docs if (d.get("data") or "") >= sete and _doc_relevante(d)})
    at = R.get("atualizado") or ""
    sec7 = [d for d in docs if (d.get("data") or "") >= sete and d.get("ambiente") == "SEC"]
    tiles = (_tile("Hoje", str(rel_hoje), f'relevante{"s" if rel_hoje != 1 else ""} · {sum(1 for d in docs if d.get("data") == hoje)} no total')
             + _tile("Fatos relevantes", str(fr7), f"CVM · 7 dias · {emp7} empresa{'s' if emp7 != 1 else ''} com relevante")
             + _tile("SEC", str(len(sec7)), f"filings em 7 dias · {len({d.get('ticker') for d in sec7})} empresa(s)"))

    def linha(d: dict) -> str:
        link = d.get("link") or ""
        tt = html.escape(d.get("titulo") or "(sem título)")
        if link.startswith(("https://www.rad.cvm.gov.br/", "https://www.sec.gov/")):
            tt = f'<a href="{html.escape(link, quote=True)}" target="_blank" rel="noopener noreferrer nofollow">{tt}</a>'
        tipo = d.get("categoria") if d.get("ambiente") == "CVM" else f'SEC · {d.get("form") or ""}'
        rel = _doc_relevante(d)
        ins = _doc_insider(d)
        novo = '<span class="novo">novo</span>' if d.get("data") == hoje else ""
        return (f'<li class="doc{"" if rel else " rot"}{" ins" if ins else ""}"><span class="tk">{html.escape(d.get("ticker") or "?")}</span>'
                f'<div><div class="dt">{html.escape(tipo or "")} · {html.escape(d.get("hora") or "sem hora")}{novo}</div>'
                f'<div class="tt">{tt}</div></div></li>')

    dias: dict[str, list] = {}
    for d in docs:
        dias.setdefault(d.get("data") or "", []).append(d)
    blocos = []
    for dia in sorted(dias, reverse=True):
        ds = dias[dia]
        nome = "Hoje" if dia == hoje else "Ontem" if dia == ontem else f"{dia[8:10]}/{dia[5:7]}"
        n_rel = sum(1 for d in ds if _doc_relevante(d))
        n_ins = sum(1 for d in ds if _doc_insider(d))
        blocos.append(f'<h3 class="sub dia{"" if n_rel else " rot"}{" temins" if n_ins else ""}">{nome}<small>{n_rel} relevante{"s" if n_rel != 1 else ""} · '
                      f'{n_ins} de insider · {len(ds)} no total</small></h3>'
                      f'<ul class="docs">{"".join(linha(d) for d in ds)}</ul>')
    corpo = "".join(blocos) or '<p class="nota">Nenhum documento nos últimos 45 dias.</p>'
    filtro = ('<div class="filtro cvmf"><button type="button" class="on" data-f="rel">Relevantes</button>'
              '<button type="button" data-f="ins">Insiders</button><button type="button" data-f="tudo">Tudo</button></div>')
    nota = ('<p class="nota">Cobertura (cobertura.json): CVM pelo RAD/ENET em tempo real (10 em 10 min, laptop) e índice IPE do dados abertos 1x/dia; '
            'SEC pelo EDGAR, de 10 em 10 min (NU, XP, INTR, V, MA, VZ), com hora de aceitação em Brasília e título pelo tipo do filing '
            '(itens do 8-K; palavras-chave do 6-K; quem, cargo, quantidade e preço nos Forms 4 e 144) e a manchete do documento quando confiável. '
            'Sem exclusões: entram todas as categorias da CVM e todos os formulários da SEC. Relevantes = fato relevante, comunicado ao mercado, '
            'aviso aos acionistas, 8-K, 6-K e 13D; são os que tocam no Telegram (o resto vai em silêncio). Insiders = Valores Mobiliários Negociados (CVM) e Forms 3, 4, 5 e 144 (SEC). O PDF da CVM pode pedir CAPTCHA ao abrir; o mesmo documento '
            'costuma estar no site de RI. Fora: CEF (sem código CVM), TEF (cancelou o registro na SEC em 20/01/2026; arquiva na CNMV) e TIT (CONSOB).</p>')
    sub = f"lista de {at[8:10]}/{at[5:7]} {at[11:16]}" if at else ""
    return _card("Documentos da cobertura · CVM e SEC",f'<div class="tiles">{tiles}</div>{filtro}<div id="cvm-lista" class="so-rel">{corpo}</div>{nota}', sub), rel_hoje


def bloco_noticias(P: dict) -> str:
    """Aba Notícias: sell-side + jornais CIFRADOS (pesquisa_cifrada.py). Aqui vai só o texto cifrado; o navegador decifra
    com a senha (WebCrypto, AES-GCM/PBKDF2). Sem o arquivo, mostra aviso."""
    if not P.get("ct"):
        return _card("Notícias e sell-side", '<p class="nota">Ainda sem conteúdo cifrado (pesquisa_cifrada.py roda no laptop, junto do alerta de documentos).</p>')
    blob = json.dumps({k: P[k] for k in ("iter", "sal", "iv", "ct", "img") if k in P}).replace("</", "<\\/")   # dentro de <script>: sem entidades
    trava = ('<form id="nt-trava" class="trava" autocomplete="on"><p>Conteúdo cifrado: research das casas e resumo dos jornais não ficam abertos no site público.</p>'
             '<input type="text" name="username" value="screening" autocomplete="username" hidden>'
             '<input id="nt-senha" type="password" autocomplete="current-password" placeholder="senha" required>'
             '<label><input id="nt-lembra" type="checkbox" checked> lembrar neste aparelho</label>'
             '<button type="submit">Abrir</button><p id="nt-erro" class="erro" hidden>Senha não confere.</p></form>')
    sair = '<p class="nota"><button type="button" id="nt-sair" class="link">esquecer a senha neste aparelho</button></p>'
    sub = html.escape(P.get("atualizado") or "")
    st = P.get("status") or {}
    # aberto (fora da cifra): só a hora do quadro e as contagens; o JS acusa quadro parado (laptop desligado) após 90 min
    parado = (f'<p id="nt-parado" class="rres iv" data-hora="{html.escape(st.get("hora") or "")}" hidden></p>'
              + (f'<p class="rres iv">{st["intervir"]} rotina{"s" if st["intervir"] != 1 else ""} para intervir: abra para ver quais.</p>'
                 if st.get("intervir") else ""))
    return (_card("Notícias e sell-side", f'{parado}{trava}<div id="nt-corpo" hidden></div><div id="nt-rodape" hidden>{sair}'
                  '<p class="nota">Digest do sell-side (PDF completo, Opus) e resumo dos jornais, últimos 3 dias. '
                  'Decifrado só neste aparelho; o site guarda apenas o texto cifrado (AES-256-GCM).</p></div>', sub)
            + f'<script type="application/json" id="nt-blob">{blob}</script>')


def bloco_lafora(L: dict) -> str:
    """Card "Lá fora" na Main (04/12/2026): último alerta do lafora.py (mercado global fora do padrão, 15 em 15 min) com o
    porquê do Opus; os números e os alertas anteriores do dia ficam recolhidos. Só aparece no dia em que houve alerta."""
    eps = (L or {}).get("episodios") or []
    if (L or {}).get("dia") != date.today().isoformat() or not eps:
        return ""
    e = eps[-1]
    porque = (e.get("porque") or "").strip()
    corpo = (f'<div class="lf">{porque.replace(chr(10), "<br>")}</div>' if porque
             else '<p class="nota">O porquê não saiu (modelo falhou); só os números.</p>')
    nums = "".join(f'<p class="dlin">{l}</p>' for l in e.get("linhas") or [])
    ant = eps[:-1]
    hist = "".join(f'<p class="dlin"><b>{x["hora"][11:16]}</b> · {html.escape(", ".join(x.get("disparos") or []))}</p>' for x in reversed(ant))
    gat = html.escape(", ".join(e.get("disparos") or []))
    return _card("Lá fora", f'<p class="nota" style="margin-top:0">Fora do padrão: {gat}</p>{corpo}'
                 f'<details><summary><span>Números</span><small>{e["hora"][11:16]}</small></summary>{nums}</details>'
                 + (f'<details><summary><span>Alertas anteriores hoje</span><small>{len(ant)}</small></summary>{hist}</details>' if ant else "")
                 + '<p class="nota">Movimento acima do limite de relevância ou de 2.5 desvios-padrão (1 ano). Porquê: Opus com fonte '
                   'primária primeiro; imprensa só marcada como não verificada.</p>', f'alerta das {e["hora"][11:16]}')


DIAS_SEM = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]


def bloco_agenda(A: dict) -> str:
    """Aba Agenda (04/12/2026): macro (BCB, IBGE, Fed, BLS, BEA) e micro (resultado, teleconferência, investor day, AGO da
    cobertura) de data/agenda.json (agenda.py, laptop). Dia a dia a partir de hoje; filtro Tudo / Macro / Micro."""
    ev = (A or {}).get("eventos") or []
    if not ev:
        return _card("Agenda", '<p class="nota">Agenda ainda não gerada (agenda.py).</p>')
    hoje = date.today()
    nomes = (A or {}).get("nomes") or {}
    por: dict[str, list] = {}
    for e in ev:
        if e["data"] >= hoje.isoformat():
            por.setdefault(e["data"], []).append(e)
    perto, longe = [], []
    for d in sorted(por):
        dd = date.fromisoformat(d)
        rot = "Hoje" if dd == hoje else "Amanhã" if dd == hoje + timedelta(days=1) else DIAS_SEM[dd.weekday()]
        lis, areas = [], set()
        for e in sorted(por[d], key=lambda x: (x["hora"] or "99:99", -x["peso"])):
            areas.add(e["area"])
            quem = html.escape(e["quem"] or "")
            nome = html.escape(nomes.get(e["quem"], "")) if e["area"] == "micro" else ""
            txt = html.escape(e["evento"])
            txt = f'<a href="{html.escape(e["link"])}" target="_blank" rel="noopener">{txt}</a>' if e.get("link") else txt
            est = ' <small class="est">data estimada (Yahoo)</small>' if e["status"] == "estimada" else ""
            pais = "" if e["area"] == "micro" else (" 🇺🇸" if e["pais"] == "EUA" else " 🇧🇷")
            lis.append(f'<li class="doc ag {e["area"]} p{e["peso"]}"><span class="tk">{quem}</span><div><div class="dt">'
                       f'{e["hora"] or "—"}{pais}{" · " + nome if nome else ""}</div><div class="tt">{txt}{est}</div></div></li>')
        cls = " ".join(f"tem{a}" for a in sorted(areas))
        bloco = f'<h3 class="dia {cls}">{rot} <small>{dd:%d}/{dd:%m}</small></h3><ul class="docs">{"".join(lis)}</ul>'
        (perto if dd <= hoje + timedelta(days=45) else longe).append(bloco)
    n_longe = sum(len(por[d]) for d in por if date.fromisoformat(d) > hoje + timedelta(days=45))
    filtro = ('<div class="filtro agf"><button type="button" class="on" data-f="">Tudo</button>'
              '<button type="button" data-f="macro">Macro</button><button type="button" data-f="micro">Micro</button></div>')
    mais = (f'<details><summary><span>Mais adiante</span><small>{n_longe} eventos</small></summary>{"".join(longe)}</details>' if longe else "")
    falhas = (A or {}).get("falhas") or []
    aviso = f'<p class="rres at">Fonte que falhou na última atualização: {html.escape("; ".join(falhas))}</p>' if falhas else ""
    nota = ('<p class="nota">Macro: BCB, IBGE, Federal Reserve, BLS e BEA (calendários oficiais; hora de Brasília). Micro: datas que a '
            'própria empresa publicou (comunicado, calendário de eventos corporativos, lido pelo Opus no PDF da CVM/SEC); onde ainda '
            'não há, a data estimada do Yahoo, marcada. Itens em cinza: rotina (Focus, 1º dia do Copom).</p>')
    at = (A or {}).get("atualizado") or ""
    return _card("Agenda", f'{aviso}{filtro}<div id="ag-lista">{"".join(perto)}{mais}</div>{nota}',
                 f'atualizada {at[8:10]}/{at[5:7]} {at[11:16]}' if at else "")


NOTICIAS_JS = """<script>
(function(){
  var pz=document.getElementById('nt-parado');
  if(pz&&pz.dataset.hora){var m=pz.dataset.hora.match(/(\\d+)-(\\d+)-(\\d+)T(\\d+):(\\d+)/);
    if(m){var t=new Date(+m[1],m[2]-1,+m[3],+m[4],+m[5]),min=(Date.now()-t)/60000;
      if(min>90){pz.textContent='Quadro das rotinas parado desde '+m[3]+'/'+m[2]+' '+m[4]+':'+m[5]+': laptop desligado ou alerta de documentos parado.';pz.hidden=false;
        var b=document.querySelector('[data-aba="noticias"]'); if(b&&!b.querySelector('.sel'))b.insertAdjacentHTML('beforeend','<span class="sel">!</span>');}}}
  var f=document.getElementById('nt-trava'); if(!f)return;
  var blob=JSON.parse(document.getElementById('nt-blob').textContent);
  function b64(s){var r=atob(s),u=new Uint8Array(r.length);for(var i=0;i<r.length;i++)u[i]=r.charCodeAt(i);return u;}
  async function abre(senha){
    var base=await crypto.subtle.importKey('raw',new TextEncoder().encode(senha),'PBKDF2',false,['deriveKey']);
    var k=await crypto.subtle.deriveKey({name:'PBKDF2',salt:b64(blob.sal),iterations:blob.iter,hash:'SHA-256'},base,{name:'AES-GCM',length:256},false,['decrypt']);
    var pt=await crypto.subtle.decrypt({name:'AES-GCM',iv:b64(blob.iv)},k,b64(blob.ct));
    return new TextDecoder().decode(pt);
  }
  function cobertura(h){var c=document.getElementById('cob-corpo'),t=document.getElementById('cob-trava');if(!c)return;
    c.innerHTML=h;c.hidden=false;if(t)t.hidden=true;
    c.querySelectorAll('.hz button').forEach(function(b){b.addEventListener('click',function(){var k=b.getAttribute('data-hz');
      c.querySelectorAll('.hz button').forEach(function(x){x.classList.toggle('on',x===b);});
      c.querySelectorAll('[data-h]').forEach(function(s){s.hidden=(s.getAttribute('data-h')!==k);});});});}
  // 08/12/2026: gráficos dos blocos, cifrados com a mesma senha (pesquisa_img/<id>.bin = iv(12) || AES-GCM(WebP));
  // chave derivada uma vez com o sal de blob.img; cada edição só baixa as imagens quando é aberta
  var senhaAtual=null,kImg=null;
  async function chaveImg(){if(kImg)return kImg;if(!blob.img||!senhaAtual)throw 0;
    var base=await crypto.subtle.importKey('raw',new TextEncoder().encode(senhaAtual),'PBKDF2',false,['deriveKey']);
    kImg=await crypto.subtle.deriveKey({name:'PBKDF2',salt:b64(blob.img.sal),iterations:blob.img.iter,hash:'SHA-256'},base,{name:'AES-GCM',length:256},false,['decrypt']);
    return kImg;}
  function imgs(raiz){raiz.querySelectorAll('img.ng[data-img]:not([src])').forEach(async function(im){
    try{var k=await chaveImg();var r=await fetch('pesquisa_img/'+im.dataset.img+'.bin');if(!r.ok)throw 0;
      var u=new Uint8Array(await r.arrayBuffer());
      var pt=await crypto.subtle.decrypt({name:'AES-GCM',iv:u.slice(0,12)},k,u.slice(12));
      im.src=URL.createObjectURL(new Blob([pt],{type:'image/webp'}));}catch(e){im.remove();}});}
  function mostra(h){var p=h.split('<!--COB-->');var c=document.getElementById('nt-corpo');c.innerHTML=p[0];c.hidden=false;f.hidden=true;document.getElementById('nt-rodape').hidden=false;
    c.querySelectorAll('details.ned').forEach(function(d){if(d.open)imgs(d);d.addEventListener('toggle',function(){if(d.open)imgs(d);});});
    cobertura(p.length>1?p[1]:'<p class="nota">Card da cobertura ainda não gerado.</p>');}
  var g=null; try{g=localStorage.getItem('scr-nt');}catch(e){}
  if(g){senhaAtual=g;abre(g).then(mostra).catch(function(){senhaAtual=null;try{localStorage.removeItem('scr-nt');}catch(e){}});}
  f.addEventListener('submit',function(ev){ev.preventDefault();
    var s=document.getElementById('nt-senha').value.trim(),btn=f.querySelector('button');btn.disabled=true;btn.textContent='abrindo…';
    document.getElementById('nt-erro').hidden=true;
    abre(s).then(function(h){
      senhaAtual=s;kImg=null;
      if(document.getElementById('nt-lembra').checked){try{localStorage.setItem('scr-nt',s);}catch(e){}}
      mostra(h);
    }).catch(function(){document.getElementById('nt-erro').hidden=false;}).finally(function(){btn.disabled=false;btn.textContent='Abrir';});
  });
  document.getElementById('nt-sair').addEventListener('click',function(){try{localStorage.removeItem('scr-nt');}catch(e){}
    var cc=document.getElementById('cob-corpo'),ct=document.getElementById('cob-trava');if(cc){cc.innerHTML='';cc.hidden=true;}if(ct)ct.hidden=false;
    document.getElementById('nt-corpo').innerHTML='';document.getElementById('nt-corpo').hidden=true;document.getElementById('nt-rodape').hidden=true;f.hidden=false;});
})();
</script>"""


PWA_JS = """<script>
(function(){
  /* app instalável (PWA, 30/11/2026): service worker busca a rede primeiro e só usa a cópia guardada sem internet */
  if('serviceWorker' in navigator){window.addEventListener('load',function(){navigator.serviceWorker.register('sw.js').catch(function(){});});}
  var o=document.getElementById('offline');
  function marca(){if(o)o.hidden=navigator.onLine;}
  window.addEventListener('online',marca);window.addEventListener('offline',marca);marca();
  /* voltou ao app depois de um tempo (fica aberto em segundo plano no iPhone): recarrega se a versão tem mais de 10 min */
  var t0=Date.now();
  document.addEventListener('visibilitychange',function(){if(document.visibilityState==='visible'&&navigator.onLine&&Date.now()-t0>600000)location.reload();});
})();
</script>"""

ABAS_JS = """<script>
(function(){
  var abas=['main','agenda','cvm','noticias','divida','cobertura','recompra'];
  function vai(a,rola){
    if(abas.indexOf(a)<0)a='main';
    abas.forEach(function(x){var s=document.getElementById('aba-'+x),b=document.querySelector('[data-aba="'+x+'"]');
      if(s)s.hidden=(x!==a); if(b){b.classList.toggle('on',x===a);b.setAttribute('aria-selected',x===a?'true':'false');}});
    try{localStorage.setItem('scr-aba',a);}catch(e){}
    if(rola)window.scrollTo(0,0);
  }
  document.querySelectorAll('[data-aba]').forEach(function(b){b.addEventListener('click',function(){
    var a=b.getAttribute('data-aba'); try{history.replaceState(null,'','#'+a);}catch(e){} vai(a,true);});});
  var h=(location.hash||'').slice(1),g=null; try{g=localStorage.getItem('scr-aba');}catch(e){}
  vai(abas.indexOf(h)>=0?h:(g||'main'),false);
  window.addEventListener('hashchange',function(){vai((location.hash||'').slice(1),true);});
  document.querySelectorAll('.cvmf button').forEach(function(b){b.addEventListener('click',function(){
    document.querySelectorAll('.cvmf button').forEach(function(x){x.classList.toggle('on',x===b);});
    var l=document.getElementById('cvm-lista'),f=b.getAttribute('data-f'); if(l){l.classList.toggle('so-rel',f==='rel');l.classList.toggle('so-ins',f==='ins');}});});
  document.querySelectorAll('.agf button').forEach(function(b){b.addEventListener('click',function(){
    document.querySelectorAll('.agf button').forEach(function(x){x.classList.toggle('on',x===b);});
    var l=document.getElementById('ag-lista'),f=b.getAttribute('data-f'); if(l){l.classList.toggle('so-macro',f==='macro');l.classList.toggle('so-micro',f==='micro');}});});
})();
</script>"""

CSS_ABAS = r"""
[hidden]{display:none!important}
header.top{margin-top:calc(-1 * env(safe-area-inset-top));padding-top:calc(12px + env(safe-area-inset-top))}
.offline{width:100%;margin:6px 0 0;padding:8px 10px;border-radius:10px;font-size:13px;font-weight:600;background:color-mix(in srgb,#d99a00 18%,transparent);color:#b07d00}
.abas{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:5px;margin:4px 0 2px;width:100%}
.lf{font-size:15px;line-height:1.45;color:var(--ink)}.lf b{font-weight:600}.lf i{font-style:normal;color:var(--ink2);font-weight:500}
li.ag .tk{min-width:52px}li.ag.p2 .tt{font-weight:600}li.ag.p0 .tt{color:var(--mut);font-size:13.5px}li.ag .est{color:#b07d00;font-weight:400;font-size:12px}
.so-macro li.ag.micro,.so-micro li.ag.macro{display:none}
.so-macro h3.dia:not(.temmacro),.so-macro h3.dia:not(.temmacro)+ul.docs,.so-micro h3.dia:not(.temmicro),.so-micro h3.dia:not(.temmicro)+ul.docs{display:none}
.cr.rr{grid-template-columns:58px 92px minmax(0,1fr) minmax(0,1fr)}.cr.rr.r5{grid-template-columns:58px 62px minmax(0,1fr) minmax(0,1fr) minmax(0,1fr)}.cr.rr .tk small.c44{display:block;margin-top:3px;font:600 10px/1 system-ui,sans-serif;color:var(--up)}.cr.rr small{display:block;font-size:11px;color:var(--mut)}
.rbar{display:flex;align-items:flex-end;gap:4px;height:46px;margin:6px 0 4px;border-bottom:1px solid var(--grid)}
.rbar i{flex:1;background:var(--s1);border-radius:3px 3px 0 0;min-height:1px}
.abas button{font:600 12.5px/1.15 -apple-system,system-ui,sans-serif;color:var(--ink2);background:var(--chip);border:1px solid var(--ring);border-radius:12px;padding:8px 2px;min-height:46px;cursor:pointer;position:relative}
div.vset:not(.vcab){display:flex;gap:8px;align-items:baseline;padding:9px 0 9px 18px;border-top:1px solid var(--grid);font-size:14px}
div.vset:not(.vcab)>.n{flex:1;min-width:0;font-size:15px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
div.vset:not(.vcab)>b,div.vset:not(.vcab)>span:not(.n){width:48px;flex:none;text-align:right}
.cr{display:grid;grid-template-columns:58px minmax(0,1fr) 46px 50px 38px;gap:6px;align-items:center;font-size:13px;padding:9px 0;border-top:1px solid var(--grid)}
.cr.cab{font-size:11px;color:var(--mut);border-top:0;padding:4px 0}
details.cob>summary.cr{display:grid;cursor:pointer;list-style:none}details.cob>summary.cr::before{content:none;display:none}
details.cob>summary.cr span{flex:none;font-weight:400}details.cob>summary.cr small{font-size:11px}
details.cob[open]>summary.cr{background:color-mix(in srgb,var(--chip) 60%,transparent)}
.cr .tk{font:600 12px/1 ui-monospace,"SF Mono",Menlo,monospace;background:var(--chip);padding:5px 4px;border-radius:6px;text-align:center}
.cr .sc{border-radius:999px;font-size:11px;font-weight:600;text-align:center;padding:3px 0}
.sc.sp{background:color-mix(in srgb,var(--up) 16%,transparent);color:var(--up)}.sc.sn{background:color-mix(in srgb,var(--dn) 16%,transparent);color:var(--dn)}.sc.s0{background:var(--chip);color:var(--ink2)}
.cz span small{display:block;font-size:11px;font-weight:400;color:var(--mut);margin-top:2px}
details.cob .cnome{font-size:13px;color:var(--ink2);margin:8px 0 2px}
details.cob h4{font-size:12.5px;font-weight:600;margin:10px 0 3px;color:var(--ink)}
.dbar{display:flex;height:12px;border-radius:3px;overflow:hidden;gap:2px;background:var(--grid)}.dbar i{display:block;height:100%}
.dlin{font-size:13px;margin:3px 0;color:var(--ink2)}.dlin.leit{color:var(--ink);font-weight:500}
.cr .tk{position:relative}.cr .tk i.relhj{position:absolute;top:-3px;right:-3px;width:8px;height:8px;border-radius:50%;background:var(--s2);border:1.5px solid var(--bg)}
table.ctab.luc th:nth-child(1){width:40%}table.ctab.luc th:nth-child(4){width:30%}
ul.lista.rel li{grid-template-columns:62px 34px minmax(0,1fr);padding:5px 0;font-size:12px}ul.lista.rel li small{font-size:12px}ul.lista.rel li>small:first-child{color:var(--mut);font-size:11px}
.faixa{position:relative;height:10px;border-radius:5px;background:var(--grid);margin:6px 0 2px}
.faixa i{position:absolute;top:-3px;width:3px;height:16px;border-radius:2px;transform:translateX(-50%)}.faixa .med{background:var(--mut)}.faixa .hoje{background:var(--s1)}
table.ctab.rex th:nth-child(1){width:17%}table.ctab.rex th:nth-child(5){width:16%}table.ctab.rex td:nth-child(n+2),table.ctab.rex th:nth-child(n+2){text-align:right}
table.ctab{width:100%;font-size:12px;border-collapse:collapse;table-layout:fixed}table.ctab th{font-weight:500;color:var(--mut);text-align:left;font-size:11px}
table.ctab td{padding:5px 2px 5px 0;border-top:1px solid var(--grid);overflow-wrap:anywhere}table.ctab small.adt{display:block;font-size:10.5px;color:var(--mut);line-height:1.25}table.ctab th:nth-child(1){width:26%}table.ctab th:nth-child(5){width:27%}
.trava{display:flex;flex-direction:column;gap:10px;margin:4px 0 8px}
.trava p{margin:0;font-size:14px;color:var(--ink2)}
.trava input[type=password]{font:16px system-ui;padding:12px;border-radius:10px;border:1px solid var(--ring);background:var(--bg);color:var(--ink)}
.trava label{font-size:13px;color:var(--ink2);display:flex;gap:8px;align-items:center}
.trava button{font:600 15px system-ui;padding:12px;border-radius:10px;border:0;background:var(--ink);color:var(--bg);min-height:44px;cursor:pointer}
.erro{color:var(--dn)!important}
button.link{background:none;border:0;padding:0;color:var(--s1);font:inherit;cursor:pointer}
details.ned{border-top:1px solid var(--grid);padding:6px 0}
details.ned summary{font:600 15px/1.3 -apple-system,system-ui,sans-serif;cursor:pointer;display:flex;gap:8px;align-items:baseline;padding:6px 0;min-height:32px}
details.ned summary small{font-weight:400;color:var(--mut);font-size:12px;margin-left:auto}
.ncab{font-size:14px;color:var(--ink2);margin:4px 0 8px}
.nb{padding:8px 0;border-top:1px dashed var(--grid)}
.nt{font-weight:600;font-size:15px;line-height:1.3;margin-bottom:3px}
.nx{font-size:14px;line-height:1.45;color:var(--ink);overflow-wrap:anywhere}
.nb img.ng{display:block;width:100%;height:auto;margin:8px 0 2px;border-radius:6px;background:#fff}
ul.rot{list-style:none;margin:0 0 6px;padding:0}
ul.rot li{display:flex;gap:10px;align-items:flex-start;padding:7px 0;border-top:1px solid var(--grid)}
ul.rot li b{display:block;font-size:14px}
ul.rot li small{display:block;font-size:12px;color:var(--ink2);line-height:1.35}
.pill{flex:0 0 auto;min-width:68px;text-align:center;font:700 11px/1 system-ui;letter-spacing:.03em;padding:5px 6px;border-radius:999px;margin-top:1px}
.pill.ok{background:color-mix(in srgb,var(--up) 16%,transparent);color:var(--up)}
.pill.at{background:color-mix(in srgb,#d99a00 20%,transparent);color:#b07d00}
.pill.iv{background:var(--dn);color:#fff}
.rres{font-size:14px;font-weight:600;margin:6px 0 8px;padding:8px 10px;border-radius:10px}
.rres small{font-weight:400;color:var(--mut);margin-left:6px}
.rres.ok{background:color-mix(in srgb,var(--up) 12%,transparent);color:var(--up)}
.rres.at{background:color-mix(in srgb,#d99a00 16%,transparent);color:#b07d00}
.rres.iv{background:color-mix(in srgb,var(--dn) 14%,transparent);color:var(--dn)}
@media (prefers-color-scheme:dark){.pill.at,.rres.at{color:#f0b429}}
.abas button.on{background:var(--ink);color:var(--bg);border-color:var(--ink)}
.abas .sel{display:inline-block;min-width:18px;padding:2px 5px;margin-left:6px;border-radius:999px;background:var(--dn);color:#fff;font-size:11px;line-height:14px;vertical-align:1px}
.abas .sel.cz{background:var(--mut)}
.filtro{display:flex;gap:6px;margin:4px 0 6px;flex-wrap:wrap}
.filtro button{font:13px/1 system-ui;color:var(--ink2);background:transparent;border:1px solid var(--ring);border-radius:999px;padding:8px 12px;min-height:36px;cursor:pointer}
.filtro button.on{background:var(--chip);color:var(--ink);border-color:var(--mut)}
ul.docs{list-style:none;margin:0 0 4px;padding:0}
li.doc{display:flex;gap:10px;padding:8px 0;border-top:1px solid var(--grid);align-items:flex-start}
li.doc .tk{font:600 12px/1 ui-monospace,"SF Mono",Menlo,monospace;background:var(--chip);color:var(--ink);padding:5px 6px;border-radius:6px;flex:0 0 auto;min-width:46px;text-align:center}
li.doc .dt{font-size:12px;color:var(--mut)}
li.doc .tt{font-size:15px;line-height:1.3;color:var(--ink);overflow-wrap:anywhere}
li.doc .tt a{color:var(--ink);text-decoration:none;border-bottom:1px solid var(--grid)}
li.doc.rot .tt{color:var(--ink2);font-size:14px}
h3.dia{display:flex;align-items:baseline;gap:8px;margin:14px 0 2px}
h3.dia small{font-weight:400;color:var(--mut);font-size:12px;margin-left:auto}
.so-rel li.doc.rot,.so-rel h3.dia.rot{display:none}
.so-rel h3.dia.rot+ul.docs{display:none}
.so-ins li.doc:not(.ins),.so-ins h3.dia:not(.temins),.so-ins h3.dia:not(.temins)+ul.docs{display:none}
.novo{display:inline-block;margin-left:6px;padding:1px 6px;border-radius:999px;background:var(--s2);color:#fff;font-size:10px;font-weight:600;letter-spacing:.02em;vertical-align:1px}
"""


PAGE = """<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-title" content="Screening"><meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<link rel="manifest" href="manifest.webmanifest"><link rel="apple-touch-icon" href="apple-touch-icon.png"><link rel="icon" type="image/png" href="icon-192.png">
<meta name="theme-color" content="#f4f1ea" media="(prefers-color-scheme: light)"><meta name="theme-color" content="#0e1013" media="(prefers-color-scheme: dark)">
<title>Screening · celular</title><style>/*CSS*/</style></head><body><main>
<header class="top"><h1>Screening</h1><span class="chip">v/*VERSAO*/</span><span class="chip" id="chip-build">/*DATA*/</span><a href="./">versão completa</a>
<p id="offline" class="offline" hidden>Sem internet: mostrando a última versão guardada (build /*DATA*/).</p>
<nav class="abas" role="tablist"><button type="button" role="tab" data-aba="main" class="on">Main</button><button type="button" role="tab" data-aba="agenda">Agenda/*SELO_AG*/</button><button type="button" role="tab" data-aba="cvm">CVM/SEC/*SELO_CVM*/</button><button type="button" role="tab" data-aba="noticias">Notícias/*SELO_NT*/</button><button type="button" role="tab" data-aba="divida">Dívida</button><button type="button" role="tab" data-aba="cobertura">Cobertura</button><button type="button" role="tab" data-aba="recompra">Recompra</button></nav></header>
<div id="aba-main">/*MAIN*/</div>
<div id="aba-agenda" hidden>/*AGENDA*/</div>
<div id="aba-divida" hidden>/*DIVIDA*/</div>
<div id="aba-cvm" hidden>/*CVM*/</div>
<div id="aba-cobertura" hidden><section class="card" id="cob-trava"><h2>Cobertura</h2><p class="nota">Conteúdo cifrado (rating, alvo e estimativas das casas). <a href="#noticias">Digite a senha na aba Notícias</a>: ela abre as duas abas.</p></section><div id="cob-corpo" hidden></div></div>
<div id="aba-recompra" hidden>/*RECOMPRA*/</div>
<div id="aba-noticias" hidden>/*NOTICIAS*/</div>
<footer>Dados: MT5 (vigia, a cada 5 min no pregão), B3 COTAHIST e Boletim, BCB, Yahoo, CVM (RAD/IPE) e SEC (EDGAR). Build /*DATA*/ · <a href="./">painel completo</a>.</footer>
</main>/*JS*/</body></html>"""


def build_mobile() -> None:
    M = B._macro_tempo_real(_j("macro.json", {}) or {})       # Ibov, dólar, S&P e juro real pelo vigia (MT5); Brent/VIX/Treasury pelo Yahoo
    mercado = B._mercado_tickers_tempo_real(_j("mercado.json", {"tickers": {}}) or {"tickers": {}})
    minhas, cons = B.le_csv(B.MINHAS), B.le_csv(B.CONS)
    C = _j("ibov_comp.json", {}) or {}
    DI = _j("di_curva.json", {}) or {}
    DP = _j("dap_curva.json", {}) or {}                        # juro real (DAP = cupom de IPCA), gravado pelo vigia como o DI
    IB = _ibov_hoje(M)
    # 30/11/2026: três abas (pedido dele). Main = mercado do dia; Dívida Pública = juro real, Tesouro e fiscal; CVM = documentos.
    # 04/12/2026: "Lá fora" (lafora.py) logo abaixo do Hoje; aba Agenda (agenda.py) com selo = eventos de hoje
    AG = _j("agenda.json", {}) or {}
    n_ag = sum(1 for e in AG.get("eventos") or [] if e["data"] == date.today().isoformat() and e.get("peso", 1) >= 1)
    main = "".join([bloco_hoje(M, IB, DI), bloco_lafora(_j("lafora.json", {}) or {}), bloco_intraday(IB), bloco_alertas(IB),
                    bloco_setores(C, IB), bloco_valuation(M), bloco_fluxo(), bloco_liquidez(IB), bloco_di(DI), bloco_dap(DP), bloco_juro_real(M), bloco_ust()])
    divida = "".join([bloco_divida(M), bloco_contas_nacionais(M)])   # curvas de juros e juro real ficam na Main (30/11)
    cvm, n_cvm = bloco_cvm(_j("documentos_recentes.json", {}) or {})
    selo = f'<span class="sel">{n_cvm}</span>' if n_cvm else ""
    page = (PAGE.replace("/*CSS*/", CSS + CSS_ABAS).replace("/*VERSAO*/", B.versao()).replace("/*DATA*/", B.carimbo_build())
            .replace("/*SELO_CVM*/", selo).replace("/*SELO_AG*/", f'<span class="sel cz">{n_ag}</span>' if n_ag else "")
            .replace("/*AGENDA*/", bloco_agenda(AG)).replace("/*MAIN*/", main).replace("/*DIVIDA*/", divida).replace("/*CVM*/", cvm)
            .replace("/*SELO_NT*/", (lambda n: f'<span class="sel">{n}</span>' if n else "")(((_j("pesquisa_cifrada.json", {}) or {}).get("status") or {}).get("intervir") or 0))
            .replace("/*RECOMPRA*/", bloco_recompra(_j("recompra_cobertura.json", {}) or {}, _j("recompra_programas.json", {}) or {})
                     + bloco_recompra_globais(_j("recompra_globais.json", {}) or {}))
            .replace("/*NOTICIAS*/", bloco_noticias(_j("pesquisa_cifrada.json", {}) or {}))
            .replace("/*JS*/", ABAS_JS + NOTICIAS_JS + PWA_JS))
    config.OUTPUT.mkdir(parents=True, exist_ok=True)
    SAIDA.write_text(page, encoding="utf-8")
    (config.OUTPUT / "m.html").write_text(page, encoding="utf-8")     # mesmo nome do GitHub Pages: o link "Versão celular" do Painel funciona local e no ar
    print(f"ok -> {SAIDA} ({len(page) // 1024} KB)")


if __name__ == "__main__":
    build_mobile()
