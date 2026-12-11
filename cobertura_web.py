"""Tabela comparativa da cobertura para a versão web (slide "Cobertura · comparativo" do build.py), 11/12/2026.

Pedido dele: levar para a web o que só existia no celular. O celular mostra um papel por vez (cobertura_card.html_card);
na tela grande vale a comparação: todos os papéis numa tabela, ordenável por coluna e filtrável por setor.

Mesmos dados do celular (cobertura_card.dados(), calculados UMA vez em pesquisa_cifrada.atualiza) e mesma cifra: rating,
alvo e estimativa são research das casas e o site é público. Saída: data/cobertura_web_cifrada.json (AES-256-GCM, senha de
.secrets/pesquisa.txt), embutido no slide pelo build.py e decifrado no navegador com a mesma senha da aba Notícias do
celular (mesma chave de localStorage, 'scr-nt').

    python cobertura_web.py            # recalcula os dados e atualiza se mudou
    python cobertura_web.py --forcar
    python cobertura_web.py --html     # grava o HTML aberto em D:/tmp (conferência local; não publicar)
"""
from __future__ import annotations

import hashlib
import html
import json
import sys
from datetime import date, datetime

import config

SAIDA = config.DATA / "cobertura_web_cifrada.json"
ESTADO = config.DATA / "cobertura_web_estado.json"      # gitignored: hash do HTML já cifrado
HZ = [("1M", "1 mês"), ("3M", "3 meses"), ("No ano", "No ano"), ("12M", "12 meses")]


def _n(x, dec=1, suf="") -> str:
    """pt-BR, como o resto do Painel: 14,3"""
    if x is None:
        return "—"
    x = round(x, dec) + 0.0            # sem zero negativo ("-0,0%")
    return f"{x:,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".") + suf


def _p(x, dec=1) -> str:
    if x is None:
        return "—"
    s = _n(x * 100, dec, "%")
    return ("+" + s) if round(x * 100, dec) > 0 else s


def _sc(v) -> str:
    """score: +30, -23, 0 (sem '+0')"""
    return "—" if v is None else ("0" if round(v) == 0 else f"{v:+.0f}")


def _c(x) -> str:
    return "" if x is None else ("up" if x > 0 else "dn" if x < 0 else "")


def _e(s) -> str:
    return html.escape(str(s or ""))


def _v(x) -> str:
    """valor para ordenar (data-v); vazio = sem dado, vai para o fim"""
    return "" if x is None else f"{x:.6g}"


def _td(txt: str, v=None, cls: str = "", title: str = "", extra: str = "") -> str:
    return (f'<td{f" class={chr(34)}{cls}{chr(34)}" if cls else ""} data-v="{_v(v)}"'
            f'{f" title={chr(34)}{_e(title)}{chr(34)}" if title else ""}{extra}>{txt}</td>')


def _alfa(p: dict, k: str):
    r, b = p["rets"].get(k), p["ib"].get(k)
    return (r - b) if (r is not None and b is not None) else None


def html_web(D: dict) -> str:
    P = D["papeis"]
    hoje = date.today().isoformat()
    ces = D["cesta"]

    # ---- tiles: cesta BR (pesos iguais) contra o Ibov por horizonte, sensibilidade ao DI, score médio
    tiles = ""
    for k, rot in HZ:
        c = ces.get(k) or {}
        a = (c["ret"] - c["ib"]) if (c.get("ret") is not None and c.get("ib") is not None) else None
        tiles += (f'<div class="tile"><div class="l">Cobertura BR vs Ibov · {rot}</div><div class="v {_c(a)}">{_p(a)}</div>'
                  # span.it: cada item fica inteiro na quebra de linha, com o separador preso ao item anterior
                  f'<div class="d"><span class="it">cesta {_p(c.get("ret"))} ·</span> <span class="it">Ibov {_p(c.get("ib"))} ·</span> '
                  f'<span class="it">{c.get("acima", 0)} de {c.get("n", 0)} acima</span></div></div>')
    if D.get("di"):
        dc = D.get("di_cesta")
        tiles += (f'<div class="tile"><div class="l">Sensibilidade ao DI</div><div class="v {_c(dc)}">{"—" if dc is None else ("+" if round(dc, 1) > 0 else "") + _n(dc, 1, "%")}</div>'
                  f'<div class="d"><span class="it">por +100 bp no DI 1 ano ·</span> '
                  f'<span class="it">DI {_n(D["di"][1], 2, "%")} ({(D.get("di_1m") or 0) * 100:+.0f} bp em 1 mês)</span></div></div>')
    sm = D.get("score_medio")
    tiles += (f'<div class="tile"><div class="l">Score de revisões</div><div class="v {_c(sm)}">{_sc(sm)}</div>'
              f'<div class="d"><span class="it">média de {len(P)} papéis ·</span> <span class="it">-100 a +100</span></div></div>')

    # ---- filtros: setor (o sufixo "· exterior" vira marca na linha) e modo dos retornos
    base = lambda s: (s or "").split(" · ")[0]
    setores = sorted({base(p["setor"]) for p in P})
    chips = ('<button type="button" class="on" data-set="">Todos</button>'
             + "".join(f'<button type="button" data-set="{_e(s)}">{_e(s)}</button>' for s in setores)
             + '<button type="button" data-set="@ext">Exterior</button>')
    barra = (f'<div class="cobw-bar"><div class="resol" id="cobw-set">{chips}</div>'
             '<div class="resol" id="cobw-modo"><button type="button" class="on" data-modo="a">α vs índice</button>'
             '<button type="button" data-modo="r">Retorno total</button></div>'
             '<span class="mut" id="cobw-n"></span></div>')

    def th(rot, k, title="", cls=""):
        return f'<th data-k="{k}"{f" class={chr(34)}{cls}{chr(34)}" if cls else ""}{f" title={chr(34)}{_e(title)}{chr(34)}" if title else ""}>{rot}</th>'
    grupos = ('<tr class="grp"><th colspan="3"></th><th colspan="5">Retorno<span class="cobw-m-a"> · α contra o índice (p.p.)</span><span class="cobw-m-r"> total</span></th>'
              '<th colspan="3">P/L 12 meses à frente</th><th colspan="3">Lucro e múltiplo</th>'
              '<th colspan="5">Casas</th><th colspan="2">Sensibilidade</th></tr>')
    cab = ("<tr>" + th("Papel", "tk", cls="l") + th("Setor", "setor", cls="l") + th("Preço", "preco")
           + th("Dia", "dia", "variação de hoje (vigia, 5 em 5 min; exterior pelo Yahoo)")
           + "".join(th(k, f"h{i}") for i, (k, _) in enumerate(HZ))
           + th("Hoje", "pl") + th("vs média", "plm", "P/L de hoje contra a média da própria série (guia do BTG, desde abr/2026)")
           + th("Faixa", "plf", "posição de hoje entre o mínimo e o máximo da série; traço = média")
           + th("Rev. 1M", "rev", "revisão do lucro do ano seguinte no guia do BTG em 1 mês")
           + th("Lucro 3M", "eps", "parte do retorno de 3 meses que veio do lucro esperado 12 meses")
           + th("Múlt. 3M", "mult", "parte do retorno de 3 meses que veio do P/L")
           + th("C · N · V", "casas", "casas com rating de compra, neutro e venda") + th("Upside", "up", "média do upside dos alvos das casas (mesma moeda do preço)")
           + th("30 dias", "mud", "alvos e ratings revistos para cima e para baixo em 30 dias")
           + th("Rel.", "rel", "relatórios da empresa em 21 dias; ponto = relatório hoje") + th("Score", "score", "score de revisões, -100 a +100")
           + th("β", "beta", "beta de 12 meses contra o índice do papel") + th("DI", "di", "variação do papel por +100 bp no juro de referência (regressão de 12 meses)")
           + "</tr>")

    linhas = ""
    for p in sorted(P, key=lambda p: (-(p["score"] if p["score"] is not None else -999), p["tk"])):
        ext = p.get("mercado") != "br"
        mv = p.get("mov") or {}
        dia = mv.get("r1") if mv.get("r1") is not None else p["rets"].get("1D")
        rels = (p.get("rels") or {})
        n_rel = rels.get("empresa_n", len(rels.get("empresa") or []))
        rel_hoje = any(r.get("data") == hoje for r in rels.get("empresa") or [])
        tk = (f'<td class="tk l" data-v="{_e(p["tk"])}">{_e(p["tk"])}'
              + ('<i class="ext" title="listada fora; comparada com o índice do mercado dela">ext</i>' if ext else "")
              + f'<small>{_e(p["nome"])}</small></td>')
        st = f'<td class="l mut" data-v="{_e(base(p["setor"]))}">{_e(base(p["setor"]))}</td>'
        moeda = p.get("moeda") or "R$"
        preco = _td(f'<small class="mut">{_e(moeda)}</small> {_n(p["preco"], 2)}' if p.get("preco") else "—", p.get("preco"))
        hz = ""
        for k, _ in HZ:
            a, r = _alfa(p, k), p["rets"].get(k)
            hz += (f'<td data-a="{_v(a)}" data-r="{_v(r)}" title="{_e(p.get("bench") or "Ibovespa")} {_p(p["ib"].get(k))} · papel {_p(r)}">'
                   f'<span class="cobw-m-a {_c(a)}">{"—" if a is None else ("+" if round(a * 100, 1) > 0 else "") + _n(a * 100, 1)}</span>'
                   f'<span class="cobw-m-r {_c(r)}">{_p(r)}</span></td>')
        pl = p["pl"]
        jpm = pl.get("fonte") == "JPM"
        plh = _td((_n(pl["hoje"], 1, "x") + ('<i class="ext" title="P/L do JPM para o ano seguinte, levado ao preço de hoje; sem série">JPM</i>' if jpm else ""))
                  if pl.get("hoje") else "—", pl.get("hoje"))
        vm = (pl["hoje"] / pl["media"] - 1) if (pl.get("hoje") and pl.get("media")) else None
        plm = _td(_p(vm, 0), vm, "mut" if vm is None else "", f'média {_n(pl.get("media"), 1, "x")}' if pl.get("media") else "")
        if pl.get("hoje") and pl.get("min") and pl.get("max") and pl["max"] > pl["min"]:
            pos = max(0.0, min(100.0, (pl["hoje"] - pl["min"]) / (pl["max"] - pl["min"]) * 100))
            med = (pl["media"] - pl["min"]) / (pl["max"] - pl["min"]) * 100
            plf = _td(f'<span class="fx"><i class="m" style="left:{med:.0f}%"></i><i class="h" style="left:{pos:.0f}%"></i></span>', pos,
                      title=f'mín {_n(pl["min"], 1, "x")} · média {_n(pl["media"], 1, "x")} · máx {_n(pl["max"], 1, "x")}')
        else:
            plf = _td('<span class="mut">—</span>', None)
        rev = _td(_p(p.get("rev1m")), p.get("rev1m"), _c(p.get("rev1m")))
        d = p.get("dec") or {}
        eps = _td(_p(d.get("eps")), d.get("eps"), _c(d.get("eps")))
        mult = _td(_p(d.get("pl")), d.get("pl"), _c(d.get("pl")))
        b = p["baldes"]
        tot = b["compra"] + b["neutro"] + b["venda"]
        casas = _td(f'<span class="up">{b["compra"]}</span> · {b["neutro"]} · <span class="dn">{b["venda"]}</span>' if tot else "—",
                    (b["compra"] - b["venda"]) / tot if tot else None)
        ups = [c["upside"] for c in p["casas"] if c.get("upside") is not None]
        um = sum(ups) / len(ups) if ups else None
        up = _td(_p(um, 0), um, _c(um), f'{len(ups)} alvo(s): de {_p(min(ups), 0)} a {_p(max(ups), 0)}' if ups else "sem alvo na moeda do preço")
        sd = p["score_det"]
        pos_, neg_ = sd["up"] + sd["upg"], sd["dn"] + sd["dng"]
        mud = _td((f'<span class="up">▲{pos_}</span> <span class="dn">▼{neg_}</span>' if (pos_ or neg_) else '<span class="mut">—</span>'),
                  (pos_ - neg_) if sd["n"] else None,
                  title=f'{sd["up"]} alvo(s) para cima, {sd["dn"]} para baixo, {sd["upg"]} upgrade(s), {sd["dng"]} downgrade(s), de {sd["n"]} casa(s)')
        rel = _td(f'{n_rel}' + ('<i class="hj" title="relatório hoje"></i>' if rel_hoje else ""), n_rel)
        sc = p["score"]
        scc = "sp" if (sc or 0) >= 10 else "sn" if (sc or 0) <= -10 else "s0"
        score = _td(f'<span class="sc {scc}">{_sc(sc)}</span>', sc)
        beta = _td(_n(p.get("beta"), 2), p.get("beta"))
        di = _td("—" if p.get("di") is None else ("+" if round(p["di"], 1) > 0 else "") + _n(p["di"], 1, "%"), p.get("di"), _c(p.get("di")),
                 f'por +100 bp em {p.get("juro") or "juro"}' if p.get("di") is not None else "")
        linhas += (f'<tr data-setor="{_e(base(p["setor"]))}" data-ext="{1 if ext else 0}">{tk}{st}{preco}{_td(_p(dia), dia, _c(dia))}{hz}'
                   f'{plh}{plm}{plf}{rev}{eps}{mult}{casas}{up}{mud}{rel}{score}{beta}{di}</tr>')

    guia = D.get("guia") or ""
    nota = ('<p class="note">Retorno total (proventos reinvestidos) contra o índice do mercado de cada papel; α = diferença em p.p. '
            'Brasileiras: Ibovespa e DI 1 ano. NU, XP e INTR: Ibovespa em US$. V, MA e VZ: S&P 500 e Treasury 10 anos. TEF: Euro Stoxx 50. '
            f'P/L e revisão de lucro: guia do BTG ({guia[8:]}/{guia[5:7]}); papel marcado JPM usa o P/L do JPM para o ano seguinte e não tem série. '
            'Lucro 3M e Múlt. 3M: retorno de preço de 3 meses = lucro esperado 12 meses × P/L. '
            'Casas: BTG, Itaú BBA, BBI, JPM, MS, GS, UBS e Santander, pelo relatório de empresa mais recente de cada uma. '
            'Score: alvos e ratings das casas em 30 dias (70%) e revisão de lucro (30%). Clique no cabeçalho para ordenar.</p>')
    return (f'<div class="tiles cobw-tiles">{tiles}</div>{barra}'
            f'<div class="panel cobw-wrap"><table class="compact cobw modo-a" id="cobw-t"><thead>{grupos}{cab}</thead><tbody>{linhas}</tbody></table></div>'
            f'{nota}<p class="carimbo">Dados do laptop em {{{{CONFERIDO}}}}.</p>')


def atualiza(D: dict, senha: str, agora: datetime | None = None, forcar: bool = False) -> str:
    """Cifra e grava data/cobertura_web_cifrada.json quando o HTML muda (a hora entra depois do hash)."""
    import pesquisa_cifrada as PC
    agora = agora or datetime.now()
    texto = html_web(D)
    h = hashlib.sha256((texto + "\0" + senha).encode("utf-8")).hexdigest()
    try:
        est = json.loads(ESTADO.read_text(encoding="utf-8")) if ESTADO.exists() else {}
    except (OSError, ValueError):
        est = {}
    if not forcar and est.get("hash") == h and SAIDA.exists():
        return "sem mudança"
    doc = PC.cifra(texto.replace("{{CONFERIDO}}", f"{agora:%d/%m %H:%M}"), senha)
    doc["atualizado"] = agora.isoformat(timespec="minutes")      # aberto: só a hora e a contagem
    doc["n"] = len(D.get("papeis") or [])
    SAIDA.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    ESTADO.write_text(json.dumps({"hash": h, "quando": agora.isoformat(timespec="seconds")}), encoding="utf-8")
    return f"recifrado ({len(texto) // 1024} KB, {doc['n']} papéis)"


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    import cobertura_card
    import pesquisa_cifrada as PC
    Dd = cobertura_card.dados()
    if "--html" in sys.argv:
        from pathlib import Path
        Path("D:/tmp/cobertura_web_aberto.html").write_text(html_web(Dd), encoding="utf-8")
        print("ok -> D:/tmp/cobertura_web_aberto.html (aberto; não publicar)")
    else:
        print(atualiza(Dd, PC._senha(), forcar="--forcar" in sys.argv))
