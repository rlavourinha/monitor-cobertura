"""Mais informação por papel na aba Cobertura do celular (pedido de 01/12/2026): relatórios recentes das casas e o
movimento do dia explicado. Entra no card cifrado (cobertura_card.py), porque título de relatório é research das casas.

Relatórios recentes (21 dias), de todos os índices do btg-research:
  BTG (indice.json), Itaú BBA (bba/), Bradesco BBI (bradesco/) e globais (JPM, MS, GS, UBS, Santander; globais/).
  Da empresa: o padrão do papel (escopo.COB_RX) no nome da empresa ou no título; nas globais, também a marca
  cobertura_<casa> que o coletor grava. Do setor: o padrão do setor (escopo.SETORES_COB) sem citar o papel.
  Hora só quando o índice tem (BBI); "00:00" do BBI é dia anterior sem hora e conta como sem hora.

Movimento do dia:
  brasileiras  data/alertas_tempo_real.json do vigia (5 em 5 min): retorno no dia, alfa contra o Ibovespa pelo beta,
               z do alfa, volume projetado do dia contra a média de 20 dias (perfil intradiário da B3).
  setor        média dos outros papéis da cobertura no mesmo setor, do mesmo arquivo.
  pares de fora Yahoo (cotação com ~15 min de atraso), só onde há par comparável (telecom, pagamentos).
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta

import config
from fontes import escopo

BTGR = config.RAIZ.parent / "btg-research"
DIAS_REL = 21
MAX_EMPRESA, MAX_SETOR = 8, 5

# setor do cobertura.json -> chave de escopo.SETORES_COB
SETOR_ESCOPO = {"Saúde": "Saúde", "Bancos": "Financeiro", "Seguros": "Seguros", "Telecom": "Telecom",
                "Pagamentos": "Pagamentos", "Locação/Mobilidade": "Aluguel de carros", "Consumo/Serviços": "Academias"}

# pares de fora por setor (Yahoo); só onde a comparação faz sentido
PARES_FORA = {"Telecom": [("Verizon", "VZ"), ("AT&T", "T"), ("T-Mobile US", "TMUS"), ("Deutsche Telekom", "DTE.DE"),
                          ("Telefónica", "TEF.MC"), ("América Móvil", "AMX")],
              "Pagamentos": [("Visa", "V"), ("Mastercard", "MA"), ("American Express", "AXP"), ("PayPal", "PYPL")]}

CASA_GLOBAL = {"JPMorgan": "jpm", "Morgan Stanley": "ms", "Goldman Sachs": "gs", "UBS": "ubs", "Santander": "santander"}


def _regs(rel: str) -> list[dict]:
    try:
        d = json.loads((BTGR / rel).read_text(encoding="utf-8"))
        return [r for r in (d.values() if isinstance(d, dict) else d) if isinstance(r, dict)]
    except Exception:
        return []


def _hora(r: dict) -> str:
    h = str(r.get("hora") or "")
    h = h[11:16] if len(h) >= 16 else ""
    if h in ("", "00:00"):
        return ""
    return f"~{h[:2]}h" if r.get("hora_aprox") else h     # BBI "há N horas": só a hora cheia, marcada aproximada


def relatorios(dias: int = DIAS_REL) -> dict[str, dict[str, list[dict]]]:
    """{ticker: {"empresa": [...], "setor": [...]}} com {casa, data, hora, titulo}, mais recente primeiro."""
    cob = escopo.cobertura()                                   # {ticker: regex}
    emp = json.loads((config.RAIZ / "cobertura.json").read_text(encoding="utf-8"))["empresas"]
    setor_rx = {tk: escopo.SETORES_COB.get(SETOR_ESCOPO.get(e.get("setor"), "")) for tk, e in emp.items()}
    corte = (date.today() - timedelta(days=dias)).isoformat()
    fora = re.compile(escopo.FORA, re.I)
    itens = []                                                 # (casa, registro, texto para casar, tickers marcados)
    for casa, rel in (("BTG", "indice.json"), ("Itaú BBA", "bba/indice.json"), ("Bradesco BBI", "bradesco/indice.json")):
        for r in _regs(rel):
            itens.append((casa, r, f'{r.get("empresa", "")} {r.get("titulo", "")}', []))
    for r in _regs("globais/indice.json"):
        casa = r.get("casa") or "?"
        marc = r.get(f'cobertura_{CASA_GLOBAL.get(casa, "")}') or []
        if isinstance(marc, str):
            marc = re.findall(r"[A-Z]{1,6}\d{0,2}", marc)
        if len(marc) > 2:                                      # estratégia/guia com muitos papéis não é relatório da empresa
            marc = []
        empr = str(r.get("empresa") or "")
        empr = "" if "," in empr else empr                     # lista de RICs (UBS/GS) não identifica o assunto
        itens.append((casa, r, f'{empr} {r.get("titulo", "")}', list(marc)))
    out: dict[str, dict[str, list[dict]]] = {tk: {"empresa": [], "setor": []} for tk in emp}
    vistos: set = set()
    for casa, r, txt, marc in itens:
        d = str(r.get("data") or "")[:10]
        if d < corte:
            continue
        chave = (casa, str(r.get("id")))
        if chave in vistos:
            continue
        vistos.add(chave)
        reg = {"casa": casa, "data": d, "hora": _hora(r), "titulo": re.sub(r"\s+", " ", str(r.get("titulo") or "")).strip(),
               "empresa": str(r.get("empresa") or "")}
        if fora.search(txt):
            continue
        # marca do coletor global com dois papéis: se o título nomeia um deles, só ele ("Inter & Co" marcado INTR+ITUB4);
        # se não nomeia nenhum ("Brazilian Telcos", "V/MA"), vale para os dois
        marc = [t for t in marc if t in out]
        nomeados = {t for t in marc if re.search(cob.get(t, "^$"), str(r.get("titulo") or ""), re.I)}
        marc_ok = nomeados or set(marc)
        da_empresa = {tk for tk, rx in cob.items() if re.search(rx, txt, re.I)} | marc_ok
        for tk in da_empresa:
            out[tk]["empresa"].append(reg)
        for tk, rx in setor_rx.items():
            if rx and tk not in da_empresa and re.search(rx, txt, re.I):
                out[tk]["setor"].append(reg)
    for tk in out:
        for k, lim in (("empresa", MAX_EMPRESA), ("setor", MAX_SETOR)):
            lst = sorted(out[tk][k], key=lambda x: (x["data"], x["hora"].replace("~", "").replace("h", ":30") if x["hora"] else "99:99"), reverse=True)
            out[tk][k + "_n"] = len(lst)
            out[tk][k] = lst[:lim]
    return out


# ------------------------------------------------------------------------------------------------- lucro por casa
def lucro_por_casa(S: dict[str, list[dict]], dias_rev: int = 30) -> dict:
    """Resumo por casa a partir de fontes.lucro_modelos.series()[ticker]: última estimativa (EPS, senão lucro) dos dois
    próximos anos, revisão do ano seguinte contra a versão anterior e contra a versão de ~1 mês atrás, e o consenso
    Bloomberg que o JPM mostra. Revisão só compara a mesma medida (EPS com EPS, lucro com lucro) da mesma casa."""
    a0, a1 = str(date.today().year), str(date.today().year + 1)
    corte = (date.today() - timedelta(days=dias_rev)).isoformat()
    linhas, cons = [], None
    for casa, regs in sorted(S.items()):
        ult = regs[-1]
        med = "eps" if ult.get("eps", {}).get(a1) is not None else "lucro"
        v0, v1 = ult.get(med, {}).get(a0), ult.get(med, {}).get(a1)
        if v1 is None:
            continue
        ant = next((r for r in reversed(regs[:-1]) if r.get(med, {}).get(a1) not in (None, v1)), None)
        rev = (v1 / ant[med][a1] - 1) if ant and ant[med][a1] else None
        base30 = next((r for r in reversed(regs[:-1]) if r["data"] <= corte and r.get(med, {}).get(a1)), None)
        rev30 = (v1 / base30[med][a1] - 1) if base30 else None
        rev_rec = rev if (ant and ult["data"] >= corte) else None          # revisão feita nos últimos 30 dias
        linhas.append({"casa": casa, "medida": med, "v0": v0, "v1": v1, "moeda": ult.get("moeda"), "data": ult["data"],
                       "fonte": ult.get("fonte"), "rev": rev, "rev_de": ant["data"] if ant else None, "rev30": rev30,
                       "rev_rec": rev_rec, "n_versoes": len(regs), "primeira": regs[0]["data"]})
        if ult.get("consenso", {}).get(a1) is not None:
            cons = {"v0": ult["consenso"].get(a0), "v1": ult["consenso"][a1], "data": ult["data"]}
    eps1 = [l["v1"] for l in linhas if l["medida"] == "eps"]
    return {"a0": a0, "a1": a1, "linhas": linhas, "consenso": cons,
            "faixa": (min(eps1), max(eps1), sum(eps1) / len(eps1)) if len(eps1) >= 2 else None}


# ------------------------------------------------------------------------------------------------- movimento do dia
def _pares_fora(syms: list[str]) -> dict[str, dict]:
    """Variação no dia pelo Yahoo (intraday, ~15 min de atraso), com cache de 10 min em data/cobertura_pares.json."""
    from datetime import datetime
    from fontes import yahoo
    arq = config.DATA / "cobertura_pares.json"
    try:
        C = json.loads(arq.read_text(encoding="utf-8")) if arq.exists() else {}
    except (OSError, ValueError):
        C = {}
    agora = datetime.now()
    mudou = False
    for s in syms:
        e = C.get(s) or {}
        try:
            velho = (agora - datetime.fromisoformat(e.get("t"))).total_seconds() > 600
        except (TypeError, ValueError):
            velho = True
        if velho:
            m = yahoo.intraday(s)
            if m and m.get("preco") and m.get("fech_anterior"):
                C[s] = {"t": agora.isoformat(timespec="seconds"), "var": m["preco"] / m["fech_anterior"] - 1, "hora": m.get("hora")}
                mudou = True
    if mudou:
        arq.write_text(json.dumps(C), encoding="utf-8")
    return C


def movimento(papeis: list[dict]) -> dict[str, dict]:
    """{ticker: {...}} para as brasileiras (vigia) e as gringas (Yahoo). `papeis` = lista do card (tk, setor, mercado, rets)."""
    try:
        A = json.loads((config.DATA / "alertas_tempo_real.json").read_text(encoding="utf-8"))
    except Exception:
        A = {}
    hoje = date.today().isoformat()
    vigia_hoje = str(A.get("hora") or "")[:10] == hoje
    P = A.get("papeis") or {}
    ib = (A.get("ibov") or {}).get("r1") if vigia_hoje else None
    emp = json.loads((config.RAIZ / "cobertura.json").read_text(encoding="utf-8"))["empresas"]
    setores = {}
    for tk, e in emp.items():
        if tk in P and vigia_hoje:
            setores.setdefault(e.get("setor"), {})[tk] = P[tk].get("r1")
    syms = sorted({s for p in papeis for _, s in PARES_FORA.get((emp.get(p["tk"]) or {}).get("setor"), [])} | {"^GSPC", "^STOXX50E"})
    Y = _pares_fora(syms)
    out = {}
    for p in papeis:
        tk = p["tk"]
        setor = (emp.get(tk) or {}).get("setor")
        pares = [(n, s, (Y.get(s) or {}).get("var")) for n, s in PARES_FORA.get(setor, []) if s != p.get("sym")]
        pares = [x for x in pares if x[2] is not None]
        m = {"pares": pares, "pares_media": (sum(v for *_, v in pares) / len(pares)) if pares else None, "hora": None}
        if p.get("mercado") == "br":
            a = P.get(tk) or {}
            if not vigia_hoje or a.get("r1") is None:
                out[tk] = m
                continue
            outros = {k: v for k, v in setores.get(setor, {}).items() if k != tk and v is not None}
            m.update(r1=a["r1"], ibov=ib, alpha=a.get("alpha"), z_alpha=a.get("z_alpha"), beta=a.get("beta"), vrel=a.get("vrel"),
                     fin_proj=a.get("fin_proj"), fin_med=a.get("fin_med"), hora=str(a.get("hora") or A.get("hora") or "")[11:16],
                     setor=setor, setor_media=(sum(outros.values()) / len(outros)) if outros else None, setor_n=len(outros),
                     bench="Ibovespa")
        else:
            y = Y.get(p.get("sym") or "") or {}
            bench = {"us": "^GSPC", "eu": "^STOXX50E"}.get(p.get("mercado"))
            if y.get("var") is None:
                out[tk] = m
                continue
            b = (Y.get(bench) or {}).get("var") if bench else None
            m.update(r1=y["var"], ibov=b, alpha=(y["var"] - b) if b is not None else None, hora=str(y.get("hora") or "")[11:16],
                     setor=setor, bench={"us": "S&P 500", "eu": "Euro Stoxx 50"}.get(p.get("mercado"), "índice"))
        m["leitura"] = _leitura(m)
        out[tk] = m
    return out


def _leitura(m: dict) -> str:
    """Uma frase: o movimento é do mercado, do setor ou do papel; e o volume."""
    r1, al, sm, pm = m.get("r1"), m.get("alpha"), m.get("setor_media"), m.get("pares_media")
    if r1 is None:
        return ""
    pct = lambda x: f"{x * 100:+.1f}%"
    bench = m.get("bench") or "índice"
    partes = []
    z = m.get("z_alpha")
    pequeno = (abs(al) < 0.005) if al is not None else False
    if al is not None and (pequeno or (z is not None and abs(z) < 0.75)):
        partes.append(f"acompanha o {bench} (alfa {al * 100:+.1f} pp pelo beta)")
    elif sm is not None and abs(r1 - sm) < 0.01:
        txt = f"movimento do setor no Brasil (pares da cobertura {pct(sm)})"
        if pm is not None and abs(sm - pm) >= 0.01:
            txt += f"; lá fora o setor não acompanha (pares {pct(pm)})"
        elif pm is not None:
            txt += f", igual lá fora (pares {pct(pm)})"
        partes.append(txt)
    elif sm is None and pm is not None and abs(r1 - pm) < 0.01:
        partes.append(f"movimento do setor (pares {pct(pm)})")
    else:
        ref = [x for x in (sm, pm) if x is not None]
        if ref:
            partes.append(f"movimento próprio do papel: {pct(r1)} contra pares " + " e ".join(pct(x) for x in ref)
                          + (f" e alfa {al * 100:+.1f} pp contra o {bench}" if al is not None else ""))
        elif al is not None:
            partes.append(f"alfa de {al * 100:+.1f} pp contra o {bench} pelo beta")
    v = m.get("vrel")
    if v is not None:
        if v >= 1.5:
            partes.append(f"volume alto, {v:.1f}× a média projetada")
        elif v <= 0.6:
            partes.append(f"volume fraco, {v:.1f}× a média projetada")
        else:
            partes.append(f"volume normal ({v:.1f}× a média)")
    s = "; ".join(partes)
    return (s[:1].upper() + s[1:] + ".") if s else ""
