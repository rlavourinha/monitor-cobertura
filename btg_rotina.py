"""Rotina agendada do BTG pelo Chrome do usuário (`claude -p --chrome`). Criada em 12/12/2026.

Por quê: desde 11/12/2026 20:00 o portal do BTG devolve "Access Denied" ao navegador sem janela do coletor antigo
(`python btg_relatorios.py`), que lia isso como "sessão expirada". A sessão estava viva. Em vez de disfarçar o navegador
sem janela, a coleta passa a rodar no Chrome dele, logado por ele, como BBA, Bradesco e BofA.

Fluxo:
  1. confere o receptor local (btg_receptor.py, ws://127.0.0.1:8766) e abre o Chrome (perfil Default) se estiver fechado;
  2. o Claude ligado ao Chrome abre o portal numa aba, roda btg_chrome_rotina.js e espera o fim;
  3. a página manda ao receptor o PDF inteiro de cada relatório novo e a lista dos novos;
  4. aqui: texto do PDF (pypdf, igual ao coletor antigo), índice, novos.json, Telegram e espelho (btg_relatorios.modo_registrar).

Depende de: Chrome com a extensão Claude in Chrome conectada e o portal do BTG logado nesse Chrome.
Códigos de saída: 0 ok · 3 portal pediu login · 5 a página não terminou ou deu erro · 6 receptor fora do ar.

    python btg_rotina.py            # roda
    python btg_rotina.py --dry      # só mostra o prompt
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import date, datetime

import config
import btg_relatorios as B

MODELO = "claude-opus-5-5"
RAIZ = config.RAIZ
RECEBIDO = B.DIR / "_recebido"
LISTA = RECEBIDO / "lista.txt"
CHROME = r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"

PROMPT = r"""Tarefa automática (não é um pedido interativo; não faça perguntas). Disparar a coleta de relatórios novos do BTG
no Chrome do usuário. Pasta de trabalho: {raiz}

1. Chame mcp__claude-in-chrome__tabs_context_mcp com createIfEmpty=true. Crie uma aba nova (tabs_create_mcp) e navegue
   nela para https://www.btgpactual.com/research/latest-documents . Espere ~15 s (computer action wait).
2. Se a página pedir usuário e senha (campo de senha visível ou endereço de login): NÃO digite nada, responda só
   "BTG LOGIN" e pare.
3. Leia o arquivo btg_chrome_rotina.js (Read) e execute o conteúdo INTEIRO com mcp__claude-in-chrome__javascript_tool
   (action javascript_exec) nessa aba. Ele dispara a coleta em segundo plano e devolve {{iniciado:true}}.
4. A cada ~20 s (computer action wait, 10 s por vez), rode no javascript_tool:
   JSON.parse(sessionStorage.getItem('btg_status')||'{{}}')
   até vir fim:true (leva de 20 s a 10 min). Se passar de 20 min, responda "BTG TIMEOUT" e pare.
5. Feche a aba que você criou (tabs_close_mcp).
6. Responda numa linha só, conforme o status final:
   - campo erro igual a "LOGIN": responda "BTG LOGIN"
   - campo erro com outro texto: responda "BTG ERRO " seguido do texto do erro
   - sem erro: responda "BTG FIM listados=<listados> novos=<novos> ok=<ok> erros=<erros>"

Regras: não abra relatórios, não clique em links, não mude configurações, não leia nem repita localStorage, tokens
ou cookies. Só as contagens do status.
"""


def _claude_exe() -> str | None:
    from leitura_headless import _claude_exe as f
    return f()


def _receptor_vivo() -> bool:
    try:
        from websockets.sync.client import connect
        with connect("ws://127.0.0.1:8766", origin="https://www.btgpactual.com", open_timeout=5) as ws:
            ws.send(json.dumps({"ping": 1}))
            return ws.recv(timeout=5) == "pong"
    except Exception:
        return False


def _garante_receptor() -> bool:
    if _receptor_vivo():
        return True
    subprocess.run(["schtasks", "/run", "/tn", "Monitor BTG receptor"], capture_output=True, text=True, timeout=30)
    for _ in range(6):
        time.sleep(3)
        if _receptor_vivo():
            print("receptor estava parado: tarefa 'Monitor BTG receptor' iniciada")
            return True
    return False


def _garante_chrome() -> None:
    """A extensão só conecta com o Chrome aberto no perfil Default (13/11/2026). Se estiver fechado, abre e espera."""
    r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq chrome.exe", "/NH"], capture_output=True, text=True, timeout=30)
    if "chrome.exe" in (r.stdout or "").lower():
        return
    try:
        subprocess.Popen([CHROME, "--profile-directory=Default"])
        print("Chrome estava fechado: aberto no perfil Default")
        time.sleep(25)
    except OSError as e:
        print(f"não consegui abrir o Chrome: {e}", file=sys.stderr)


def _login() -> int:
    """Portal pediu login no Chrome dele: registra a queda e avisa uma vez por dia. Nunca digita senha."""
    from fontes import quedas, telegram
    aviso = "o portal pediu login. Entrar em btgpactual.com/research no Chrome"
    print("portal do BTG pediu login no Chrome: entrar em btgpactual.com/research", file=sys.stderr)
    est = B._carrega(B.ESTADO, {})
    hoje = date.today().isoformat()
    if est.get("aviso_sessao") != hoje and telegram.disponivel():
        if quedas.cai("btg", "BTG", aviso, "entrar em btgpactual.com/research no Chrome"):
            est["aviso_sessao"] = hoje
            B._grava(B.ESTADO, est)
    else:
        quedas.registra("btg", "BTG", "entrar em btgpactual.com/research no Chrome")
    return 3


def fecha_passada(inicio: float) -> int:
    """Lê a lista que a página entregou, extrai o texto de cada PDF recebido e registra (índice, Telegram, espelho)."""
    if not LISTA.exists() or LISTA.stat().st_mtime < inicio - 5:
        print("a página não entregou a lista ao receptor", file=sys.stderr)
        return 5
    metas = json.loads(LISTA.read_text(encoding="utf-8"))
    prontos, falhas = [], 0
    for m in metas:
        id_ = int(m["id"])
        pdf = B.PDF / f"{id_}.pdf"
        anexo = B.ANEXOS / f"{id_}.xlsx"
        if not m.get("erro") and anexo.exists() and anexo.stat().st_mtime >= inicio - 5:
            prontos.append({**m, "arquivo": f"anexos/{anexo.name}"})      # planilha: registrada sem texto, fora da leitura
            print(f"  {m.get('d', '')} planilha {(m.get('t') or '')[:60]} -> anexos/{anexo.name}")
            continue
        if m.get("erro") or not pdf.exists() or pdf.stat().st_mtime < inicio - 5:
            falhas += 1                      # fica fora do índice: a próxima rodada tenta de novo
            print(f"  {id_}: sem PDF ({m.get('erro') or 'não chegou ao receptor'})", file=sys.stderr)
            continue
        try:
            txt, n = B.texto_pdf(pdf.read_bytes())
        except Exception as e:
            falhas += 1
            print(f"  {id_}: PDF não abriu ({type(e).__name__}: {str(e)[:100]})", file=sys.stderr)
            continue
        meta = B._meta(m)
        B.TXT.mkdir(parents=True, exist_ok=True)
        (B.TXT / f"{id_}.txt").write_text(f"{meta['empresa']} — {meta['titulo']} ({meta['analista']}, {meta['data']})\n\n{txt}", encoding="utf-8")
        prontos.append({**m, "paginas": n})
        print(f"  {meta['data']} {meta['empresa'][:40]:40} {meta['titulo'][:60]} ({n} p.)")
    arq = RECEBIDO / "metas.json"
    arq.write_text(json.dumps(prontos, ensure_ascii=False), encoding="utf-8")
    B.modo_registrar(str(arq), False, False)
    try:                                       # sessão ok: apaga a queda registrada (fontes/quedas.py)
        from fontes import quedas
        quedas.resolve("btg")
    except Exception:
        pass
    print(f"BTG: {len(metas)} novos na lista, {len(prontos)} registrados, {falhas} sem PDF")
    return 0


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    prompt = PROMPT.format(raiz=RAIZ)
    if "--dry" in sys.argv:
        print(prompt)
        return 0
    exe = _claude_exe()
    if not exe:
        print("claude CLI não encontrado", file=sys.stderr)
        return 1
    if not _garante_receptor():
        print("receptor do BTG fora do ar (tarefa 'Monitor BTG receptor'); sem ele o PDF não chega ao laptop", file=sys.stderr)
        return 6
    _garante_chrome()
    RECEBIDO.mkdir(parents=True, exist_ok=True)
    inicio = time.time()
    cmd = [exe, "-p", "--chrome", "--model", MODELO, "--output-format", "text", "--permission-mode", "acceptEdits",
           "--allowedTools", "Read", "mcp__claude-in-chrome__*", "--max-turns", "120"]
    print(f"{datetime.now():%H:%M:%S} BTG: acionando o Claude no Chrome")
    try:
        r = subprocess.run(cmd, input=prompt, cwd=str(RAIZ), capture_output=True, text=True, encoding="utf-8",
                           timeout=35 * 60)
    except subprocess.TimeoutExpired:
        print("BTG: claude -p passou de 35 min", file=sys.stderr)
        return 4
    saida = (r.stdout or "").strip()
    print(saida[-600:])
    if r.returncode != 0:
        print((r.stderr or "")[-1500:], file=sys.stderr)
        return r.returncode
    if "BTG LOGIN" in saida:
        return _login()
    if "BTG FIM" not in saida:
        return 5
    return fecha_passada(inicio)


if __name__ == "__main__":
    sys.exit(main())
