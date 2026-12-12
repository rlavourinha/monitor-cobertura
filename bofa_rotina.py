"""Rotina agendada do BofA (Mercury): aciona o Claude ligado ao Chrome do usuário (`claude -p --chrome`), que lê a
lista de relatórios novos numa aba LOGADA de markets.ml.com e entrega ao bofa_relatorios.py --clip. Criado 11/12/2026.

Depende de: Chrome aberto com a extensão Claude in Chrome conectada e o Mercury logado nesse Chrome.
Se cair no login, registra a queda (fontes.quedas -> saúde das rotinas avisa) e para; nunca digita senha.

    python bofa_rotina.py            # roda
    python bofa_rotina.py --dry      # só mostra o prompt
"""
from __future__ import annotations

import subprocess
import sys
from datetime import datetime

import config

MODELO = "claude-opus-5-5"
RAIZ = config.RAIZ

PROMPT = r"""Tarefa automática (não é um pedido interativo; não faça perguntas). Coletar a lista de relatórios novos do BofA
no Chrome do usuário e entregar ao script local. Pasta de trabalho: {raiz}

1. Chame mcp__claude-in-chrome__tabs_context_mcp com createIfEmpty=true. Use a aba do grupo (ou crie uma com
   tabs_create_mcp) e navegue para https://markets.ml.com/home . Espere ~8 s.
2. Se o título da página tiver "Login" (ou a página pedir usuário/senha): NÃO digite nada. Rode no terminal
   `python -c "from fontes import quedas; quedas.registra('bofa','BofA','entrar no Mercury (markets.ml.com) no Chrome')"`,
   responda só "BOFA LOGIN" e pare.
3. Leia o arquivo bofa_chrome_lista.js (Read) e execute o conteúdo INTEIRO com mcp__claude-in-chrome__javascript_tool
   (action javascript_exec) nessa aba. Ele dispara a coleta em segundo plano e devolve {{iniciado:true}}.
4. A cada ~30 s (use computer action wait, 10 s por vez), rode no javascript_tool:
   JSON.parse(sessionStorage.getItem('bofa_status')||'{{}}')
   até vir fim:true (leva de 3 a 15 min). Se passar de 25 min, responda "BOFA TIMEOUT" e pare.
5. Dê um computer left_click num ponto neutro da página (coordenada (100, 650)) para dar foco, leia
   bofa_chrome_copia.js e execute o conteúdo inteiro no javascript_tool. Ele copia a lista e devolve só contagens.
6. Rode no terminal: python bofa_relatorios.py --clip
7. Responda numa linha só: a última linha impressa pelo script.

Regras: os links de PDF têm token pessoal. Nunca leia, imprima ou repita o conteúdo de sessionStorage 'bofa_lista'
nem da área de transferência; só as contagens que os scripts devolvem. Não abra relatórios, não clique em links,
não mude configurações. Feche a aba que você criou ao terminar.
"""


def _claude_exe() -> str | None:
    from leitura_headless import _claude_exe as f
    return f()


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
    cmd = [exe, "-p", "--chrome", "--model", MODELO, "--output-format", "text", "--permission-mode", "acceptEdits",
           "--allowedTools", "Read", "mcp__claude-in-chrome__*",
           "Bash(python bofa_relatorios.py --clip)", "Bash(python -c *quedas.registra*)",
           "--max-turns", "120"]
    print(f"{datetime.now():%H:%M:%S} BofA: acionando o Claude no Chrome")
    try:
        r = subprocess.run(cmd, input=prompt, cwd=str(RAIZ), capture_output=True, text=True, encoding="utf-8",
                           timeout=40 * 60)
    except subprocess.TimeoutExpired:
        print("BofA: claude -p passou de 40 min", file=sys.stderr)
        return 4
    saida = (r.stdout or "").strip()
    print(saida[-2000:])
    if r.returncode != 0:
        print((r.stderr or "")[-1500:], file=sys.stderr)
        return r.returncode
    if "BOFA LOGIN" in saida:
        return 3
    if "BOFA TIMEOUT" in saida or "BofA:" not in saida:
        return 5
    try:                                   # 12/12/2026: a queda registrada no login nunca era apagada quando a casa voltava
        from fontes import quedas
        quedas.resolve("bofa")
    except Exception as e:
        print(f"queda do BofA não apagada: {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
