"""Vigia dos sites de RI da cobertura (04/12/2026): evento novo na página de eventos/calendário da própria empresa
vira alerta no Telegram (sem som) e entra na aba Agenda do celular.

Motivo: o Investor Day do Nubank (08/12/2026) não teve 6-K na SEC, só a página no RI; a agenda, que lia só documentos
CVM/SEC, não o pegava.

Como funciona, igual para todos os sites (sem parser por empresa):
  1. ri_sites.json: ticker -> URL da página de eventos (e "js": true quando a lista é montada por JavaScript).
  2. Baixa a página (requests; Playwright headless se "js" ou se o HTML vier sem texto), tira o texto visível e guarda só
     as linhas com cara de evento (data, mês, "resultado", "teleconferência", "investor day", "earnings", "AGO"...).
     Assim cotação e notícia na página não disparam nada.
  3. Compara com o retrato anterior (data/ri_snap/<TK>.txt). Linha nova -> material -> Opus extrai os eventos FUTUROS
     (data, hora em Brasília, evento) -> data/agenda_ri.json (acumula).
  4. Evento que não estava na agenda -> Telegram sem som + agenda.py (sem Opus) para a aba Agenda.
  1ª passada de um site = retrato de base: extrai os eventos para a agenda, mas não manda alerta.

    python ri_eventos.py               # rodada normal (tarefa "Monitor RI eventos", 2 em 2 horas)
    python ri_eventos.py --so TK,TK    # só esses tickers
    python ri_eventos.py --sem-telegram
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import date, datetime

import requests

import config

SITES = config.RAIZ / "ri_sites.json"
SNAP = config.DATA / "ri_snap"
SAIDA = config.DATA / "agenda_ri.json"
ESTADO = config.DATA / "ri_eventos_estado.json"
MATERIAL = config.OUTPUT / "ri_material.md"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
      "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8"}
MESES = (r"jan|fev|feb|mar|abr|apr|mai|may|jun|jul|ago|aug|set|sep|out|oct|nov|dez|dec|janeiro|fevereiro|março|abril|maio|"
         r"junho|julho|agosto|setembro|outubro|novembro|dezembro|january|february|march|april|june|july|august|september|"
         r"october|november|december|enero|febrero|marzo|mayo|junio|julio|septiembre|octubre|noviembre|diciembre|gennaio|"
         r"febbraio|aprile|maggio|giugno|luglio|settembre|ottobre|dicembre")
RX_EVENTO = re.compile(
    r"(?i)\b\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?\b|\b\d{1,2}\.\d{1,2}\.\d{2,4}\b|\b(?:" + MESES + r")\b\.?\s*\d{1,2}|\d{1,2}\s*(?:de\s+)?(?:" + MESES + r")\b|"
    r"resultado|teleconfer|webcast|confer[êe]ncia|investor day|dia do investidor|apimec|reuni[ãa]o p[úu]blica|assembleia|"
    r"\bAG[OE]\b|earnings|conference call|investor|analyst|shareholder|annual meeting|results|risultati|resultados|junta general")
RX_COTACAO = re.compile(r"[▲▼△▽]|[+-]?\d+[.,]\d+\s*%|\b(?:R\$|US\$|\$)\s*\d|\b(?:volume|cota[çc][ãa]o|last price|price)\b", re.I)
MIN_TEXTO = 400


def _texto_html(html: str) -> str:
    from bs4 import BeautifulSoup
    s = BeautifulSoup(html, "html.parser")
    for t in s(["script", "style", "noscript", "svg", "header", "footer", "nav"]):
        t.decompose()
    return s.get_text("\n")


def _render(url: str) -> str:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(user_agent=UA["User-Agent"], locale="pt-BR")
        try:
            pg.goto(url, wait_until="domcontentloaded", timeout=60000)
            pg.wait_for_timeout(6000)
            return pg.evaluate("() => document.body ? document.body.innerText : ''")
        finally:
            b.close()


MZ_FEED = "https://api.mziq.com/mzevents/events/calendar/{id}/{lang}"


def linhas_mz(mz: str, lang: str = "pt-br") -> list[str]:
    """Sites de RI na plataforma MZ (a maioria dos brasileiros): a lista de eventos vem de um JSON público, com data em
    MM/DD/AAAA (formato americano). Converte para AAAA-MM-DD aqui, para o modelo não ter de adivinhar; só de 30 dias
    para trás em diante (o feed traz anos de histórico)."""
    from datetime import timedelta
    r = requests.get(MZ_FEED.format(id=mz, lang=lang), headers=UA, timeout=45)
    r.raise_for_status()
    corte = (date.today() - timedelta(days=30)).isoformat()
    out = []
    for e in r.json() or []:
        m = re.match(r"(\d{2})/(\d{2})/(\d{4})", e.get("data") or "")
        if not m:
            continue
        d = f"{m.group(3)}-{m.group(1)}-{m.group(2)}"
        if d < corte:
            continue
        h = (e.get("event_starttime") or "").strip()
        out.append(f"{d}{' ' + h if h else ''} · {(e.get('descricao') or '').strip()} [{e.get('type') or ''}]"
                   + (f" · {re.sub(r'<[^>]+>', ' ', e['detalhes']).strip()[:200]}" if e.get("detalhes") else ""))
    return sorted(set(out))


def linhas_evento(url: str, js: bool, mz: str | None = None) -> list[str]:
    if mz:
        return linhas_mz(mz)
    txt = ""
    if not js:
        r = requests.get(url, headers=UA, timeout=45)
        r.raise_for_status()
        txt = _texto_html(r.text)
    if js or len(txt.strip()) < MIN_TEXTO:
        txt = _render(url)
    # cotação no cabeçalho do RI muda a cada minuto: não é evento
    L = [x for x in (re.sub(r"\s+", " ", ln).strip() for ln in txt.splitlines()) if x and not RX_COTACAO.search(x)]
    # linha com data/palavra de evento + a anterior e as duas seguintes: o nome do evento costuma vir na linha de baixo
    # da data (Verizon "12/07/2026" / "UBS Global Media...", Telefónica "17th December 2026" / "Bernstein...")
    manter = set()
    for i, x in enumerate(L):
        if 6 <= len(x) <= 300 and RX_EVENTO.search(x):
            manter.update(range(max(0, i - 1), min(len(L), i + 3)))
    out, vistos = [], set()
    for i in sorted(manter):
        x = L[i]
        if len(x) <= 300 and x not in vistos:
            vistos.add(x)
            out.append(x)
    return out


PROMPT = """Você extrai EVENTOS CORPORATIVOS FUTUROS das páginas de eventos dos sites de RI das empresas (fonte primária:
o site da própria empresa). Leia o material em {MATERIAL} (Read). Para cada empresa há as linhas da página de eventos;
as marcadas com [NOVA] apareceram desde a última leitura. Escreva {SAIDA} (Write) com este JSON exato:

{{"eventos": [{{"tk": "TICKER", "data": "AAAA-MM-DD", "hora": "HH:MM" ou "", "evento": "texto curto em português",
  "tipo": "resultado"|"teleconferencia"|"investor_day"|"assembleia"|"conferencia"|"outro", "link": "URL da página"}}]}}

Regras: só eventos com data em {HOJE} ou depois. Hora sempre em Brasília: converta ET/NY (dez-mar: +2h; mar-nov: +1h),
CET/CEST da Europa (-4h no inverno europeu, -5h no verão) etc.; se a página não der fuso, deixe a hora como está e diga
o fuso no evento. Evento curto: "Resultado 4T26", "Teleconferência do 4T26", "Investor Day 2026", "AGO",
"Conferência <nome do evento>". Data que a página não fixa (só mês, "a definir") não entra. Inclua todos os eventos
futuros da página (não só os [NOVA]). Não invente nada que não esteja nas linhas. Sem evento: {{"eventos": []}}.
Responda só "ok" ao terminar."""


def extrai(blocos: list[str]) -> list[dict] | None:
    config.OUTPUT.mkdir(parents=True, exist_ok=True)
    MATERIAL.write_text(f"# Páginas de eventos dos sites de RI (lidas em {datetime.now():%d/%m/%Y %H:%M})\n\n" + "\n".join(blocos), encoding="utf-8")
    tmp = config.OUTPUT / "ri_eventos_novos.json"
    tmp.unlink(missing_ok=True)
    import leitura_headless as H
    if H._chama_claude(PROMPT.format(MATERIAL=MATERIAL, SAIDA=tmp, HOJE=date.today().isoformat()), "ri/eventos") is None:
        return None
    try:
        return json.loads(tmp.read_text(encoding="utf-8")).get("eventos", [])
    except (OSError, ValueError):
        return None


def _chave(e: dict) -> tuple:
    return (e.get("tk"), e.get("data"), re.sub(r"\W+", "", (e.get("evento") or "").lower())[:30])


def main(so: set | None = None, sem_telegram: bool = False) -> int:
    sites = {k: v for k, v in json.loads(SITES.read_text(encoding="utf-8")).items() if not k.startswith("_")}
    if so:
        sites = {k: v for k, v in sites.items() if k in so or v.get("tk") in so}
    SNAP.mkdir(parents=True, exist_ok=True)
    est = json.loads(ESTADO.read_text(encoding="utf-8")) if ESTADO.exists() else {}
    A = json.loads(SAIDA.read_text(encoding="utf-8")) if SAIDA.exists() else {"eventos": []}
    blocos, mudou, base, falhas, pendente = [], [], [], [], {}
    for tk, s in sites.items():
        url = s["url"]
        try:
            lin = linhas_evento(url, bool(s.get("js")), s.get("mz"))
        except Exception as e:
            falhas.append(f"{tk}: {type(e).__name__} {str(e)[:80]}")
            est.setdefault(tk, {})["falha"] = f"{datetime.now():%Y-%m-%d %H:%M} {type(e).__name__}"
            print(f"  {tk}: FALHOU {e!r}"[:200])
            continue
        arq = SNAP / f"{tk}.txt"
        ant = set(arq.read_text(encoding="utf-8").splitlines()) if arq.exists() else None
        h = hashlib.sha256("\n".join(lin).encode()).hexdigest()
        est[tk] = {"ok": datetime.now().strftime("%Y-%m-%d %H:%M"), "linhas": len(lin), "hash": h}
        if not lin:
            print(f"  {tk}: página sem linha de evento ({url})")
        if ant is not None and set(lin) <= ant:
            arq.write_text("\n".join(lin), encoding="utf-8")
            continue
        novas = [l for l in lin if ant is None or l not in ant]
        print(f"  {tk}: {len(novas)} linha(s) nova(s){' (retrato de base)' if ant is None else ''}")
        (base if ant is None else mudou).append(tk)
        corpo = "\n".join(("[NOVA] " if (ant is not None and l in novas) else "") + l for l in lin[:250])
        blocos.append(f"## {s.get('tk', tk)} · {s.get('nome', '')}\npágina: {url}\n\n{corpo}\n")
        pendente[tk] = "\n".join(lin)                 # retrato novo só é gravado depois que o Opus extraiu
    novos_ev = []
    if blocos:
        ev = extrai(blocos)
        if ev is None:
            # modelo falhou: os retratos ficam como estavam, e a próxima rodada vê as mesmas linhas novas
            print("  modelo falhou; tenta na próxima rodada")
        else:
            antes = {_chave(e) for e in A["eventos"]}
            tickers = {s.get("tk", k) for k, s in sites.items()}
            tk_mudou = {sites[k].get("tk", k) for k in mudou}
            for e in ev:
                if e.get("tk") in tickers and e.get("data") and _chave(e) not in antes:
                    e["visto_em"] = datetime.now().strftime("%Y-%m-%d %H:%M")
                    A["eventos"].append(e)
                    antes.add(_chave(e))
                    if e["tk"] in tk_mudou:
                        novos_ev.append(e)
            A["eventos"] = sorted([e for e in A["eventos"] if e["data"] >= date.today().isoformat()], key=lambda e: (e["data"], e["tk"]))
            for tk, t in pendente.items():
                (SNAP / f"{tk}.txt").write_text(t, encoding="utf-8")
            A["atualizado"] = datetime.now().strftime("%Y-%m-%d %H:%M")
            SAIDA.write_text(json.dumps(A, ensure_ascii=False, indent=1), encoding="utf-8")
            try:
                import agenda
                agenda.atualiza(sem_claude=True)
            except Exception as e:
                print(f"  agenda: {e!r}")
    if novos_ev and not sem_telegram:
        from fontes import telegram
        linhas = [f"<b>{e['tk']}</b> · {e['data'][8:]}/{e['data'][5:7]}{' ' + e['hora'] if e.get('hora') else ''} · "
                  f"{e['evento']}" for e in novos_ev]
        telegram.enviar("📅 <b>Evento novo no site de RI</b>\n" + "\n".join(linhas) + "\n<i>Já na aba Agenda do celular.</i>")
    est["_ultima"] = {"hora": datetime.now().strftime("%Y-%m-%d %H:%M"), "falhas": falhas, "mudou": mudou, "base": base,
                      "novos": len(novos_ev)}
    ESTADO.write_text(json.dumps(est, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(sites)} sites; mudaram {mudou or '-'}; base {base or '-'}; eventos novos {len(novos_ev)}; falhas {len(falhas)}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    a = sys.argv[1:]
    so = set(a[a.index("--so") + 1].split(",")) if "--so" in a else None
    sys.exit(main(so, sem_telegram="--sem-telegram" in a))
