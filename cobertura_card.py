"""Aba "Cobertura" do celular (pedido de 30/11/2026): cada papel da cobertura contra o Ibovespa e o DI, o P/L contra a
própria história, o retorno decomposto (lucro esperado + múltiplo + proventos) e o rating, alvo e última revisão das casas,
com um score de revisões. Vai CIFRADO (mesma senha da aba Notícias): rating, alvo e estimativas são research das casas.

Fontes (todas locais):
  preço e proventos  data/ibov_comp.json (hist desde 2019, proventos B3) + preço em tempo real do vigia (valuation)
  Ibovespa           macro.json hist + vigia (índice de retorno total: já reinveste proventos)
  DI 1 ano           data/di_hist.json, prazo constante de 365 dias interpolado entre os contratos DI1F
  P/L 12m e revisão  build.valuation_memo (BTG Stock Guide; série desde 20/04/2026) e o mapa de revisões de 1 mês
  rating e alvo      fontes/ratings.py (cabeçalho dos relatórios de empresa + foto semanal do JPM)

Score de revisões (-100 a +100), versão parcial enquanto não há série de lucro por casa (fase 2):
  50% direção das casas nos últimos 30 dias (alvo subiu - caiu, upgrade - downgrade) ÷ casas com informação
  30% revisão de lucro do ano seguinte no guia do BTG em 1 mês, limitada a ±10% (= ±100)
  20% ratings: (upgrades - downgrades) em 30 dias, limitado a ±1 por casa
"""
from __future__ import annotations

import html
import json
import math
from datetime import date, datetime, timedelta

import numpy as np

import config
from fontes import ratings as RT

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


def _betas(s: list, ibov: dict, di: dict, n: int) -> tuple[float | None, float | None]:
    """OLS de 2 fatores nos últimos n pregões: r = a + b·r_Ibov + c·ΔDI(100 bp). Devolve (b, c) com c em % por +100 bp."""
    linhas = []
    for i in range(1, len(s)):
        d0, d1 = s[i - 1][0], s[i][0]
        if d0 in ibov and d1 in ibov and d0 in di and d1 in di:
            linhas.append((s[i][2] / s[i - 1][2] - 1, ibov[d1] / ibov[d0] - 1, (di[d1] - di[d0])))   # ΔDI em p.p. = 100 bp
    linhas = linhas[-n:]
    if len(linhas) < max(40, n // 2):
        return None, None
    A = np.array(linhas)
    X = np.column_stack([np.ones(len(A)), A[:, 1], A[:, 2]])
    coef, *_ = np.linalg.lstsq(X, A[:, 0], rcond=None)
    return float(coef[1]), float(coef[2]) * 100          # DI: fração por 1 p.p. -> % por +100 bp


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
        rets = {k: _ret(s, n, ano) for k, n in HORIZ} if s else {}
        ib_r = {k: _ret(ib_tr, n, ano) for k, n in HORIZ}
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
    # cesta (pesos iguais) contra o Ibov
    cesta = {}
    for k, _ in HORIZ:
        rs = [p["rets"].get(k) for p in papeis if p["rets"].get(k) is not None]
        ib = papeis[0]["ib"].get(k) if papeis else None
        cesta[k] = {"ret": sum(rs) / len(rs) if rs else None, "ib": ib,
                    "acima": sum(1 for p in papeis if p["rets"].get(k) is not None and ib is not None and p["rets"][k] > ib), "n": len(rs)}
    dis = [p["di"] for p in papeis if p["di"] is not None]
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
    tiles = (f'<div class="tiles"><div class="tile"><div class="l">Cobertura (pesos iguais)</div><div class="v cz">{tile_cesta()}</div></div>'
             f'<div class="tile"><div class="l">Sensibilidade ao DI</div><div class="v {_cls(D["di_cesta"])}">{"—" if D["di_cesta"] is None else f"{D["di_cesta"]:+.1f}%"}</div>'
             f'<div class="d">por +100 bp no DI 1 ano · DI {D["di"][1]:.2f}% ({(D["di_1m"] or 0) * 100:+.0f} bp em 1M)</div></div>'
             f'<div class="tile"><div class="l">Score de revisões</div><div class="v {_cls(sm)}">{"—" if sm is None else f"{sm:+.0f}"}</div>'
             f'<div class="d">média dos papéis · −100 a +100</div></div></div>') if D.get("di") else ""
    seletor = '<div class="filtro hz">' + "".join(f'<button type="button" data-hz="{k}"{" class=on" if k == "1M" else ""}>{k}</button>' for k in hz) + "</div>"
    cab = '<div class="cr cab"><span>Papel</span><span>Retorno · vs Ibov</span><span>P/L 12m</span><span>Casas</span><span>Rev.</span></div>'

    def linha(p):
        rets = "".join(f'<span data-h="{k}"{" hidden" if k != "1M" else ""}><b class="{_cls(p["rets"].get(k))}">{_p(p["rets"].get(k))}</b> '
                       f'<small class="{_cls((p["rets"].get(k) or 0) - (p["ib"].get(k) or 0)) if p["rets"].get(k) is not None else ""}">α {_p((p["rets"][k] - p["ib"][k]) if (p["rets"].get(k) is not None and p["ib"].get(k) is not None) else None)}</small></span>'
                       for k in hz)
        b = p["baldes"]
        casas = " ".join(f'{b[x]}{ROT_CURTO[x]}' for x in ("compra", "neutro", "venda") if b[x]) or "—"
        sc = p["score"]
        scc = "sp" if (sc or 0) >= 10 else "sn" if (sc or 0) <= -10 else "s0"
        pl = p["pl"]
        return (f'<details class="cob"><summary class="cr"><span class="tk">{_e(p["tk"])}</span><span>{rets}</span>'
                f'<span>{_x(pl["hoje"])}</span><span class="mut">{casas}</span><span class="sc {scc}">{"—" if sc is None else f"{sc:+.0f}"}</span></summary>'
                f'{detalhe(p)}</details>')

    def detalhe(p):
        o = [f'<p class="cnome">{_e(p["nome"])} · {_e(p["setor"])} · preço {p["preco"]:.2f}</p>' if p.get("preco") else f'<p class="cnome">{_e(p["nome"])}</p>']
        d = p["dec"]
        if d:
            tot = abs(d["eps"]) + abs(d["pl"]) + abs(d["prov"]) or 1
            barra = "".join(f'<i style="width:{abs(v) / tot * 100:.0f}%;background:var(--{c})" title="{t}"></i>'
                            for v, c, t in ((d["eps"], "up" if d["eps"] >= 0 else "dn", "lucro esperado"), (d["pl"], "up" if d["pl"] >= 0 else "dn", "múltiplo"), (d["prov"], "s1", "proventos")))
            o.append(f'<h4>Retorno em 3 meses (desde {d["desde"][8:]}/{d["desde"][5:7]}) = lucro esperado + múltiplo + proventos</h4>'
                     f'<div class="dbar">{barra}</div><p class="dlin"><span class="{_cls(d["eps"])}">lucro 12m {_p(d["eps"])}</span> · '
                     f'<span class="{_cls(d["pl"])}">P/L {_p(d["pl"])}</span> · proventos {_p(d["prov"])} = <b class="{_cls(d["total"])}">{_p(d["total"])}</b></p>')
        pl = p["pl"]
        if pl["hoje"]:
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
            o.append(f'<h4>Sensibilidade (regressão diária: Ibov e DI 1 ano juntos)</h4><p class="dlin">12 meses: beta Ibov {p["beta"]:.2f} · DI {p["di"]:+.1f}% por +100 bp'
                     + (f'<br>3 meses: beta Ibov {p["beta63"]:.2f} · DI {p["di63"]:+.1f}% por +100 bp' if p["beta63"] is not None else "") + "</p>")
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
        return "".join(o)

    corpo = "".join(linha(p) for p in sorted(P, key=lambda p: (p["setor"] or "", p["tk"])))
    nota = ('<p class="nota">Retorno total (proventos reinvestidos) contra o Ibovespa, que também é de retorno total; α = diferença em p.p. '
            'Casas: C/N/V = ratings de compra, neutro e venda entre as casas com relatório de empresa identificado (BTG, Itaú BBA, BBI, JPM, MS, GS, UBS, Santander). '
            f'P/L e revisão de lucro: guia do BTG ({(D.get("guia") or "")[8:]}/{(D.get("guia") or "")[5:7]}). '
            'Score parcial: alvos e ratings das casas (70%) e revisão de lucro do guia (30%); a revisão de lucro por casa entra na fase 2. '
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
