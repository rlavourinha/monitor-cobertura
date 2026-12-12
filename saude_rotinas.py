"""Vigia das rotinas: avisa no Telegram quando uma coleta NÃO RODOU (não só quando falha).

Motivo (22/10/2026): as coletas do Itaú BBA e do Bradesco eram agendamentos de uma sessão do Claude, venceram em 20/10
sem aviso, nada rodou em 21/10 e a sessão do portal do Itaú BBA caiu por inatividade. Cada coleta avisava quando falhava,
mas ninguém avisava quando uma coleta simplesmente não acontecia.

Checa (tarefa do Windows "Monitor saude das rotinas", de hora em hora das 06:35 às 23:35, todo dia):
- quedas de sessão dos portais (fontes/quedas.py): o aviso TOCA (urgente) entre 06:30 e 22:00; o que caiu de madrugada
  toca na rodada das 06:35, antes de ele sair de casa (01/12/2026);
- Itaú BBA e Bradesco: batimento data/<casa>/ultima_execucao.txt (gravado no passo --conhecidos de toda coleta) contra
  os horários previstos em dias úteis;
- sessão do portal do Itaú BBA: data/bba/sessao.json (gravado pela visita de manutenção a cada 3-4 h);
- tarefas do Windows (BTG, checagem de preços, cartas, vigia): última execução e resultado;
- vigia de preços no pregão: última linha de data/vigia.log;
- GitHub Actions: última coleta agendada com sucesso;
- login do Claude Code CLI (12/11/2026: venceu em 05/11 e as leituras ficaram uma semana sem rodar): deslogado ou a
  CLI_AVISO_DIAS do vencimento.
Cada problema é avisado uma vez a cada 6 h (data/saude_estado.json). `python saude_rotinas.py --teste` só imprime.
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import date, datetime, time, timedelta

import config

ESTADO = config.DATA / "saude_estado.json"
REPETE_H = 6
# coletas pelo Chrome: horários previstos (dias úteis) e tolerância para o atraso do agendador
# Itaú BBA: desde 23/10 a coleta roda dentro da visita de sessão (a cada 3 h, uma aba só); o batimento só é gravado
# quando a sessão está ok, e a sessão caída já é avisada pelo sessao.json
# 01/12/2026: grade nova do sell-side (agendar_sellside.ps1 + tarefas do Claude), todo dia; o horário é o do cron + jitter (~7-8 min)
COLETAS = {"bba": ("Itaú BBA", [time(6, 20), time(8, 20), time(9, 20), time(13, 20), time(16, 20), time(20, 20), time(22, 20)]),
           "bradesco": ("Bradesco", [time(6, 10), time(8, 10), time(9, 10), time(20, 10)])}
TOLERANCIA = timedelta(minutes=75)
GRADE_DESDE = datetime(2026, 12, 1, 21, 30)   # grade nova entrou às ~21h30 de 01/12: horário previsto antes disso não conta
# tarefas do Windows: nome -> horas máximas desde a última execução (todo dia) (None = só olha o resultado)
TAREFAS = {"Monitor BTG relatorios": 14, "Monitor JPM relatorios": 14, "Monitor MS relatorios": 14, "Monitor GS relatorios": 14,
           "Monitor UBS relatorios": 14, "Monitor Santander relatorios": 14, "Monitor BofA relatorios": 26,
           "Monitor checagem de precos": 30, "Monitor cartas de gestao": 30}
SO_DIA_UTIL = {"Monitor checagem de precos", "Monitor BofA relatorios"}   # agendar_checagem.ps1: segunda a sexta
CLI_AVISO_DIAS = 3     # avisa quando faltar isso (ou menos) para o login do Claude Code CLI vencer


def _ultimo_previsto(agora: datetime, horarios: list[time]) -> datetime | None:
    """Último horário previsto que já deveria ter rodado (com tolerância), voltando até 4 dias (todo dia desde 01/12/2026)."""
    for k in range(0, 5):
        d = (agora - timedelta(days=k)).date()
        for h in sorted(horarios, reverse=True):
            t = datetime.combine(d, h)
            if t + TOLERANCIA <= agora:
                return t
    return None


def _ler(p, padrao=None):
    try:
        return p.read_text(encoding="utf-8").strip()
    except Exception:
        return padrao


def checa_coletas(agora: datetime) -> list[str]:
    out = []
    s = _ler(config.DATA / "bba" / "sessao.json")
    bba_caiu = bool(s) and '"login"' in s
    for casa, (nome, horarios) in COLETAS.items():
        prev = _ultimo_previsto(agora, horarios)
        if not prev or prev < GRADE_DESDE or (casa == "bba" and bba_caiu):    # sessão caída já vira aviso próprio abaixo
            continue
        ult = _ler(config.DATA / casa / "ultima_execucao.txt")
        try:
            ult_dt = datetime.strptime(ult, "%Y-%m-%d %H:%M") if ult else None
        except ValueError:
            ult_dt = None
        if ult_dt is None or ult_dt < prev - timedelta(minutes=10):
            out.append(f"{nome}: a coleta das {prev:%H:%M} de {prev:%d/%m} não rodou (última: {ult or 'nunca'}). "
                       f"Agendamento parado ou app fechado.")
    s = _ler(config.DATA / "bba" / "sessao.json")
    if s:
        try:
            S = json.loads(s)
            if S.get("estado") == "login":
                pass                                   # 01/12/2026: a queda do BBA vem de fontes/quedas.py (checa_quedas)
            elif S.get("hora") and datetime.strptime(S["hora"], "%Y-%m-%d %H:%M") < agora - timedelta(hours=9):
                out.append(f"Itaú BBA: a visita de manutenção da sessão não roda desde {S['hora']}.")
        except Exception:
            pass
    return out


def checa_quedas(agora: datetime) -> tuple[list[str], set[str]]:
    """Sessões de portal caídas (fontes/quedas.py). Devolve as linhas e as que o coletor JÁ avisou com som (não repetir
    agora); a que chegou de madrugada sem som entra como nova e toca na 1ª rodada depois das 06:30."""
    from fontes import quedas
    out, ja = [], set()
    for casa, q in sorted(quedas.abertas().items()):
        d = q.get("desde", "")
        linha = f"{q.get('rotulo', casa)}: sessão caída desde {d[8:10]}/{d[5:7]} {d[11:16]}. {q.get('comando', '')}".strip()
        out.append(linha)
        if q.get("som"):
            ja.add(linha)
    return out, ja


def _cauda_log(nome: str, n: int = 2) -> str:
    """03/12/2026: as tarefas rodam por Claude/_rotinas/rodar.py, que grava a saída em rotinas-logs/<nome>/<dia>.log.
    Devolve as últimas linhas da última execução (ou diz que ela não terminou = morta pelo limite de tempo)."""
    import re
    from pathlib import Path
    pasta = Path(r"D:\rlavourinha\rotinas-logs") / (re.sub(r"[^\w\- ]", "_", nome).strip() or "tarefa")
    try:
        arq = max(pasta.glob("*.log"))
        linhas = arq.read_text(encoding="utf-8", errors="replace").splitlines()
        ini = max(i for i, l in enumerate(linhas) if "=== início" in l)
        bloco = linhas[ini + 1:]
        fim = bloco[-1] if bloco and "=== fim" in bloco[-1] else None
        corpo = [l[9:].strip() for l in bloco if "=== " not in l and l[9:].strip()]
        txt = " | ".join(c[:160] for c in corpo[-n:]) or "(sem saída)"
        if not fim:
            txt += " | (execução sem fim no log: morta pelo limite de tempo?)"
        import html
        return f" Log: {html.escape(txt)}"
    except Exception:
        return ""


def checa_tarefas(agora: datetime) -> list[str]:
    out = []
    ps = ("Get-ScheduledTask | Where-Object {$_.TaskName -like 'Monitor*'} | ForEach-Object { $i = $_ | Get-ScheduledTaskInfo; "
          "[pscustomobject]@{n=$_.TaskName; s=[string]$_.State; r=$i.LastTaskResult; t=$i.LastRunTime.ToString('yyyy-MM-dd HH:mm')} } | ConvertTo-Json")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=60)
        L = json.loads(r.stdout or "[]")
        L = L if isinstance(L, list) else [L]
    except Exception as e:
        return [f"saúde: não consegui ler as tarefas do Windows ({e})"]
    por = {x["n"]: x for x in L}
    for nome, horas in TAREFAS.items():
        x = por.get(nome)
        if not x:
            out.append(f"tarefa do Windows '{nome}' não existe mais.")
            continue
        if x.get("s") == "Disabled":
            out.append(f"tarefa do Windows '{nome}' está desativada.")
            continue
        if x.get("r") not in (0, 267009, 267011):           # 267009 = rodando agora; 267011 = ainda não rodou
            out.append(f"tarefa '{nome}' terminou com erro {x.get('r')} em {x.get('t')}.{_cauda_log(nome)}")
        try:
            t = datetime.strptime(x["t"], "%Y-%m-%d %H:%M")
            if nome == "Monitor BofA relatorios":      # 11/12/2026: rodada manual também conta (o coletor grava a hora)
                try:
                    ue = json.loads((config.RAIZ.parent / "btg-research" / "globais" / "bofa_estado.json").read_text(encoding="utf-8"))
                    t = max(t, datetime.strptime(ue["ultima_execucao"], "%Y-%m-%d %H:%M"))
                except Exception:
                    pass
            # 06/12/2026: a checagem de preços só roda em dia útil; sábado e domingo no meio não contam (era falso alarme todo fim de semana)
            fds = sum(1 for k in range((agora.date() - t.date()).days) if (t.date() + timedelta(days=k + 1)).weekday() >= 5)
            folga = timedelta(hours=24 * fds) if nome in SO_DIA_UTIL else timedelta(0)
            if horas and agora - t > timedelta(hours=horas) + folga and agora.time() > time(9, 30):   # todo dia desde 01/12/2026
                out.append(f"tarefa '{nome}' não roda desde {t:%d/%m %H:%M}.")
        except Exception:
            pass
    # 11/12/2026: tarefa fora da lista acima (agenda, lá fora, RI, MT5, leituras, vigia...) que terminava com erro não
    # aparecia em lugar nenhum. Sem a hora na frase: várias rodam de 5 em 5 min e a frase tem de ser estável (aviso a cada 6 h).
    for nome, x in sorted(por.items()):
        if nome in TAREFAS or not nome.startswith("Monitor ") or x.get("s") == "Disabled":
            continue
        if x.get("r") == 267014:              # 12/12/2026: a diária das 07:05 era morta aos 8 min e a recompra das globais nunca rodou
            out.append(f"tarefa '{nome}' foi encerrada pelo Windows antes de terminar (limite de tempo da tarefa).")
        elif x.get("r") not in (0, 267009, 267011):
            out.append(f"tarefa '{nome}' terminou com erro {x.get('r')} na última execução (log em rotinas-logs).")
    return out


def checa_vigia(agora: datetime) -> list[str]:
    fim = (datetime.combine(agora.date(), config.fecha_pregao(agora.date())) + timedelta(minutes=30)).time()
    if agora.weekday() >= 5 or not (time(10, 30) <= agora.time() <= fim):
        return []
    import re
    # 11/12/2026: só linha que começa com data. O erro do git tem várias linhas; a última do arquivo era um pedaço dele,
    # a data não lia e esta checagem devolvia "sem problema" justamente quando o envio falhava.
    linhas = [l for l in (_ler(config.DATA / "vigia.log", "") or "").splitlines() if re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d ", l)]
    if not linhas:
        return ["vigia de preços: sem log."]
    out = []
    t = datetime.strptime(linhas[-1][:16], "%Y-%m-%d %H:%M")
    if not (t.date() == agora.date() and agora - t <= timedelta(minutes=25)):
        # feriado na B3: o vigia escreve "sem pregão" e não publica; não é falha
        out.append(f"vigia de preços: última publicação {linhas[-1][:16]} (pregão aberto). MT5 fechado ou tarefa parada?")
    # 11/12/2026: de 10:26 a 12:55 foram 24 envios recusados seguidos e nada avisou: a linha "push rc=1" renovava a hora
    # do log. Três falhas seguidas (15 min) viram problema; a frase leva a hora da 1ª falha para ficar estável.
    hoje = f"{agora:%Y-%m-%d}"
    falhas = []
    for l in reversed([l for l in linhas if l.startswith(hoje) and any(k in l for k in (" push rc=", " commit falhou", " add falhou"))]):
        if " push rc=0" in l:
            break
        falhas.append(l)
    if len(falhas) >= 3:
        out.append(f"vigia de preços: o envio para o site falha desde {falhas[-1][11:16]} ({falhas[0][17:110].strip()}). "
                   f"O celular não recebe preço novo.")
    return out


def checa_github(agora: datetime) -> list[str]:
    import urllib.request                      # repositório público: API sem login (o gh da tarefa do Windows não tem token)
    def runs(filtro: str) -> list[dict]:
        req = urllib.request.Request("https://api.github.com/repos/rlavourinha/monitor-cobertura/actions/runs?" + filtro,
                                     headers={"User-Agent": "saude-rotinas", "Accept": "application/vnd.github+json"})
        return json.loads(urllib.request.urlopen(req, timeout=60).read()).get("workflow_runs", [])

    def hora(x: dict, campo: str = "created_at") -> datetime:
        return datetime.fromisoformat(x[campo].replace("Z", "+00:00")).astimezone().replace(tzinfo=None)

    try:
        # 11/12/2026: consulta por tipo. Com o push do vigia de 5 em 5 min, as 50 últimas execuções cobriam só ~4 h e a
        # coleta agendada podia sair da janela (falso "nenhuma coleta").
        ag = sorted(runs("event=schedule&status=success&per_page=3") + runs("event=workflow_dispatch&status=success&per_page=3"),
                    key=lambda x: x["created_at"], reverse=True)
        P = runs("event=push&per_page=40")
    except Exception as e:
        return [f"GitHub: não consegui consultar as execuções ({e})"]
    out = []
    if not ag:
        out.append("GitHub: nenhuma coleta agendada com sucesso.")
    else:
        ult = hora(ag[0])
        # 07/12/2026: o cron do GitHub só roda em dia útil; sábado e domingo no meio não contam (tocava toda segunda cedo)
        fds = sum(1 for k in range((agora.date() - ult.date()).days + 1) if (ult.date() + timedelta(days=k)).weekday() >= 5)
        if agora - ult > timedelta(hours=16 + 24 * fds):
            out.append(f"GitHub: a última coleta agendada com sucesso foi em {ult:%d/%m %H:%M}.")
    # 11/12/2026: build disparado por push que quebra (ex.: erro no build.py) deixava o site na versão anterior sem aviso.
    # "cancelled" não conta: o push seguinte cancela o build em andamento de propósito.
    feitos = [x for x in P if x.get("status") == "completed" and x.get("conclusion") in ("success", "failure", "timed_out", "startup_failure")]
    if feitos and feitos[0]["conclusion"] != "success":
        x = feitos[0]
        out.append(f"GitHub: o build do site falhou ({x['conclusion']}) no envio de {hora(x):%d/%m %H:%M} "
                   f"(commit {x.get('head_sha', '')[:7]}). O site está na versão anterior.")
    # ponta a ponta: no pregão o vigia envia de 5 em 5 min; 1 h sem nenhum build com sucesso = site parado, seja qual for a causa
    fim = (datetime.combine(agora.date(), config.fecha_pregao(agora.date())) + timedelta(minutes=30)).time()
    if agora.weekday() < 5 and time(11, 15) <= agora.time() <= fim:
        oks = [x for x in P + ag if x.get("conclusion") == "success"]
        ult_ok = max((hora(x, "updated_at") for x in oks), default=None)
        if ult_ok is None or agora - ult_ok > timedelta(hours=1):
            out.append("Site: nenhum build com sucesso desde " + (f"{ult_ok:%d/%m %H:%M}" if ult_ok else "antes da janela consultada")
                       + " (pregão aberto). O celular e a web estão parados.")
    return out


def checa_publicacao(agora: datetime) -> list[str]:
    """07/12/2026: o alerta de documentos rodava OK de 10 em 10 min mas não publicava (sobra de rebase no .git); o site do
    celular ficou parado de sábado 18:45 a segunda 09:11 sem aviso. Agora: sem publicação bem-sucedida há 1 h = problema."""
    try:
        E = json.loads((config.DATA / "documentos_alerta_estado.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    # 07/12/2026: a recompra diária quebrou dentro da rodada das 07:05 de 30/11 a 07/12 sem ninguém ver (erro só no estado)
    if str(E.get("recompra", "")).startswith("erro"):
        out.append(f"Aba Recompra: a atualização das 07:05 falhou ({str(E['recompra'])[:100]}).")
    # 11/12/2026: as outras etapas (notícias cifradas, lucro por casa, recompra das globais, NTN-B...) também só gravavam
    # "erro: ..." no estado e ninguém lia.
    for k, v in sorted(E.items()):
        if k != "recompra" and isinstance(v, str) and v.startswith("erro"):
            out.append(f"Alerta de documentos: a etapa '{k}' falhou ({v[:100]}).")
    if E.get("sec_falhas", 0) >= 3:
        out.append("Documentos SEC: a SEC não respondeu em 3 rodadas seguidas; 8-K/6-K podem estar passando sem alerta.")
    ok = E.get("publicar_ok")
    if not ok or agora - datetime.fromisoformat(ok) <= timedelta(hours=1):
        return out
    return out + [f"Publicação do celular: o alerta de documentos não publica desde {datetime.fromisoformat(ok):%d/%m %H:%M} "
            f"({str(E.get('publicar', ''))[:90]})."]


def checa_yahoo(agora: datetime) -> list[str]:
    """12/12/2026: quando o Yahoo falha para um papel, a Cobertura segue com o dado do cache sem dizer a idade.
    Mais de 3 dias parado = problema (o cache é refeito a cada 30 min, inclusive no fim de semana)."""
    try:
        C = json.loads((config.DATA / "cobertura_yahoo.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    velhos = []
    for s, e in sorted(C.items()):
        try:
            t = datetime.fromisoformat(e.get("t"))
        except (TypeError, ValueError, AttributeError):
            continue
        if agora - t > timedelta(days=3):
            velhos.append(f"{s} (desde {t:%d/%m})")
    return [f"Cobertura: o Yahoo não atualiza {', '.join(velhos)}; preço e retorno desses papéis estão parados."] if velhos else []


def checa_fotos(agora: datetime) -> list[str]:
    """12/12/2026: a foto semanal de rating/alvo (Itaú BBA e Bradesco, tarefa agendada do Claude, segunda ~07:30) não tem
    tarefa do Windows nem log. Foto com mais de 10 dias = a tarefa parou e a tabela de ratings dessas casas está envelhecendo."""
    esp = config.RAIZ.parent / "btg-research"
    out = []
    fs = sorted((esp / "bba" / "empresas").glob("*.json"))
    if fs and (agora.date() - datetime.strptime(fs[-1].stem, "%Y-%m-%d").date()).days > 10:
        out.append(f"Itaú BBA: a foto de rating/alvo e modelos não roda desde {fs[-1].stem[8:]}/{fs[-1].stem[5:7]} (tarefa semanal do Claude).")
    try:
        H = json.loads((esp / "bradesco" / "ratings_historico.json").read_text(encoding="utf-8"))
        visto = max(l.get("visto", "") for ls in H.values() for l in ls)
    except (OSError, ValueError):
        visto = ""
    if visto and (agora.date() - datetime.strptime(visto, "%Y-%m-%d").date()).days > 10:
        out.append(f"Bradesco: a foto de rating/alvo não roda desde {visto[8:]}/{visto[5:7]} (tarefa semanal do Claude).")
    return out


def checa_cli(agora: datetime) -> list[str]:
    """Login do Claude Code CLI (leituras headless e resumo das cartas dependem dele; o login vence a cada ~28 dias)."""
    import shutil
    from pathlib import Path
    # o executável nativo vem primeiro: só ele devolve loginExpiresAt
    cands = [Path.home() / ".local" / "bin" / "claude.exe", shutil.which("claude"), Path.home() / ".local" / "claude-cli" / "claude.cmd"]
    exe = next((str(c) for c in cands if c and Path(c).exists()), None)
    if not exe:
        return ["Claude CLI: executável não encontrado (leituras e resumos das cartas não rodam)."]
    try:
        r = subprocess.run([exe, "auth", "status"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
        S = json.loads(r.stdout or "{}")
    except Exception as e:
        return [f"Claude CLI: não consegui ler o status do login ({str(e)[:80]})"]
    if not S.get("loggedIn"):
        return ["Claude CLI deslogado: leituras e resumos das cartas não rodam. Rode `claude auth login` no terminal."]
    venc = S.get("loginExpiresAt")
    if venc:
        try:
            v = datetime.fromisoformat(venc.replace("Z", "+00:00")).astimezone().replace(tzinfo=None)
            if v - agora <= timedelta(days=CLI_AVISO_DIAS):
                return [f"Claude CLI: o login vence em {v:%d/%m %H:%M}. Rode `claude auth login` antes disso para as leituras não pararem."]
        except ValueError:
            pass
    return []


def main() -> int:
    agora = datetime.now()
    qd, qd_ja = checa_quedas(agora)
    probs = qd + checa_coletas(agora) + checa_tarefas(agora) + checa_vigia(agora) + checa_github(agora) + checa_publicacao(agora) + checa_yahoo(agora) + checa_cli(agora) + checa_fotos(agora)
    E = json.loads(_ler(ESTADO, "{}") or "{}")
    E_antes = dict(E)
    for p in qd_ja:                            # o coletor já tocou: conta como avisado agora (repete só depois de REPETE_H)
        E.setdefault(p, agora.isoformat(timespec="minutes"))
    novos = [p for p in probs if not E.get(p) or datetime.fromisoformat(E[p]) < agora - timedelta(hours=REPETE_H)]
    E = {p: (agora.isoformat(timespec="minutes") if p in novos else E.get(p)) for p in probs}   # problema resolvido sai do estado
    ESTADO.write_text(json.dumps(E, ensure_ascii=False, indent=1), encoding="utf-8")
    # 30/11/2026: resultado da rodada para o quadro "Rotinas" da aba Notícias do celular (status_rotinas.py)
    (config.DATA / "saude_ultima.json").write_text(json.dumps({"hora": agora.isoformat(timespec="minutes"), "problemas": probs},
                                                              ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{agora:%Y-%m-%d %H:%M} saúde: {len(probs)} problema(s), {len(novos)} novo(s)")
    for p in probs:
        print("  -", p)
    if novos and "--teste" not in sys.argv:
        from fontes import telegram
        # 01/12/2026: aviso de queda/rotina parada TOCA (urgente), mas só entre 06:30 e 22:00 (telegram.HORA_SOM)
        ok = telegram.enviar("⚠️ <b>Rotinas do screening</b>\n" + "\n".join(f"• {p}" for p in novos), urgente=True)
        if not ok:
            # 11/12/2026: o Telegram recusou (a rede desta máquina às vezes derruba a conexão) e o problema ficava marcado
            # como avisado por 6 h. Agora volta ao que era antes e a rodada seguinte tenta de novo.
            for p in novos:
                if E_antes.get(p):
                    E[p] = E_antes[p]
                else:
                    E.pop(p, None)
            ESTADO.write_text(json.dumps(E, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"  telegram falhou ({telegram.ultimo_erro[:80]}): {len(novos)} aviso(s) ficam para a próxima rodada", file=sys.stderr)
        if ok and not telegram.pode_tocar():
            # saiu sem som (noite): fica "avisado" só até as 06:30, quando a rodada das 06:35 repete com som
            acorda = datetime.combine(agora.date() + timedelta(days=agora.hour >= 12), time(6, 30))
            for p in novos:
                E[p] = (acorda - timedelta(hours=REPETE_H)).isoformat(timespec="minutes")
            ESTADO.write_text(json.dumps(E, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
