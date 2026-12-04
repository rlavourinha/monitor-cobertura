"""Agenda macro + micro (04/12/2026) -> data/agenda.json, lido pela aba Agenda do celular (mobile.bloco_agenda).

Macro, só fonte oficial:
  Brasil  BCB (Copom, atas, RPM, Focus, notas de crédito/fiscal/externo, IBC-Br, CMN; cache de leitura.atualiza_calendario_bcb)
          IBGE (API v3 de calendário: IPCA, IPCA-15, PIB, PNAD, PIM, PMC, PMS)
  EUA     Fed (FOMC, federalreserve.gov/monetarypolicy/fomccalendars.htm), BEA (PIB e PCE, calendário .ics),
          BLS (payroll, CPI, PPI, JOLTS: data/agenda_bls.json, lido à mão porque o BLS devolve 403 a robô)
Micro (só cobertura.json):
  - documentos da própria empresa (CVM/SEC, data/documentos_recentes.json): comunicado de data de resultado, teleconferência,
    investor day, calendário de eventos corporativos. O Opus lê o PDF e extrai a data -> data/agenda_docs.json (acumula:
    a data anunciada continua na agenda depois que o documento sai da janela de 45 dias). Status "confirmada".
  - Yahoo (data do próximo resultado, com a marca isEarningsDateEstimate): "estimada", só onde a empresa não confirmou.
  - data/agenda_manual.json: o que ele contar e não estiver em documento ({"eventos": [{"data","hora","quem","evento"}]}).

    python agenda.py              # atualiza tudo (Opus só se houver documento novo)
    python agenda.py --sem-claude
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import config

SAIDA = config.DATA / "agenda.json"
DOCS = config.DATA / "agenda_docs.json"          # eventos extraídos dos documentos (acumula)
BLS = config.DATA / "agenda_bls.json"
MANUAL = config.DATA / "agenda_manual.json"
MATERIAL = config.OUTPUT / "agenda_material.md"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"}
BRT, NY = ZoneInfo("America/Sao_Paulo"), ZoneInfo("America/New_York")
ANTES, DEPOIS = 3, 200                            # janela: 3 dias para trás, ~6 meses para frente
ACOMPANHA: dict[str, str] = {}               # 04/12: Cyrela e Cury fora a pedido dele (Localiza já está no cobertura.json)
YAHOO = {"NU": "NU", "XP": "XP", "INTR": "INTR", "V": "V", "MA": "MA", "VZ": "VZ", "TEF": "TEF.MC", "TIT": "TIT.MI", "CEF": None}

# BCB: o que entra (Comef e IC-Br ficam de fora). peso 2 = destaque na agenda
BCB_PESO = {"Reuniões do Copom": 2, "Atas e Comunicados do Copom": 1, "Relatório de Política Monetária": 1, "Focus": 0,
            "Estatísticas monetárias e de crédito": 1, "Estatísticas fiscais": 1, "Estatísticas do setor externo": 1,
            "Índice de atividade econômica (IBC-Br)": 1, "Relatório de Estabilidade Financeira": 1, "Reuniões do CMN e COMOC": 1}
IBGE_SEL = [  # (regex no título, nome curto, peso)
    (r"Consumidor Amplo 15", "IPCA-15", 2), (r"Consumidor Amplo Especial", None, 0), (r"Consumidor Amplo$", "IPCA", 2),
    (r"Contas Nacionais Trimestrais", "PIB trimestral", 2), (r"Amostra de Domic.lios Cont.nua Mensal", "PNAD (desemprego)", 1),
    (r"Produ..o F.sica - Brasil", "Produção industrial (PIM)", 1), (r"Pesquisa Mensal de Com.rcio", "Varejo (PMC)", 1),
    (r"Pesquisa Mensal de Servi.os", "Serviços (PMS)", 1)]


def _get(url: str, timeout: int = 40) -> bytes:
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read()


def _ev(d: str, hora: str, area: str, pais: str, quem: str, evento: str, status: str = "oficial", peso: int = 1,
        fonte: str = "", link: str = "") -> dict:
    return {"data": d, "hora": hora, "area": area, "pais": pais, "quem": quem, "evento": evento, "status": status,
            "peso": peso, "fonte": fonte, "link": link}


def _ny(d: str, h: str) -> tuple[str, str]:
    """Data/hora de Nova York -> Brasília."""
    t = datetime.fromisoformat(f"{d}T{h}").replace(tzinfo=NY).astimezone(BRT)
    return t.date().isoformat(), t.strftime("%H:%M")


# ------------------------------------------------------------------------------------------------------------- macro
def bcb() -> list[dict]:
    import leitura
    out = []
    for e in leitura.atualiza_calendario_bcb().get("eventos", []):
        if e["lista"] not in BCB_PESO:
            continue
        p = BCB_PESO[e["lista"]]
        nome, hora = e["evento"], e["hora"]
        if e["lista"] == "Reuniões do Copom":
            p = 2 if "decisão" in nome else 0
            if "decisão" in nome:
                nome, hora = "Copom: decisão da Selic", hora or "18:30"
        out.append(_ev(e["data"], hora, "macro", "BR", "BCB", nome, peso=p, fonte="BCB",
                       link="https://www.bcb.gov.br/acessoinformacao/calendario"))
    return out


def ibge(d0: date, d1: date) -> list[dict]:
    u = f"https://servicodados.ibge.gov.br/api/v3/calendario/?de={d0:%m-%d-%Y}&ate={d1:%m-%d-%Y}&qtd=1000"
    out = []
    for it in json.loads(_get(u).decode("utf-8")).get("items", []):
        tit = (it.get("titulo") or "").strip()
        for rx, nome, peso in IBGE_SEL:
            if re.search(rx, tit):
                if nome:
                    t = datetime.strptime(it["data_divulgacao"], "%d/%m/%Y %H:%M:%S")   # a API dá a hora em UTC (12:00 = 9h)
                    t = t.replace(tzinfo=ZoneInfo("UTC")).astimezone(BRT)
                    ref = it.get("mes_referencia_fim") or it.get("mes_referencia_inicio")
                    ano = it.get("ano_referencia_fim") or it.get("ano_referencia_inicio")
                    sufixo = ""
                    if ref and ano and nome != "PIB trimestral":
                        sufixo = f" de {['jan','fev','mar','abr','mai','jun','jul','ago','set','out','nov','dez'][int(ref) - 1]}/{str(ano)[2:]}"
                    elif ref and ano:
                        sufixo = f" ({(int(ref) - 1) // 3 + 1}T{str(ano)[2:]})"
                    out.append(_ev(t.date().isoformat(), t.strftime("%H:%M"), "macro", "BR", "IBGE", nome + sufixo, peso=peso,
                                   fonte="IBGE", link="https://www.ibge.gov.br/calendario-indicadores-novoportal.html"))
                break
    return out


MESES_EN = {m: i for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July", "August", "September",
                                         "October", "November", "December"], 1)}


def fomc() -> list[dict]:
    h = _get("https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm").decode("utf-8", "replace")
    out = []
    for m in re.finditer(r"(\d{4}) FOMC Meetings", h):
        ano = int(m.group(1))
        fim = h.find("FOMC Meetings", m.end())
        bloco = h[m.end(): fim if fim > 0 else len(h)]
        for mes, dias in re.findall(r'fomc-meeting__month[^>]*><strong>([A-Za-z/]+)</strong>.*?fomc-meeting__date[^>]*>([^<]+)<', bloco, re.S):
            mes2 = mes.split("/")[-1]
            dd = re.findall(r"\d+", dias)
            if mes2 not in MESES_EN or not dd:
                continue
            sep = "*" in dias
            d2 = date(ano, MESES_EN[mes2], int(dd[-1]))
            dd_, hh = _ny(d2.isoformat(), "14:00")
            out.append(_ev(dd_, hh, "macro", "EUA", "Fed", "FOMC: decisão de juros" + (" + projeções" if sep else ""), peso=2,
                           fonte="Federal Reserve", link="https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"))
    return out


def bea() -> list[dict]:
    txt = _get("https://www.bea.gov/news/schedule/ics/online-calendar-subscription.ics").decode("utf-8", "replace")
    txt = re.sub(r"\r?\n[ \t]", "", txt)                 # desdobra linhas continuadas do .ics
    out = []
    for ev in txt.split("BEGIN:VEVENT")[1:]:
        s = re.search(r"SUMMARY[^:]*:(.+)", ev)
        t = re.search(r"DTSTART[^:]*:(\d{8})T(\d{4})\d{0,2}(Z?)", ev)
        if not s or not t:
            continue
        s = s.group(1).replace("\\,", ",").replace("\\;", ";").strip()
        q = re.search(r"(\d)(?:st|nd|rd|th) Quarter(?: and Year)? (\d{4})", s)
        m = re.search(r"(January|February|March|April|May|June|July|August|September|October|November|December)(?: and \w+)? (\d{4})", s)
        if re.match(r"(GDP|Gross Domestic Product) \(?(Advance|Second|Third|Initial|Updated)", s) or re.match(r"Gross Domestic Product, \d", s):
            fase = re.search(r"(Advance|Second|Third|Initial|Updated)", s)
            fase = {"Advance": "1ª", "Initial": "1ª", "Second": "2ª", "Third": "3ª", "Updated": "3ª"}.get(fase.group(1) if fase else "", "")
            nome = f"PIB dos EUA {q.group(1)}T{q.group(2)[2:]}" + (f" ({fase} leitura)" if fase else "") if q else "PIB dos EUA"
        elif s.startswith("Personal Income and Outlays"):
            nome = "PCE e renda pessoal" + (f" de {['jan','fev','mar','abr','mai','jun','jul','ago','set','out','nov','dez'][MESES_EN[m.group(1)] - 1]}/{m.group(2)[2:]}" if m else "")
        else:
            continue
        hh, mm = t.group(2)[:2], t.group(2)[2:]
        tt = datetime.fromisoformat(f"{t.group(1)[:4]}-{t.group(1)[4:6]}-{t.group(1)[6:]}T{hh}:{mm}")
        tt = tt.replace(tzinfo=ZoneInfo("UTC") if t.group(3) else NY).astimezone(BRT)
        d, h, peso = tt.date().isoformat(), tt.strftime("%H:%M"), 2
        out.append(_ev(d, h, "macro", "EUA", "BEA", nome, peso=peso, fonte="BEA", link="https://www.bea.gov/news/schedule"))
    return out


def bls() -> list[dict]:
    B = json.loads(BLS.read_text(encoding="utf-8"))
    out = []
    for nome, s in B["series"].items():
        for d in s["datas"]:
            dd, hh = _ny(d, s["hora"])
            out.append(_ev(dd, hh, "macro", "EUA", "BLS", nome, peso=2 if nome.startswith(("Payroll", "CPI")) else 1,
                           fonte="BLS", link="https://www.bls.gov/schedule/news_release/"))
    return out


# ------------------------------------------------------------------------------------------------------------- micro
def _cobertura() -> dict[str, str]:
    emp = json.loads((config.RAIZ / "cobertura.json").read_text(encoding="utf-8"))["empresas"]
    c = {tk: v.get("nome") or tk for tk, v in emp.items()}
    c.update({k: v for k, v in ACOMPANHA.items() if k not in c})
    return c


def yahoo(cob: dict[str, str]) -> list[dict]:
    import yfinance as yf
    out = []
    for tk in cob:
        sym = YAHOO.get(tk, f"{tk}.SA")
        if not sym:
            continue
        try:
            i = yf.Ticker(sym).info
        except Exception as e:
            print(f"  yahoo {sym}: {e}", file=sys.stderr)
            continue
        ts = i.get("earningsTimestampStart") or i.get("earningsTimestamp")
        if not ts:
            continue
        t = datetime.fromtimestamp(ts, BRT)
        if t.date() < date.today() - timedelta(days=ANTES):
            continue
        est = bool(i.get("isEarningsDateEstimate", True))
        out.append(_ev(t.date().isoformat(), "" if est else t.strftime("%H:%M"), "micro", "EUA" if sym in ("NU", "XP", "INTR", "V", "MA", "VZ") else "BR",
                       tk, "Resultado do trimestre", status="estimada" if est else "confirmada", peso=2,
                       fonte="Yahoo" + (" (estimativa)" if est else ""), link=f"https://finance.yahoo.com/quote/{sym}/"))
    return out


RX_DOC = re.compile(r"(?i)calend[áa]rio de eventos|teleconfer|webcast|investor day|dia do investidor|apimec|reuni[ãa]o p[úu]blica|"
                    r"conference call|earnings (call|date)|data de divulga|divulga[çc][ãa]o (de|dos) resultado|announce.{0,40}(results|earnings)")
RX_FORA = re.compile(r"(?i)^earnings release|^apresenta[çc][ãa]o|^release de resultado|^demonstra")

PROMPT = """Você extrai EVENTOS CORPORATIVOS FUTUROS de documentos oficiais de empresas (CVM/SEC): data de divulgação de
resultado, teleconferência/webcast de resultado, investor day, reunião pública (APIMEC), assembleia, e as linhas de um
"Calendário de Eventos Corporativos". Leia o material em {MATERIAL} (Read) e escreva {SAIDA} (Write) com este JSON exato:

{{"eventos": [{{"tk": "TICKER", "data": "AAAA-MM-DD", "hora": "HH:MM" ou "", "evento": "texto curto em português",
  "tipo": "resultado"|"teleconferencia"|"investor_day"|"assembleia"|"outro", "link": "link do documento de origem"}}]}}

Regras: só eventos com data em {HOJE} ou depois (o passado não entra). Hora em Brasília (converta ET/NY se o documento der
hora de Nova York; se der as duas, use a de Brasília). Evento curto: "Resultado 4T26", "Teleconferência do 4T26",
"Investor Day 2026", "AGO". Data que o documento não fixa (ex.: "até 31/03") não entra. Não invente nada que não esteja no
documento. Sem evento futuro: {{"eventos": []}}. Responda só "ok" ao terminar."""


def _texto(link: str) -> str:
    sys.path.insert(0, str(config.RAIZ))
    if "sec.gov" in link:
        from fontes import documentos as D
        try:
            return "\n".join(D._sec_texto(link, 60_000))
        except Exception:
            return ""
    import recompra_cobertura as RC
    _, _, _, _, recompra = RC._cim()
    m = re.search(r"NumeroProtocoloEntrega=(\d+)", link)
    if m:   # visualizador do RAD (tempo real) não entrega o PDF; o download direto pelo protocolo entrega
        link = ("https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?Tela=ext&descTipo=IPE&CodigoInstituicao=1"
                f"&numProtocolo={m.group(1)}&numSequencia=0&numVersao=1")
    try:
        return recompra._text_of(link) or ""
    except Exception:
        return ""


def docs(cob: dict[str, str], sem_claude: bool) -> list[dict]:
    """Documentos candidatos dos últimos 45 dias -> Opus -> agenda_docs.json (acumulado por id de documento)."""
    R = json.loads((config.DATA / "documentos_recentes.json").read_text(encoding="utf-8")).get("documentos", [])
    A = json.loads(DOCS.read_text(encoding="utf-8")) if DOCS.exists() else {"docs": {}, "eventos": []}
    novos = [d for d in R if d["id"] not in A["docs"] and d.get("ticker") in cob
             and RX_DOC.search(f"{d.get('titulo') or ''} {d.get('categoria') or ''}") and not RX_FORA.search(d.get("titulo") or "")]
    if novos and not sem_claude:
        partes = [f"# Documentos com possível evento futuro (hoje {date.today():%d/%m/%Y})", ""]
        for d in novos:
            txt = re.sub(r"\n{3,}", "\n\n", _texto(d["link"]))[:8000]
            partes += [f"## {d['ticker']} · {d['data']} · {d.get('categoria') or d.get('form') or ''} · {d['titulo']}",
                       f"link: {d['link']}", "", txt or "(sem texto extraído: use só o título)", ""]
        config.OUTPUT.mkdir(parents=True, exist_ok=True)
        MATERIAL.write_text("\n".join(partes), encoding="utf-8")
        tmp = config.OUTPUT / "agenda_docs_novos.json"
        tmp.unlink(missing_ok=True)
        import leitura_headless as H
        H._chama_claude(PROMPT.format(MATERIAL=MATERIAL, SAIDA=tmp, HOJE=date.today().isoformat()), "agenda/documentos")
        if tmp.exists():
            try:
                ev = json.loads(tmp.read_text(encoding="utf-8")).get("eventos", [])
            except ValueError:
                ev = None
            if ev is not None:
                chave = {(e["tk"], e["data"], e["evento"]) for e in A["eventos"]}
                A["eventos"] += [e for e in ev if (e.get("tk"), e.get("data"), e.get("evento")) not in chave and e.get("data")]
                for d in novos:
                    A["docs"][d["id"]] = date.today().isoformat()
                A["eventos"] = [e for e in A["eventos"] if e["data"] >= (date.today() - timedelta(days=30)).isoformat()]
                DOCS.write_text(json.dumps(A, ensure_ascii=False, indent=1), encoding="utf-8")
    out = []
    for e in A["eventos"]:
        tk = e.get("tk") or ""
        out.append(_ev(e["data"], e.get("hora") or "", "micro", "EUA" if tk in YAHOO else "BR", tk, e["evento"],
                       status="confirmada", peso=2 if e.get("tipo") in ("resultado", "investor_day") else 1,
                       fonte="documento da empresa", link=e.get("link") or ""))
    return out


def ri() -> list[dict]:
    """Eventos lidos nas páginas de eventos dos sites de RI (ri_eventos.py, 2 em 2 horas): fonte primária, "confirmada"."""
    arq = config.DATA / "agenda_ri.json"
    if not arq.exists():
        return []
    out = []
    for e in json.loads(arq.read_text(encoding="utf-8")).get("eventos", []):
        tk = e.get("tk") or ""
        out.append(_ev(e["data"], e.get("hora") or "", "micro", "EUA" if tk in YAHOO else "BR", tk, e["evento"],
                       status="confirmada", peso=2 if e.get("tipo") in ("resultado", "investor_day") else 1,
                       fonte="site de RI", link=e.get("link") or ""))
    return out


def manual() -> list[dict]:
    if not MANUAL.exists():
        return []
    out = []
    for e in json.loads(MANUAL.read_text(encoding="utf-8")).get("eventos", []):
        quem = e.get("quem", "")
        out.append(_ev(e["data"], e.get("hora", ""), e.get("area") or ("micro" if quem.isupper() and len(quem) <= 6 else "macro"),
                       e.get("pais", "BR"), quem, e["evento"], status=e.get("status", "confirmada"), peso=e.get("peso", 2),
                       fonte="manual", link=e.get("link", "")))     # a origem detalhada fica no agenda_manual.json
    return out


# ------------------------------------------------------------------------------------------------------------- junta
def atualiza(sem_claude: bool = False) -> dict:
    hoje = date.today()
    d0, d1 = hoje - timedelta(days=ANTES), hoje + timedelta(days=DEPOIS)
    cob = _cobertura()
    ant = json.loads(SAIDA.read_text(encoding="utf-8")) if SAIDA.exists() else {}
    ev, falhas = [], []
    fontes = [("BCB", bcb), ("IBGE", lambda: ibge(d0, d1)), ("Fed", fomc), ("BEA", bea), ("BLS", bls),
              ("documentos", lambda: docs(cob, sem_claude)), ("RI", ri), ("Yahoo", lambda: yahoo(cob)), ("manual", manual)]
    for nome, fn in fontes:
        try:
            r = fn()
            ev += r
            print(f"  {nome}: {len(r)}")
        except Exception as e:
            falhas.append(f"{nome}: {type(e).__name__}: {str(e)[:120]}")
            print(f"  {nome}: FALHOU {e!r}", file=sys.stderr)
            ev += [x for x in ant.get("eventos", []) if x.get("fonte", "").startswith(nome) or (nome == "Fed" and x["quem"] == "Fed")]
    # resultado estimado (Yahoo) sai quando a empresa já confirmou data de resultado num raio de 45 dias
    conf = [(e["quem"], date.fromisoformat(e["data"])) for e in ev if e["area"] == "micro" and e["status"] == "confirmada"
            and re.search(r"(?i)resultado|teleconfer|earnings", e["evento"])]
    ev = [e for e in ev if not (e["status"] == "estimada" and any(q == e["quem"] and abs((d - date.fromisoformat(e["data"])).days) <= 45 for q, d in conf))]
    ev = [e for e in ev if d0.isoformat() <= e["data"] <= d1.isoformat()]
    # 04/12/2026: o mesmo evento chega por mais de uma fonte (Investor Day do BB: comunicado CVM com hora + site de RI sem
    # hora; Nubank: manual 15:30 + site de RI "1:30 PM" sem fuso). Micro: chave = dia + empresa + tipo do evento, e fica
    # o da fonte mais confiável (manual > documento > site de RI > Yahoo); dentro da mesma fonte, o que tem hora.
    def _cat(e: dict) -> str:
        t = e["evento"].lower()
        if e["area"] != "micro":
            return t
        for c, rx in (("investor", r"investor day|dia do investidor"), ("call", r"teleconfer|webcast|call|reuni[ãa]o (virtual|p[úu]blica)|videoconfer|apresenta"),
                      ("resultado", r"resultado|earnings|results"), ("ago", r"\bag[oe]\b|assembleia|annual meeting|shareholders")):
            if re.search(rx, t):
                return c
        return t
    prio = {"manual": 0, "documento da empresa": 1, "site de RI": 2}
    vistos, uniq = set(), []
    for e in sorted(ev, key=lambda x: (prio.get(x["fonte"], 3 if x["area"] == "micro" else 0), not x["hora"], -x["peso"])):
        k = (e["data"], e["quem"], _cat(e))
        if k not in vistos:
            vistos.add(k)
            uniq.append(e)
    uniq.sort(key=lambda x: (x["data"], x["hora"] or "99", -x["peso"], x["quem"]))
    D = {"atualizado": datetime.now().strftime("%Y-%m-%d %H:%M"), "falhas": falhas, "nomes": cob, "eventos": uniq}
    if [x for x in uniq] != ant.get("eventos") or falhas != ant.get("falhas"):
        SAIDA.write_text(json.dumps(D, ensure_ascii=False, indent=1), encoding="utf-8")
    return D


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    D = atualiza(sem_claude="--sem-claude" in sys.argv)
    print(f"{len(D['eventos'])} eventos; falhas: {D['falhas'] or 'nenhuma'}")
    for e in D["eventos"][:40]:
        print(f"  {e['data']} {e['hora'] or '--:--'} {e['area']:5} {e['quem']:6} {e['evento']} [{e['status']}]")
