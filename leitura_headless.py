#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Leituras automáticas via Claude Code CLI headless (modelo Opus 5.5 desde 17/11/2026), para rodar como
Tarefa Agendada do Windows (ver agendar_leituras.ps1) no lugar dos crons de sessão.

Modos (um por rotina):
    python leitura_headless.py --jornais # jornais da madrugada (05:25, depois da coleta ResumoJornais das 05:05)
    python leitura_headless.py --madrugada # só sell-side, edição madrugada (06:40, depois da coleta 05:35-06:33)
    python leitura_headless.py --manha   # complemento dos jornais (se houver novidade) + sell-side (08:48)
    python leitura_headless.py --pre      # só sell-side, pré-abertura (09:50), só se houver relatório da cobertura
    python leitura_headless.py --dia      # só sell-side, edição noite (ex-cron 4 19)
    python leitura_headless.py --extra    # edição extra dos jornais em dia de evento (ex-cron 33 12)
    python leitura_headless.py --ajustes  # 23:50: sell-side que as coletas refeitas trouxeram depois da leitura da noite
    python leitura_headless.py --catchup "UBS"  # catch-up de UMA casa cuja coleta falhou e voltou (fontes/catchup.py dispara)

Opções: --sem-telegram (não manda nada), --sem-claude (pula o modelo; só testa o pipe de coleta).

Divisão de trabalho: este script roda os passos de SCRIPT (coleta/montar e envio) importando
`leitura` como módulo; o MODELO é chamado só para o trabalho cognitivo — ler o material e ESCREVER
o digest JSON. Por isso o claude roda com --allowedTools restrito a Read/Write/Glob/Grep (não roda
shell, não baixa nada, não commita). Coleta e envio ficam com o Python, que valida o JSON antes de mandar.

Log: data/leitura_headless.log (hora, modelo, tamanho do digest, resultado do envio).
Em falha, manda uma linha pelo bot padrão (fontes.telegram.enviar).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
sys.path.insert(0, str(RAIZ))

import config  # noqa: E402
import leitura  # noqa: E402
from fontes import telegram, escopo  # noqa: E402

# regra do Rafael (17/11/2026): relatório se analisa com o Opus, a partir do PDF baixado (era claude-sonnet-5)
MODELO = "claude-opus-5-5"
LOG = config.DATA / "leitura_headless.log"
JORNAIS_DIR = RAIZ.parent / "jornais-resumo-diario"

# ---------------------------------------------------------------------------- prompts
# Adaptados dos crons de sessão: o modelo só LÊ o material e ESCREVE o digest JSON.
# Nada de shell/coleta/envio aqui (isso é do wrapper Python).

_REGRAS_GRAFICO = (
    'grafico: "fiscal" | "inflacao" | "juros" | "cambio" | "fluxo" | "volume" | "ibov" | '
    '"credito" | "atividade" | "emprego" | "commodities" | {"tipo":"setor","setor":"<setor do Ibov>"} | '
    '{"tipo":"papel","ticker":"RDOR3"} | {"tipo":"papeis","tickers":[...]} | null'
)

PROMPT_JORNAIS = """Tarefa automática (não é um pedido interativo; não faça perguntas). Você vai gerar o digest dos JORNAIS do dia.
NÃO rode comandos de shell, NÃO baixe nada, NÃO commite: só use Read para ler e Write para gravar o arquivo abaixo.

1. Leia o arquivo INTEIRO: {MATERIAL}
   (todas as matérias, texto integral; se for grande, leia em partes com offset/limit no Read).
2. Escreva (Write) o arquivo: {DIGEST}
   com este JSON exato: {{"data": "AAAA-MM-DD", "edicao": "{EDICAO}", "cabecalho": "<{CAB}>", "blocos": [{{"titulo", "texto", "grafico", "ids"}}], "fora": [ids]}}

Regras:
- SEM teto de itens (dias com mais ou menos conteúdo faz parte). Blocos por assunto com substância
  (eleição/política, fiscal e juros, atividade, câmbio/fluxo, petróleo/commodities, internacional, tecnologia, e EMPRESAS SÓ DA
  COBERTURA e dos setores dela). Cobertura: {COBERTURA}. Setores dela: saúde, bancos/financeiro, seguros, telecom, meios de
  pagamento, aluguel de carros, academias. Notícia de outra empresa ou setor só entra se mexer com o mercado inteiro; o resto vai em
  "fora". Fontes primárias (Tesouro, Anbima, B3) entram pelo dado, com o número.
- Mesma notícia em vários jornais = um só bloco citando todos os ids (dedupe). Matérias em inglês, traduzidas.
- Cada texto em HTML simples do Telegram (<b>, <i>; nada de & < > soltos), com <b>O que dizem.</b> (fatos, números, datas,
  divergências entre jornais), <b>Dado primário.</b> quando houver gráfico e <b>Nossa leitura.</b> (o que muda para o book
  e para as teses da cobertura; contrarian quando o consenso dos jornais for unânime).
- Colunas e editoriais ENTRAM, num bloco próprio {{"titulo": "Colunas e editoriais do dia", "opiniao": true, ...}}: para cada
  coluna, <b>Colunista</b> (jornal): argumento em 1-3 linhas + <i>Viés:</i> linha editorial/posição do autor e o que é fato versus inferência.
- "ids" = índices [n] do material; toda matéria com substância deve estar em algum bloco (o que ficar de fora será listado como "vista, não entrou").
  "fora" = ids de cultura, esporte, lazer, novela, variedades, eventos institucionais.
- {GRAFICO} — use quando o dado primário ilustra o bloco.
{EXTRA}
Ao terminar de gravar o arquivo, responda apenas "ok"."""

PROMPT_SELLSIDE = """Tarefa automática (não é um pedido interativo; não faça perguntas). Você vai gerar o digest do SELL-SIDE.
NÃO rode comandos de shell, NÃO baixe nada, NÃO commite: só use Read para ler e Write para gravar o arquivo abaixo.

1. Leia o arquivo INTEIRO: {MATERIAL}
2. Escreva (Write) o arquivo: {DIGEST}
   com este JSON exato: {{"data": "AAAA-MM-DD", "edicao": "{EDICAO}", "cabecalho": "<um parágrafo>", "blocos": [{{"titulo", "texto", "grafico", "ids"}}]}}

Regras:
- {NBLOCOS} blocos, NESTA ORDEM: (1) empresas da cobertura, um bloco por empresa com notícia; (2) setores da cobertura
  (saúde, bancos/financeiro, seguros, telecom, meios de pagamento, aluguel de carros, academias); (3) macro e estratégia do Brasil
  (fiscal, juros, inflação, atividade/emprego, crédito, câmbio/fluxo). Cobertura: {COBERTURA}.
- ESCOPO (pedido de 27/11/2026): relatório de outra empresa ou setor (construção, utilities, petróleo, mineração, varejo, agro...)
  NÃO vira bloco, mesmo que esteja no material; a seção "fora do escopo" é só para conferência.
- "ids" = ids dos relatórios usados no bloco, exatamente como aparecem no material (id=...); todo relatório com substância deve aparecer em algum bloco.
- Cada texto em HTML simples do Telegram (<b>, <i>), até ~900 caracteres, com três partes: <i>O que dizem.</i> (as casas, números e
  divergências entre eles), <i>Dado primário.</i> (o número da nossa série) e <i>Nossa leitura.</i> (conclusão própria, contrarian quando o
  dado não sustenta a casa; o que muda para as teses da cobertura).
- {GRAFICO}
- LatAm ex-Brasil e renda fixa ficam fora.
- BLOCO EUA (pedido de 12/12/2026): se o material trouxer a seção "## eua" (macro e estratégia dos Estados Unidos e global:
  US Weekly Prospects, The J.P. Morgan View, Global Equity Strategy, Flows & Liquidity, US Equity Strategy, US Economics
  Weekly, Federal Reserve Monitor, Sunday Start), faça com ela UM bloco só, o ÚLTIMO, além dos blocos acima (não conta no
  limite), com o título "EUA · macro e estratégia", "grafico": null e até ~1500 caracteres: <i>O que dizem.</i> por casa e
  relatório (atividade, inflação, Fed e juros, ações: lucro, múltiplo, posicionamento e fluxo; números e onde as casas
  divergem) e <i>Nossa leitura.</i> (o que muda para o Brasil via juro, dólar e fluxo, e para V, MA e VZ quando o relatório
  tratar delas). Leia cada relatório dessa seção INTEIRO pelo arquivo de "[íntegra: ...]". Nada dessa seção vai para os
  blocos do Brasil, e sem a seção não há bloco EUA.
- DIÁRIOS E SEMANAIS (marcados [DIÁRIO/SEMANAL]: Morning Bytes/Checkup, Fast Lane, Don't Miz, Daily Roadmap, Talking Points,
  Weekly Brief...) ENTRAM (pedido de 02/12/2026): tire deles só o que trata de empresa da cobertura, setor dela ou macro Brasil e
  junte ao bloco da empresa/setor/macro correspondente, citando a casa e o nome do diário; nunca um bloco "diário" e nunca o resto do diário.
- DOCUMENTO COMPLETO: cada relatório do material traz uma linha "[texto: ...]". Só conclua a partir de "PDF completo" ou de
  "PÁGINA INTEIRA DO PORTAL" (relatório que a casa publica sem PDF: o texto da página é o documento todo). Quando a linha
  disser "cortado", o material traz logo abaixo "[íntegra: <arquivo>]": leia esse arquivo INTEIRO com Read (em partes com offset/limit
  se for grande) antes de escrever sobre o relatório; todo relatório dentro do escopo é lido por inteiro, não só o trecho do material.
  Se a linha disser "SÓ RESUMO DO PORTAL" ou "SÓ TEXTO DA PÁGINA", escreva isso junto do nome da casa no bloco (ex.: "Itaú BBA
  (só resumo)"), use o item apenas para o que ele afirma e não diga o que a casa deixou de escrever nem apoie a "Nossa leitura" nele.
- DATA E HORA (12/12/2026): cada relatório traz "pub. DD/MM HH:MM", a publicação no horário de Brasília (salvo quando disser
  "hora do portal"). Use para separar o que saiu antes e depois de um evento e diga a data quando o relatório for de dia
  anterior; onde vier "sem hora", não atribua horário.
Ao terminar de gravar o arquivo, responda apenas "ok"."""


def _prompt_jornais(digest: Path, edicao: str, extra: str = "") -> str:
    cab = ("2-4 linhas: o evento e o que mudou desde a manhã" if edicao == "evento"
           else "2-3 linhas: o que saiu depois da edição das 05h" if edicao == "complemento"
           else "2-3 linhas: o que saiu desde a manhã" if edicao == "tarde"
           else "4-6 linhas: o dia em um parágrafo")
    return PROMPT_JORNAIS.format(MATERIAL=leitura.JORNAIS_MD, DIGEST=digest, EDICAO=edicao,
                                 CAB=cab, GRAFICO=_REGRAS_GRAFICO, EXTRA=extra, COBERTURA=escopo.lista_texto())


def _prompt_sellside(digest: Path, edicao: str, nblocos: str, casa: str | None = None) -> str:
    p = PROMPT_SELLSIDE.format(MATERIAL=leitura.MATERIAL_MD, DIGEST=digest, EDICAO=edicao,
                               NBLOCOS=nblocos, GRAFICO=_REGRAS_GRAFICO, COBERTURA=escopo.lista_texto())
    if casa:
        p = p.replace('Ao terminar de gravar o arquivo, responda apenas "ok".',
                      f'- CATCH-UP: a coleta do {casa} falhou e voltou; o material traz SÓ os relatórios do {casa} que a leitura regular '
                      f'não leu. O cabeçalho diz em uma linha que é o catch-up do {casa} e o que ele traz de mais importante; '
                      f'"O que dizem" é o {casa} (compare com outras casas só se souber pelo dado, sem inventar).\n'
                      'Ao terminar de gravar o arquivo, responda apenas "ok".')
    return p


# ---------------------------------------------------------------------------- infra
def _log(msg: str) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    linha = f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(linha + "\n")
    print(linha)


_SILENCIO = False  # setado por --sem-telegram: não manda nada (nem alertas)


def _alerta(linha: str) -> None:
    """Uma linha pelo bot padrão (Monitor) quando algo falha."""
    if _SILENCIO:
        _log(f"alerta (silenciado): {linha}")
        return
    try:
        telegram.enviar(f"<b>Leitura headless</b> ⚠️ {linha}")
    except Exception as e:  # nunca deixar o alerta derrubar o script
        _log(f"alerta falhou: {e}")


def _claude_exe() -> str | None:
    """Resolve o executável do CLI (o shim npm nem sempre está no PATH da Tarefa Agendada)."""
    for cand in ("claude", "claude.cmd"):
        p = shutil.which(cand)
        if p:
            return p
    # o Python da Microsoft Store não enxerga a pasta npm do AppData (virtualização MSIX): cópia do CLI fora do AppData primeiro
    cands = [Path.home() / ".local" / "claude-cli" / "claude.cmd", Path.home() / ".local" / "bin" / "claude.exe"]
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        cands += [Path(appdata) / "npm" / nome for nome in ("claude.cmd", "claude.exe", "claude")]
    for p in cands:
        if p.exists():
            return str(p)
    return None


def _chama_claude(prompt: str, rotulo: str, sem_claude: bool = False) -> Path | None:
    """Roda `claude -p` com o prompt (via stdin), restrito a Read/Write/Glob/Grep. Devolve None em falha."""
    if sem_claude:
        _log(f"[{rotulo}] --sem-claude: pulando o modelo")
        return None
    exe = _claude_exe()
    if not exe:
        _log(f"[{rotulo}] CLI 'claude' não encontrado no PATH nem em %APPDATA%\\npm")
        _alerta(f"{rotulo}: CLI claude não encontrado")
        return None
    t0 = time.time()
    cmd = [exe, "-p", "--model", MODELO, "--output-format", "text",
           "--permission-mode", "acceptEdits",
           "--allowedTools", "Read", "Write", "Glob", "Grep",
           "--add-dir", str(RAIZ.parent / "btg-research"),  # íntegras do BTG ficam fora do monitor-investimentos
           "--max-turns", "150"]  # 17/11/2026: lê a íntegra de cada relatório cortado no material (um Read por arquivo)
    try:
        r = subprocess.run(cmd, input=prompt, cwd=str(RAIZ), capture_output=True,
                           text=True, encoding="utf-8", timeout=3600)  # Opus + íntegras: mais folga (era 2700)
    except subprocess.TimeoutExpired:
        _log(f"[{rotulo}] claude TIMEOUT (3600s)")
        return None
    dt = time.time() - t0
    saida = (r.stdout or "").strip()
    if "Not logged in" in saida or "Please run /login" in saida:
        _log(f"[{rotulo}] claude NÃO LOGADO — rode `claude` uma vez e autentique")
        _alerta(f"{rotulo}: CLI não logado (rode `claude` e /login)")
        return None
    if r.returncode != 0:
        _log(f"[{rotulo}] claude rc={r.returncode} em {dt:.0f}s · stderr={(r.stderr or '')[:300]}")
        return None
    _log(f"[{rotulo}] claude ok em {dt:.0f}s · modelo={MODELO} · resposta={saida[:80]!r}")
    return RAIZ  # marcador de sucesso; o arquivo é validado por quem chamou


def _valida_digest(arq: Path, t0: float, rotulo: str) -> dict | None:
    """Garante que o digest foi (re)escrito agora e tem a estrutura mínima."""
    if not arq.exists():
        _log(f"[{rotulo}] digest não foi escrito: {arq}")
        return None
    if arq.stat().st_mtime < t0 - 2:
        _log(f"[{rotulo}] digest é antigo (não foi reescrito nesta rodada): {arq}")
        return None
    try:
        d = json.loads(arq.read_text(encoding="utf-8"))
    except Exception as e:
        _log(f"[{rotulo}] digest não é JSON válido: {e}")
        return None
    blocos = d.get("blocos")
    if not isinstance(blocos, list) or not blocos:
        _log(f"[{rotulo}] digest sem 'blocos'")
        return None
    for b in blocos:
        if not (b.get("titulo") and b.get("texto")):
            _log(f"[{rotulo}] bloco sem titulo/texto")
            return None
    _log(f"[{rotulo}] digest ok · {len(blocos)} blocos · {arq.stat().st_size} bytes")
    return d


# ---------------------------------------------------------------------------- partes
def parte_jornais(edicao: str, novos: bool, extra_prompt: str, sem_claude: bool, sem_telegram: bool) -> str:
    r = leitura.montar_jornais(novos=novos)
    col, n = r.get("coleta"), r.get("n", 0)
    hoje = datetime.now().strftime("%Y-%m-%d")
    if not novos:  # manhã: a coleta das 06:00 tem que ser de hoje
        col_data = (col or "")[:10]
        if col_data != hoje or n == 0:
            return f"Jornais: coleta de hoje não rodou (última {col})"
    if n == 0:
        return f"Jornais ({edicao}): nada novo"
    t0 = time.time()
    digest = config.OUTPUT / "jornais_digest.json"
    if _chama_claude(_prompt_jornais(digest, edicao, extra_prompt), f"jornais/{edicao}", sem_claude) is None and not sem_claude:
        _alerta(f"jornais/{edicao}: digest não gerado pelo modelo")
        return f"Jornais ({edicao}): modelo falhou"
    if _valida_digest(digest, t0, f"jornais/{edicao}") is None:
        _alerta(f"jornais/{edicao}: digest inválido")
        return f"Jornais ({edicao}): digest inválido"
    env = leitura.enviar_jornais(str(digest), sem_telegram=sem_telegram)
    _log(f"[jornais/{edicao}] enviar: {json.dumps(env, ensure_ascii=False)}")
    if env.get("falhas"):
        _alerta(f"jornais/{edicao}: {env['falhas']} falha(s) no envio")
    return f"Jornais ({edicao}): {n} matérias, {env.get('blocos')} blocos, push {env.get('push')}"


def parte_sellside(edicao: str, nblocos: str, sem_claude: bool, sem_telegram: bool, min_escopo: int = 0,
                   casa: str | None = None) -> str:
    # bloco EUA só nas edições da manhã (12/12/2026); fora delas os relatórios ficam à espera
    r = leitura.montar(casa=casa, eua=edicao in ("madrugada", "manhã") and not casa)
    n = r.get("n", 0)
    if n == 0:
        return "Sell-side: nada novo"
    if n - r.get("fora", 0) < min_escopo:      # pré-abertura: só sai com relatório da cobertura (o resto fica para a noite)
        return f"Sell-side ({edicao}): {n} novo(s), nenhum da cobertura; sem edição"
    t0 = time.time()
    digest = config.OUTPUT / "leitura_digest.json"
    if _chama_claude(_prompt_sellside(digest, edicao, nblocos, casa), f"sellside/{edicao}", sem_claude) is None and not sem_claude:
        _alerta(f"sellside/{edicao}: digest não gerado pelo modelo")
        return f"Sell-side ({edicao}): modelo falhou"
    if _valida_digest(digest, t0, f"sellside/{edicao}") is None:
        _alerta(f"sellside/{edicao}: digest inválido")
        return f"Sell-side ({edicao}): digest inválido"
    env = leitura.enviar(str(digest), sem_telegram=sem_telegram, catchup=casa)
    _log(f"[sellside/{edicao}] enviar: {json.dumps(env, ensure_ascii=False)}")
    if env.get("falhas"):
        _alerta(f"sellside/{edicao}: {env['falhas']} falha(s) no envio")
    return f"Sell-side ({edicao}): {n} relatórios, {env.get('blocos')} blocos, push {env.get('push')}"


# ---------------------------------------------------------------------------- rotinas
def _tenta(fn, rotulo: str) -> str:
    """Roda uma parte isolando exceção: loga, alerta e segue (uma parte que quebra não derruba a outra)."""
    try:
        return fn()
    except Exception as e:
        import traceback
        _log(f"[{rotulo}] EXCEÇÃO: {e}\n{traceback.format_exc()}")
        _alerta(f"{rotulo}: {type(e).__name__}")
        return f"{rotulo}: erro ({type(e).__name__})"


COMPLEMENTO_MIN = 6   # complemento dos jornais às 08:48 só com pelo menos isso de matérias novas desde a edição das 05h


def jornais(sem_claude: bool, sem_telegram: bool) -> None:
    """Edição dos jornais da madrugada (30/11/2026: as edições do Valor, Globo e Estadão saem ~04-05h; a coleta ResumoJornais
    roda às 05:05 e esta às 05:25). O sell-side continua às 08:48 (casas publicam depois e os coletores rodam 08:15-08:40)."""
    _log("=== JORNAIS ===")
    a = _tenta(lambda: parte_jornais("manhã", novos=False, extra_prompt="", sem_claude=sem_claude, sem_telegram=sem_telegram), "jornais/manhã")
    _log(f"JORNAIS fim · {a}")


def _coleta_jornais() -> bool:
    run_daily = JORNAIS_DIR / "run_daily.py"
    if not run_daily.exists():
        return False
    try:
        cr = subprocess.run([sys.executable, "run_daily.py"], cwd=str(JORNAIS_DIR),
                            capture_output=True, text=True, encoding="utf-8", timeout=2700)
        _log(f"run_daily rc={cr.returncode}")
        return cr.returncode == 0
    except subprocess.TimeoutExpired:
        _log("run_daily TIMEOUT")
        return False


def complemento_jornais(sem_claude: bool, sem_telegram: bool) -> str:
    """08:48: coleta de novo e, se houver matérias novas suficientes desde a edição das 05h, manda só elas."""
    hoje = datetime.now().strftime("%Y-%m-%d")
    if not (leitura.LEIT / f"{hoje}-jornais.json").exists():
        # a edição das 05h não saiu (laptop desligado de madrugada): faz a edição completa agora, como antes
        return parte_jornais("manhã", novos=False, extra_prompt="", sem_claude=sem_claude, sem_telegram=sem_telegram)
    if not _coleta_jornais():
        return "Jornais (complemento): coleta falhou"
    n = leitura.montar_jornais(novos=True).get("n", 0)
    if n < COMPLEMENTO_MIN:
        return f"Jornais (complemento): só {n} matéria(s) nova(s), sem edição"
    regra = ("COMPLEMENTO da edição das 05h: só matérias publicadas depois dela (o material já vem filtrado). Não repita "
             "o que a edição da madrugada já cobriu; diga o que mudou ou é novo. Poucos blocos (1 a 5).")
    return parte_jornais("complemento", novos=True, extra_prompt=regra, sem_claude=sem_claude, sem_telegram=sem_telegram)


def tarde(sem_claude: bool, sem_telegram: bool) -> None:
    """17:30 (30/11/2026): o que saiu depois da última edição do dia (a matéria do BB no Valor, 13:35, escapou porque
    não havia coleta à tarde). Só manda com pelo menos COMPLEMENTO_MIN matérias novas."""
    _log("=== TARDE ===")
    def _f():
        if not _coleta_jornais():
            return "Jornais (tarde): coleta falhou"
        n = leitura.montar_jornais(novos=True).get("n", 0)
        if n < COMPLEMENTO_MIN:
            return f"Jornais (tarde): só {n} matéria(s) nova(s), sem edição"
        regra = ("EDIÇÃO DA TARDE: só o que saiu depois das edições da manhã (o material já vem filtrado). Priorize a cobertura "
                 "e o que mexe com mercado, juros e política; não repita o que já foi mandado. Poucos blocos (1 a 6).")
        return parte_jornais("tarde", novos=True, extra_prompt=regra, sem_claude=sem_claude, sem_telegram=sem_telegram)
    a = _tenta(_f, "jornais/tarde")
    _log(f"TARDE fim · {a}")


def manha(sem_claude: bool, sem_telegram: bool) -> None:
    _log("=== MANHÃ ===")
    a = _tenta(lambda: complemento_jornais(sem_claude, sem_telegram), "jornais/complemento")
    b = _tenta(lambda: parte_sellside("manhã", "2 a 5", sem_claude, sem_telegram), "sellside/manhã")
    _log(f"MANHÃ fim · {a} · {b}")


def madrugada(sem_claude: bool, sem_telegram: bool) -> None:
    """06:40 todo dia (01/12/2026, pedido dele: ler o sell-side antes de sair de casa). Lê o que os coletores das
    05:35-06:00 (+ BBI ~06:07, BBA ~06:28) trouxeram desde a leitura da noite; a das 08:48 fica só com o que chegar depois."""
    _log("=== MADRUGADA ===")
    b = _tenta(lambda: parte_sellside("madrugada", "2 a 6", sem_claude, sem_telegram), "sellside/madrugada")
    _log(f"MADRUGADA fim · {b}")


def pre_abertura(sem_claude: bool, sem_telegram: bool) -> None:
    """09:50 todo dia (01/12/2026, pedido dele: ler antes da abertura). Coleta 09:20-09:45 (+ BBI ~09:17, BBA ~09:28);
    só manda se houver relatório DA COBERTURA desde a leitura das 08:48. Sem edição, nada avança: entra na da noite."""
    _log("=== PRÉ-ABERTURA ===")
    b = _tenta(lambda: parte_sellside("pré-abertura", "1 a 4", sem_claude, sem_telegram, min_escopo=1), "sellside/pré-abertura")
    _log(f"PRÉ-ABERTURA fim · {b}")


def dia(sem_claude: bool, sem_telegram: bool) -> None:
    _log("=== DIA ===")
    b = parte_sellside("noite", "3 a 7", sem_claude, sem_telegram)
    _log(f"DIA fim · {b}")


def ajustes(sem_claude: bool, sem_telegram: bool) -> None:
    """23:50 todo dia (07/12/2026, pedido dele): edição extra com os ajustes do dia, ou seja, o que as coletas refeitas
    trouxeram depois da leitura da noite (sessão do BBA religada, BTG/JPM/GS rodados de novo). Sem relatório novo, não sai."""
    _log("=== AJUSTES ===")
    b = _tenta(lambda: parte_sellside("ajustes do dia", "1 a 5", sem_claude, sem_telegram), "sellside/ajustes")
    _log(f"AJUSTES fim · {b}")


def catchup(casa: str, sem_claude: bool, sem_telegram: bool) -> None:
    """08/12/2026 (pedido dele): a coleta de uma casa falhou e voltou -> edição na hora só com o que ela trouxe e nenhuma
    leitura leu ("Catch-up · <casa>", no Telegram e na aba Notícias do celular). Não anda o marcador da leitura regular."""
    _log(f"=== CATCH-UP {casa} ===")
    b = _tenta(lambda: parte_sellside(f"catch-up {casa}", "1 a 5", sem_claude, sem_telegram, casa=casa), f"sellside/catch-up {casa}")
    _log(f"CATCH-UP {casa} fim · {b}")


def _trava():
    """Uma leitura por vez (08/12/2026): o catch-up pode cair junto de uma leitura agendada, e as duas usam o mesmo
    material/digest em output/. Espera até 45 min pela outra; a trava some sozinha se o processo morrer."""
    import msvcrt
    config.OUTPUT.mkdir(parents=True, exist_ok=True)
    f = open(config.OUTPUT / "leitura_headless.lock", "a+")
    fim = time.time() + 45 * 60
    while True:
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            return f
        except OSError:
            if time.time() > fim:
                raise SystemExit("outra leitura segurou a trava por 45 min")
            time.sleep(10)


def extra(sem_claude: bool, sem_telegram: bool) -> None:
    _log("=== EXTRA ===")
    ev = leitura.evento_hoje().get("evento")
    if not ev:
        _log("EXTRA fim · sem evento, sem edição extra")
        return
    _log(f"evento de hoje: {ev}")
    # coleta do momento (só coleta; ~10 min) no projeto dos jornais
    run_daily = JORNAIS_DIR / "run_daily.py"
    if run_daily.exists():
        try:
            cr = subprocess.run([sys.executable, "run_daily.py"], cwd=str(JORNAIS_DIR),
                                capture_output=True, text=True, encoding="utf-8", timeout=2700)
            _log(f"run_daily rc={cr.returncode}")
        except subprocess.TimeoutExpired:
            _log("run_daily TIMEOUT")
            _alerta("extra: run_daily (coleta) estourou o tempo")
            return
    extra_regra = ("Foque no EVENTO de hoje: o número divulgado contra o esperado, a leitura dos jornais e o que muda "
                   "para juros, câmbio e cobertura. grafico: 'inflacao' para IPCA/IPCA-15, 'fiscal', 'juros', 'cambio', "
                   "'fluxo', 'ibov', 'commodities', setor/papel, ou null.")
    a = parte_jornais("evento", novos=True, extra_prompt=extra_regra, sem_claude=sem_claude, sem_telegram=sem_telegram)
    _log(f"EXTRA fim (evento {ev}) · {a}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    sem_claude = "--sem-claude" in args
    sem_telegram = "--sem-telegram" in args
    _SILENCIO = sem_telegram
    _f_trava = _trava()
    try:
        if "--catchup" in args:
            catchup(args[args.index("--catchup") + 1], sem_claude, sem_telegram)
        elif "--jornais" in args:
            jornais(sem_claude, sem_telegram)
        elif "--tarde" in args:
            tarde(sem_claude, sem_telegram)
        elif "--madrugada" in args:
            madrugada(sem_claude, sem_telegram)
        elif "--manha" in args:
            manha(sem_claude, sem_telegram)
        elif "--pre" in args:
            pre_abertura(sem_claude, sem_telegram)
        elif "--dia" in args:
            dia(sem_claude, sem_telegram)
        elif "--extra" in args:
            extra(sem_claude, sem_telegram)
        elif "--ajustes" in args:
            ajustes(sem_claude, sem_telegram)
        else:
            print(__doc__)
            sys.exit(2)
    except Exception as e:
        import traceback
        _log(f"ERRO FATAL: {e}\n{traceback.format_exc()}")
        _alerta(f"erro fatal: {e}")
        sys.exit(1)
