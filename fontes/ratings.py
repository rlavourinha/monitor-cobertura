"""Rating e preço-alvo das casas por papel da cobertura, extraídos do começo de cada relatório de EMPRESA (PDF completo
já em texto no btg-research) + a foto semanal do JPM. Base do card Cobertura (cobertura_card.py), cifrado.

Só entra relatório que fala de UMA empresa da cobertura (relatório setorial com várias empresas fica de fora: o rating
de cada uma não está no cabeçalho). Padrões por casa (30/11/2026, conferidos nos textos):
  BTG       rating no índice; alvo no texto ("target price of R$52/share (from R$58/share)")
  Itaú BBA  "Brazil | Outperform" no cabeçalho; alvo "Target Price ... R$"
  BBI       "Ticker: RDOR3 BZ | Target Price: 42.00 (BRL) | Rating: OUTPERFORM"
  UBS       "12-month rating Neutral" / "12m price target R$51.00"
  Santander "Target Price (YE 2027) US$16.00" + "Outperform"
  MS / GS   "Stock Rating: Overweight" / "Price Target" ; "Rating: Buy" / "12-m Price Target"
  JPM       foto semanal btg-research/globais/jpm_estimativas (rating, preco_alvo, preco_alvo_data)
Rating normalizado em três baldes: compra / neutro / venda (+ o rótulo original da casa).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import config
from fontes import escopo

BTGR = config.RAIZ.parent / "btg-research"
COMPRA = {"buy", "outperform", "overweight", "compra", "strong buy", "top pick"}
NEUTRO = {"neutral", "hold", "market perform", "equal-weight", "equal weight", "equalweight", "neutro", "in line"}
VENDA = {"sell", "underperform", "underweight", "venda"}
ROTULOS = sorted(COMPRA | NEUTRO | VENDA, key=len, reverse=True)
RX_ROT = "|".join(re.escape(r).replace(r"\ ", r"[\s-]") for r in ROTULOS)
RX_RATING = [
    re.compile(rf"(?i)\brating[:\s]+({RX_ROT})\b"),                  # BBI, MS ("Stock Rating: Overweight"), GS, UBS ("12-month rating Neutral")
    re.compile(rf"(?i)^\s*(?:brazil|brasil|mexico|chile|latam)\s*\|\s*({RX_ROT})\s*$", re.M),   # Itaú BBA
    re.compile(rf"(?i)^\s*({RX_ROT})\s*$", re.M),                    # Santander: rótulo sozinho na linha
]
N = r"(\d{1,4}(?:[.,]\d{1,2})?)"
M = r"(R\$|US\$|BRL|USD|€|\$)"
# (regex, grupo da moeda, grupo do alvo, grupo do alvo anterior) — formatos estruturados do cabeçalho primeiro; o genérico
# só com moeda colada no número (senão "increase our price target by 3%" vira alvo 3, caso do UBS em 30/11/2026)
RX_ALVO = [
    (re.compile(rf"(?i)\bPO:\s*{N}\s*{M}"), 2, 1, None),          # BofA: "Maintain Rating: UNDERPERFORM | PO: 11.00 USD" (12/12/2026)
    (re.compile(rf"(?i)12m price target\s*{M}\s?{N}(?:\s*Prior\s*:\s*{M}?\s?{N})?"), 1, 2, 4),                     # UBS
    (re.compile(rf"(?i)Ticker:[^\n]*?Target Price:\s*{N}\s*\({M}\)"), 2, 1, None),                                  # BBI
    (re.compile(rf"(?i)Target Price\s*-\s*{M}\s*\(\d{{4}}\)\s*{N}"), 1, 2, None),                                    # Itaú BBA
    (re.compile(rf"(?i)Price Target\s+{M}\s?{N}\s+{M}\s?{N}"), 3, 4, 2),                                            # MS: De -> Para
    (re.compile(rf"(?im)^\s*Price target\s+{M}\s?{N}\s*$"), 1, 2, None),                                             # MS cabeçalho
    (re.compile(rf"(?i)Target Price\s*\((?:YE\s*)?\d{{4}}\)\s*{M}\s?{N}"), 1, 2, None),                             # Santander
    (re.compile(rf"(?i)target price(?: of| is| to)?\s*{M}\s?{N}(?:\s*/share)?(?:[^\n(]{{0,12}}\(from\s*{M}?\s?{N})?"), 1, 2, 4),
    (re.compile(rf"(?i)price target(?: of| is| to| at)?\s*{M}\s?{N}(?:[^\n(]{{0,20}}\((?:from|up|down)[^\d\n]{{0,20}}{M}?\s?{N})?"), 1, 2, 4),
    (re.compile(rf"(?i)\b(?:TP|PT)\b(?: of| to| at)?\s*{M}\s?{N}(?:[^\n(]{{0,20}}\((?:from|up|down)[^\d\n]{{0,20}}{M}?\s?{N})?"), 1, 2, 4),
    (re.compile(rf"(?i)preço[- ]alvo[^\d\n]{{0,25}}(R\$)\s?{N}"), 1, 2, None),
]
RX_TITULO = {"upgrade": re.compile(r"(?i)upgrad|elevamos .*recomenda"), "downgrade": re.compile(r"(?i)downgrad|rebaixamos"),
             "alvo_sobe": re.compile(r"(?i)rais(?:e|ing) (?:our )?(?:TP|PT|target)|new (?:higher )?TP|eleva(?:ndo|mos) o preço"),
             "alvo_cai": re.compile(r"(?i)(?:cut|cutting|lower|lowering|trim|trimming) (?:our )?(?:TP|PT|target)|reduz(?:indo|imos) o preço")}


def balde(rot: str | None) -> str | None:
    r = re.sub(r"[\s-]+", " ", (rot or "").strip().lower()).replace("equal weight", "equal-weight")
    if r in COMPRA:
        return "compra"
    if r in NEUTRO or r == "equal-weight":
        return "neutro"
    if r in VENDA:
        return "venda"
    return None


def _num(s: str | None) -> float | None:
    if not s:
        return None
    try:
        return float(s.replace(",", "."))
    except ValueError:
        return None


def extrai(texto: str, rating_indice: str | None = None) -> dict:
    """rating, alvo e alvo anterior do começo do relatório (antes dos avisos legais)."""
    t = texto[:6000]
    rot = (rating_indice or "").strip() or None
    if not rot:
        for rx in RX_RATING:
            m = rx.search(t)
            if m:
                rot = m.group(1)
                break
    alvo = alvo_ant = moeda = prazo = None
    for rx, gm, ga, gant in RX_ALVO:
        m = rx.search(t)
        if m:
            moeda, alvo = m.group(gm), _num(m.group(ga))
            alvo_ant = _num(m.group(gant)) if gant else None
            if alvo and 0.5 <= alvo <= 3000:
                # horizonte do alvo perto do número: "YE27", "(2027)", "(YE 2027)", "Dec-27", "dez/27"
                jan = t[max(0, m.start() - 80): m.end() + 40]
                mp = re.search(r"(?i)\b(?:YE|Dec[- ]?|dez[/ -]?|end[- ]?)\s?'?(\d{2}(?:\d{2})?)\b|\((?:YE\s*)?(20\d{2})\)", jan)
                if mp:
                    a = mp.group(1) or mp.group(2)
                    prazo = f"20{a[-2:]}"
                elif re.search(r"(?i)12[- ]?m(?:onth)?s?\s+(?:price\s+)?target|12-m price", jan):
                    prazo = "12m"
                break
            alvo = alvo_ant = None
    moeda = {"BRL": "R$", "USD": "US$", "$": "US$"}.get((moeda or "").upper(), moeda) if moeda else None
    return {"rotulo": rot.strip().title() if rot else None, "balde": balde(rot), "alvo": alvo, "alvo_ant": alvo_ant, "moeda": moeda,
            "prazo": prazo}


def _regs(rel: str) -> list[dict]:
    try:
        d = json.loads((BTGR / rel).read_text(encoding="utf-8"))
        return [r for r in (d.values() if isinstance(d, dict) else d) if isinstance(r, dict)]
    except Exception:
        return []


def _tickers(base: str, cob: dict) -> list[str]:
    return [tk for tk, rx in cob.items() if re.search(rx, base, re.I)]


def coleta() -> dict[str, list[dict]]:
    """{ticker: [registros por casa e data]} de todos os relatórios de empresa única da cobertura."""
    cob = escopo.cobertura()
    out: dict[str, list[dict]] = {}

    def add(tk, casa, r, info, fonte_txt):
        if not (info["balde"] or info["alvo"]):
            return
        out.setdefault(tk, []).append({"casa": casa, "data": str(r.get("data"))[:10], "hora": r.get("hora") or "",
                                       "titulo": str(r.get("titulo") or "")[:140], "id": str(r.get("id")), **info, "fonte": fonte_txt})

    fontes = [("BTG", "indice.json", BTGR / "txt", lambda r: f'{r.get("empresa", "")} {r.get("titulo", "")}'),
              ("Itaú BBA", "bba/indice.json", BTGR / "bba" / "txt", lambda r: re.sub(r"(?i)^Itaú BBA on ", "", str(r.get("titulo", ""))).split(":")[0]),
              ("Bradesco BBI", "bradesco/indice.json", BTGR / "bradesco" / "txt", lambda r: f'{r.get("empresa", "")}')]
    for casa, rel, txtdir, base in fontes:
        for r in _regs(rel):
            tks = _tickers(base(r), cob)
            if len(tks) != 1:
                continue
            p = txtdir / f"{r.get('id')}.txt"
            if not p.exists():
                continue
            info = extrai(p.read_text(encoding="utf-8", errors="replace"), r.get("rating") if casa == "BTG" else None)
            add(tks[0], casa, r, info, "relatório")
    for r in _regs("globais/indice.json"):
        casa = r.get("casa")
        if casa == "JPMorgan":
            continue                                         # JPM vem da foto semanal (abaixo), mais confiável
        lst = r.get(f"cobertura_{ {'Morgan Stanley': 'ms', 'Goldman Sachs': 'gs', 'UBS': 'ubs', 'Santander': 'santander', 'BofA': 'bofa'}.get(casa, '') }")
        if isinstance(lst, str):
            lst = re.findall(r"[A-Z]{2,6}\d{0,2}", lst)
        tks = [t for t in (lst or []) if t in cob]
        if len(tks) != 1:
            continue
        p = BTGR / "globais" / "txt" / f"{r.get('id')}.txt"
        if p.exists():
            add(tks[0], casa, r, extrai(p.read_text(encoding="utf-8", errors="replace"), r.get("rating")), "relatório")
    # JPM: todas as fotos semanais (a mudança de alvo/rating entre fotos vira a "última revisão")
    for f in sorted((BTGR / "globais" / "jpm_estimativas").glob("*.json")):
        try:
            J = json.loads(f.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"  [ratings] foto do JPM {f.name} não abriu: {type(e).__name__}: {str(e)[:100]}")
            continue
        for tk, e in (J.get("empresas") or {}).items():
            if tk not in cob or not (e.get("rating") or e.get("preco_alvo")):
                continue
            out.setdefault(tk, []).append({"casa": "JPMorgan", "data": e.get("preco_alvo_data") or f.stem, "foto": f.stem, "hora": "",
                                           "titulo": "foto semanal do portal", "id": f"jpm:{f.stem}", "rotulo": (e.get("rating") or "").title() or None,
                                           "balde": balde(e.get("rating")), "alvo": e.get("preco_alvo"), "alvo_ant": None,
                                           "prazo": (e.get("preco_alvo_prazo") or "")[:4] or None,
                                           "moeda": "R$" if (e.get("preco_alvo_texto") or "").startswith("R$") else None, "fonte": "foto JPM"})
    # Itaú BBA: tabela "Atualizações de Rating" da página da empresa (bba_empresas.py, 12/12/2026): rating e alvo com a data
    # de cada mudança, 2 anos. Onde existe, substitui a leitura do cabeçalho dos relatórios (que falhava em 40% deles).
    try:
        hist = json.loads((BTGR / "bba" / "ratings_historico.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        hist = {}
    for tk, linhas in hist.items():
        if tk not in cob or not linhas:
            continue
        # relatório mais novo que a última linha da tabela continua valendo (mudança entre uma foto e outra)
        out[tk] = [r for r in out.get(tk, []) if r["casa"] != "Itaú BBA" or r["data"] > linhas[-1]["data"]]
        for h in linhas:
            rot = (h.get("rating") or "").strip() or None
            parado = (rot or "").lower() in SUSPENSO                     # restrito / em revisão: o alvo deixa de valer
            out[tk].append({"casa": "Itaú BBA", "data": h["data"], "hora": "", "titulo": "tabela de ratings do portal",
                            "id": f"bba:{tk}:{h['data']}", "rotulo": rot, "balde": balde(rot),
                            "alvo": None if parado else h.get("alvo"), "alvo_ant": None, "prazo": None,
                            "moeda": {"BRL": "R$", "USD": "US$"}.get(h.get("moeda") or "", h.get("moeda") or None), "fonte": "foto BBA"})
    # Bradesco BBI: tabela Companies do portal (rating e alvo vigentes de todas as empresas; sem data da mudança). Entra como
    # mais um registro, na data em que a foto viu o valor pela 1ª vez; os relatórios continuam dando a data da revisão.
    try:
        hist = json.loads((BTGR / "bradesco" / "ratings_historico.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        hist = {}
    for tk, linhas in hist.items():
        if tk not in cob or not linhas:
            continue
        h = linhas[-1]
        rot = (h.get("rating") or "").strip().title() or None
        out.setdefault(tk, []).append({"casa": "Bradesco BBI", "data": h.get("visto") or h["data"], "hora": "", "titulo": "tabela de empresas do portal",
                                       "id": f"bbi:{tk}:{h['data']}", "rotulo": rot, "balde": balde(rot), "alvo": h.get("alvo"), "alvo_ant": None,
                                       "prazo": None, "moeda": {"BRL": "R$", "USD": "US$"}.get(h.get("moeda") or "", None), "fonte": "foto BBI"})
    return out


SUSPENSO = {"restricted", "under review", "not rated"}


def por_casa(regs: list[dict]) -> list[dict]:
    """Último registro de cada casa, com a mudança contra o registro anterior DIFERENTE (alvo ou rating)."""
    out = []
    for casa in sorted({r["casa"] for r in regs}):
        rs = sorted([r for r in regs if r["casa"] == casa], key=lambda r: (r["data"], r.get("foto", ""), r["id"]))
        ult = dict(rs[-1])
        parado = (ult.get("rotulo") or "").lower() in SUSPENSO   # casa restrita / em revisão: não herda rating nem alvo antigos
        if not ult.get("balde") and not parado:              # rating do último pode faltar (ex.: só alvo no texto): herda o último conhecido
            for r in reversed(rs):
                if r.get("balde"):
                    ult["balde"], ult["rotulo"] = r["balde"], r["rotulo"]
                    break
        if not ult.get("alvo") and not parado:
            for r in reversed(rs):
                if r.get("alvo"):
                    ult["alvo"], ult["moeda"], ult["prazo"] = r["alvo"], r.get("moeda"), r.get("prazo")
                    break
        if not ult.get("prazo"):                             # horizonte: o último relatório com o mesmo alvo que o cite
            ult["prazo"] = next((r.get("prazo") for r in reversed(rs) if r.get("prazo") and r.get("alvo") == ult.get("alvo")), None)
        ant = next((r for r in reversed(rs[:-1]) if (r.get("alvo") and r["alvo"] != ult.get("alvo")) or (r.get("balde") and r["balde"] != ult.get("balde"))), None)
        mud = {}
        if ult.get("alvo_ant") and ult.get("alvo"):
            mud["alvo"] = ult["alvo"] / ult["alvo_ant"] - 1
        elif ant and ant.get("alvo") and ult.get("alvo") and ant["alvo"] != ult["alvo"]:
            mud["alvo"] = ult["alvo"] / ant["alvo"] - 1
        if ant and ant.get("balde") and ult.get("balde") and ant["balde"] != ult["balde"]:
            ordem = {"venda": 0, "neutro": 1, "compra": 2}
            mud["rating"] = "upgrade" if ordem[ult["balde"]] > ordem[ant["balde"]] else "downgrade"
        tit = ult.get("titulo") or ""                         # o título diz a mudança quando não há registro anterior na base
        if "rating" not in mud:
            if RX_TITULO["upgrade"].search(tit):
                mud["rating"] = "upgrade"
            elif RX_TITULO["downgrade"].search(tit):
                mud["rating"] = "downgrade"
        if "alvo" not in mud:
            if RX_TITULO["alvo_sobe"].search(tit):
                mud["alvo_dir"] = 1
            elif RX_TITULO["alvo_cai"].search(tit):
                mud["alvo_dir"] = -1
        ult["mudanca"], ult["n_relatorios"] = mud, len(rs)
        # data da última revisão = 1º registro com os valores atuais; data do alvo = 1º registro com o alvo atual
        # 12/12/2026: início da sequência ATUAL de valores iguais (antes era o 1º registro da base com esses valores: um alvo
        # que foi 47, virou 54 e voltou a 47 aparecia com a data do primeiro 47). Registro sem alvo/rating não quebra a sequência.
        ult["desde"], ult["alvo_data"] = ult["data"], (ult["data"] if ult.get("alvo") else None)
        for r in reversed(rs[:-1]):
            if (r.get("alvo") or ult.get("alvo")) != ult.get("alvo") or (r.get("balde") or ult.get("balde")) != ult.get("balde"):
                break
            ult["desde"] = r["data"]
        for r in reversed(rs[:-1]):
            if not ult.get("alvo") or (r.get("alvo") or ult["alvo"]) != ult["alvo"]:
                break
            ult["alvo_data"] = r["data"]
        out.append(ult)
    return out
