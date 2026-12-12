"""Quadro "Rotinas" da aba Notícias do celular: cada jornal e cada casa de sell-side com OK / ATENÇÃO / INTERVIR.

Pedido de 30/11/2026: "deixar o nome do jornal e sell-side e o 'ok' ou não pro funcionamento da rotina. Preciso saber
quando intervir." Vai DENTRO do conteúdo cifrado (pesquisa_cifrada.py), porque diz em que portais ele tem login; fora da
cifra só sai o número de itens para intervir (selo do botão da aba).

Regras (dias úteis; fim de semana só jornais e leitura dos jornais):
- Jornais: state/coleta.json da rotina ResumoJornais (07:30). Jornal com 0 matérias na última coleta = INTERVIR
  (paywall: entrar no site no Chrome); coleta que não é de hoje depois das 08:15 = INTERVIR (rotina não rodou).
- Casas com tarefa do Windows (BTG, JPM, MS, GS, UBS, Santander, BofA): resultado e hora da última execução. rc 3 = o coletor
  declarou sessão vencida; antes de intervir vale rodar de novo sozinho (lição de 30/11, ver sessao-vencida). Sem rodar há
  mais de N horas em dia útil = INTERVIR.
- Itaú BBA e Bradesco BBI (rotinas do Claude no Chrome): batimento data/<casa>/ultima_execucao.txt contra os horários
  previstos (mesma regra do saude_rotinas.py) e sessão do portal do Itaú BBA.
- "Nada novo" há 2 dias úteis numa casa local que publica todo dia (BTG, BBA, BBI) = ATENÇÃO (lição do BBI, 25-27/11).
- Leituras (digest): arquivo da edição em btg-research/leituras depois do horário previsto.
- Outras (CLI do Claude, GitHub, vigia, documentos CVM): último resultado do saude_rotinas.py (hora em hora) e do alerta.
"""
from __future__ import annotations

import html
import json
import subprocess
from datetime import date, datetime, time, timedelta

import config
import saude_rotinas as S

BTGR = config.RAIZ.parent / "btg-research"
JORNAIS = config.RAIZ.parent / "jornais-resumo-diario"
OK, ATENCAO, INTERVIR = "ok", "atenção", "intervir"
# tarefa do Windows -> (casa no índice, horas máximas sem rodar em dia útil)
CASAS_TAREFA = {"Monitor BTG relatorios": ("BTG Pactual", 14), "Monitor JPM relatorios": ("JPMorgan", 12),
                "Monitor MS relatorios": ("Morgan Stanley", 12), "Monitor GS relatorios": ("Goldman Sachs", 12),
                "Monitor UBS relatorios": ("UBS", 12), "Monitor Santander relatorios": ("Santander", 12),
                "Monitor BofA relatorios": ("BofA", 15)}   # 11/12/2026: BofA Mercury via Chrome, 08:30 e 18:30
# (edição, nome, previsto até, só dia útil, marcador do fim da rodada no data/leitura_headless.log)
# 30/11/2026: a leitura da manhã (jornais + sell-side) passou a rodar também sábado e domingo; a da noite segue só em dia útil.
# 30/11/2026 (2): jornais saem de madrugada (coleta 05:05, edição 05:25); complemento das 08:48 é opcional, não entra aqui.
LEITURAS = [("manha", "Digest sell-side · manhã", time(9, 30), False, "MANHÃ fim"), ("noite", "Digest sell-side · noite", time(19, 45), True, "DIA fim"),
            ("jornais", "Resumo dos jornais (madrugada)", time(6, 15), False, "JORNAIS fim")]


def _dia_util(d: date) -> bool:
    return d.weekday() < 5


def _dias_uteis_atras(d: date, n: int) -> date:
    while n:
        d -= timedelta(days=1)
        if _dia_util(d):
            n -= 1
    return d


def _tarefas() -> dict:
    ps = ("Get-ScheduledTask | Where-Object {$_.TaskName -like 'Monitor*' -or $_.TaskName -eq 'ResumoJornais'} | ForEach-Object { $i = $_ | Get-ScheduledTaskInfo; "
          "[pscustomobject]@{n=$_.TaskName; s=[string]$_.State; r=$i.LastTaskResult; t=$i.LastRunTime.ToString('yyyy-MM-dd HH:mm')} } | ConvertTo-Json")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=60)
        L = json.loads(r.stdout or "[]")
        return {x["n"]: x for x in (L if isinstance(L, list) else [L])}
    except Exception:
        return {}


def _indice(rel: str) -> list[dict]:
    try:
        d = json.loads((BTGR / rel).read_text(encoding="utf-8"))
        return [r for r in (d.values() if isinstance(d, dict) else d) if isinstance(r, dict)]
    except Exception:
        return []


def _hhmm(s: str | None) -> str:
    """'2026-11-30 08:35' -> 'hoje 08:35' / '27/11 18:50'."""
    if not s:
        return "nunca"
    s = str(s)[:16]
    return ("hoje " + s[11:16]) if s[:10] == date.today().isoformat() else f"{s[8:10]}/{s[5:7]} {s[11:16]}"


def jornais(agora: datetime) -> list[tuple]:
    out = []
    arq = JORNAIS / "state" / "coleta.json"
    try:
        itens = json.loads(arq.read_text(encoding="utf-8"))
        quando = datetime.fromtimestamp(arq.stat().st_mtime)
    except Exception:
        return [("Jornais", "rotina ResumoJornais", INTERVIR, "não achei a coleta (state/coleta.json)")]
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("jornais_cfg", JORNAIS / "config.py")
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        fontes = [(f["nome"], f.get("paywall", False)) for f in getattr(m, "JORNAIS", []) if isinstance(f, dict)]
    except Exception:
        fontes = []
    if not fontes:
        fontes = sorted({(x.get("jornal"), False) for x in itens if x.get("jornal")})
    cont: dict[str, int] = {}
    for x in itens:
        cont[x.get("jornal")] = cont.get(x.get("jornal"), 0) + 1
    velha = quando.date() < agora.date() and agora.time() > time(5, 45)      # coleta ResumoJornais às 05:05 (era 07:30)
    for nome, pay in fontes:
        n = cont.get(nome, 0)
        if velha:
            st, det = INTERVIR, f"a rotina não rodou hoje (última coleta {_hhmm(quando.isoformat(' '))})"
        elif n == 0:
            st, det = INTERVIR, ("0 matérias: entrar no site no Chrome (paywall)" if pay else "0 matérias: site fora do ar ou mudou")
        else:
            st, det = OK, f"{n} matérias · {_hhmm(quando.isoformat(' '))}"
        out.append(("Jornais", nome, st, det))
    return out


def sell_side(agora: datetime, T: dict) -> list[tuple]:
    out = []
    util = _dia_util(agora.date())
    hoje = agora.date().isoformat()
    corte2 = _dias_uteis_atras(agora.date(), 2).isoformat()
    glob = _indice("globais/indice.json")
    btg = _indice("indice.json")
    for tarefa, (casa, horas) in CASAS_TAREFA.items():
        x = T.get(tarefa)
        regs = btg if casa == "BTG Pactual" else [r for r in glob if r.get("casa") == casa]
        n_hoje = sum(1 for r in regs if str(r.get("data")) == hoje)
        if not x:
            out.append(("Sell-side", casa, INTERVIR, f"tarefa '{tarefa}' não existe"))
            continue
        try:
            t = datetime.strptime(x["t"], "%Y-%m-%d %H:%M")
        except Exception:
            t = None
        rc = x.get("r")
        if casa == "BofA":                     # rodada manual também conta: o coletor grava a hora em bofa_estado.json
            try:
                ue = json.loads((BTGR / "globais" / "bofa_estado.json").read_text(encoding="utf-8")).get("ultima_execucao")
                tu = datetime.strptime(ue, "%Y-%m-%d %H:%M")
                if t is None or tu > t:
                    t, rc, x = tu, 0 if rc in (267011, None) else rc, dict(x, t=ue)
            except Exception:
                pass
        det = f"rodou {_hhmm(x.get('t'))} · {n_hoje} relatório{'s' if n_hoje != 1 else ''} hoje"
        if x.get("s") == "Disabled":
            st, det = INTERVIR, "tarefa desativada"
        elif rc == 3:
            st, det = INTERVIR, f"coletor disse sessão vencida ({_hhmm(x.get('t'))}); rode de novo sozinho antes de entrar no portal"
        elif rc == 5 and casa == "BofA":
            st, det = INTERVIR, f"coleta no Chrome não terminou ({_hhmm(x.get('t'))}): Chrome fechado ou extensão desconectada?"
        elif rc not in (0, 267009, 267011):
            st, det = INTERVIR, f"terminou com erro {rc} ({_hhmm(x.get('t'))})"
        elif util and t and agora - t > timedelta(hours=horas) and agora.time() > time(9, 30):
            st, det = INTERVIR, f"não roda desde {_hhmm(x.get('t'))}"
        elif casa == "BTG Pactual" and util and agora.time() > time(11) and not any(str(r.get("data")) >= corte2 for r in regs):
            st, det = ATENCAO, f"nada novo há 2 dias úteis (rodou {_hhmm(x.get('t'))}); conferir a lista crua"
        else:
            st = OK
        out.append(("Sell-side", casa, st, det))

    # Itaú BBA e Bradesco BBI: batimento + sessão (regra do saude_rotinas)
    sessao = {}
    try:
        sessao = json.loads((config.DATA / "bba" / "sessao.json").read_text(encoding="utf-8"))
    except Exception:
        pass
    for chave, (nome, horarios) in S.COLETAS.items():
        casa = "Itaú BBA" if chave == "bba" else "Bradesco BBI"
        regs = _indice("bba/indice.json" if chave == "bba" else "bradesco/indice.json")
        n_hoje = sum(1 for r in regs if str(r.get("data")) == hoje)
        ult = S._ler(config.DATA / chave / "ultima_execucao.txt")
        try:
            ult_dt = datetime.strptime(ult, "%Y-%m-%d %H:%M") if ult else None
        except ValueError:
            ult_dt = None
        prev = S._ultimo_previsto(agora, horarios)
        det = f"rodou {_hhmm(ult)} · {n_hoje} relatório{'s' if n_hoje != 1 else ''} hoje"
        if chave == "bba" and sessao.get("estado") == "login":
            st, det = INTERVIR, f"sessão do portal caiu ({_hhmm(sessao.get('hora'))}): entrar no Chrome e clicar em Continuar"
        elif prev and (ult_dt is None or ult_dt < prev - timedelta(minutes=10)):
            st, det = INTERVIR, f"a coleta das {prev:%H:%M} de {prev:%d/%m} não rodou (última {_hhmm(ult)}): app do Claude fechado?"
        elif util and agora.time() > time(11) and not any(str(r.get("data")) >= corte2 for r in regs):
            st, det = ATENCAO, f"nada novo há 2 dias úteis (rodou {_hhmm(ult)}); conferir a lista crua"
        else:
            st = OK
        out.append(("Sell-side", casa, st, det))
    ordem = ["BTG Pactual", "Itaú BBA", "Bradesco BBI", "JPMorgan", "Morgan Stanley", "Goldman Sachs", "UBS", "Santander", "BofA"]
    return sorted(out, key=lambda r: ordem.index(r[1]) if r[1] in ordem else 99)


def leituras(agora: datetime) -> list[tuple]:
    out = []
    hoje = agora.date().isoformat()
    try:
        log = [l for l in (config.DATA / "leitura_headless.log").read_text(encoding="utf-8").splitlines() if l.startswith(hoje)]
    except OSError:
        log = []
    for ed, nome, hora, so_util, marca in LEITURAS:
        if so_util and not _dia_util(agora.date()):
            continue
        arq = BTGR / "leituras" / f"{hoje}-{ed}.json"
        fim = [l for l in log if marca in l]
        if arq.exists() and datetime.fromtimestamp(arq.stat().st_mtime).date() == agora.date():
            out.append(("Leituras", nome, OK, f"saiu {datetime.fromtimestamp(arq.stat().st_mtime):%H:%M}"))
        elif fim and ed != "jornais" and "nada novo" in fim[-1]:
            out.append(("Leituras", nome, OK, f"rodou {fim[-1][11:16]} · nenhum relatório novo"))
        elif agora.time() > hora:
            out.append(("Leituras", nome, INTERVIR, f"não saiu (previsto até {hora:%H:%M}): login do Claude CLI ou tarefa parada?"))
        else:
            out.append(("Leituras", nome, OK, f"ainda não é hora (até {hora:%H:%M})"))
    return out


def outras(agora: datetime, casas: list[tuple] = ()) -> list[tuple]:
    out = []
    try:
        E = json.loads((config.DATA / "documentos_alerta_estado.json").read_text(encoding="utf-8"))
        t = datetime.fromisoformat(E.get("ultima"))
        rad = E.get("rad") or {}
        if agora - t > timedelta(minutes=35):
            out.append(("Outras", "Documentos CVM/SEC", INTERVIR, f"alerta não roda desde {_hhmm(E.get('ultima'))}"))
        elif rad.get("empresas") and not rad.get("ok"):
            out.append(("Outras", "Documentos CVM/SEC", INTERVIR, "o RAD da CVM não respondeu na última rodada"))
        else:
            out.append(("Outras", "Documentos CVM/SEC", OK, f"de 10 em 10 min · RAD respondeu {rad.get('ok', 0)}/{rad.get('empresas', 0)}"))
    except Exception:
        out.append(("Outras", "Documentos CVM/SEC", ATENCAO, "sem estado do alerta"))
    try:
        U = json.loads((config.DATA / "saude_ultima.json").read_text(encoding="utf-8"))
        t = datetime.fromisoformat(U["hora"])
        # 12/12/2026: o problema do verificador só sai daqui se a casa já está marcada na linha própria (antes saía sempre,
        # e sumia do quadro quando a linha própria não conseguia ler o estado).
        ruins = {l[1] for l in casas if l[2] != OK}
        def _repetido(p: str) -> bool:
            for casa in ruins:
                tarefa = next((t for t, (c, _) in CASAS_TAREFA.items() if c == casa), None)
                if p.startswith(casa.split()[0]) or (tarefa and p.startswith(f"tarefa '{tarefa}'")):
                    return True
            return False
        probs = [p for p in U.get("problemas", []) if not _repetido(p)]
        if agora - t > timedelta(hours=2, minutes=30) and time(8, 30) < agora.time() < time(23, 50):
            out.append(("Outras", "Vigia das rotinas", INTERVIR, f"não roda desde {_hhmm(U['hora'])}"))
        for p in probs:
            out.append(("Outras", p.split(":")[0][:40], INTERVIR, p))
        if not probs:
            out.append(("Outras", "CLI do Claude, GitHub, vigia, cartas", OK, "conferidos de hora em hora"))
    except Exception:
        out.append(("Outras", "Vigia das rotinas", ATENCAO, "ainda sem resultado (roda de hora em hora)"))
    return out


def quadro(agora: datetime | None = None) -> tuple[str, int, int]:
    """(html, nº intervir, nº atenção). O html usa só tags simples; o texto é escapado."""
    agora = agora or datetime.now()
    T = _tarefas()
    ss = sell_side(agora, T)
    linhas = ss + leituras(agora) + jornais(agora) + outras(agora, ss)
    n_i = sum(1 for l in linhas if l[2] == INTERVIR)
    n_a = sum(1 for l in linhas if l[2] == ATENCAO)
    resumo = ("Tudo funcionando." if not (n_i or n_a) else
              f"{n_i} para intervir" + (f" · {n_a} para olhar" if n_a else "") + ".")
    partes, grupo = [], None
    for g, nome, st, det in linhas:
        if g != grupo:
            if grupo is not None:
                partes.append("</ul>")
            partes.append(f'<h3 class="sub">{html.escape(g)}</h3><ul class="rot">')
            grupo = g
        cls = {OK: "ok", ATENCAO: "at", INTERVIR: "iv"}[st]
        partes.append(f'<li><span class="pill {cls}">{st.upper() if st != OK else "OK"}</span>'
                      f'<div><b>{html.escape(nome)}</b><small>{html.escape(det)}</small></div></li>')
    partes.append("</ul>")
    # {{CONFERIDO}} é trocado pela hora depois do hash (pesquisa_cifrada): só a hora mudar não recifra nem publica
    cab = f'<p class="rres {"iv" if n_i else "at" if n_a else "ok"}">{resumo} <small>conferido {{{{CONFERIDO}}}}</small></p>'
    return ('<details class="ned rotinas"' + (" open" if n_i or n_a else "") + f'><summary>Rotinas<small>{resumo}</small></summary>{cab}{"".join(partes)}</details>',
            n_i, n_a)


if __name__ == "__main__":
    import re
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    h, ni, na = quadro()
    print(f"intervir {ni} · atenção {na}")
    print(re.sub(r"<[^>]+>", " ", h.replace("</li>", "\n")).replace("  ", " "))
