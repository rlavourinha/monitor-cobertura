"""Lá fora: movimento fora do padrão nos mercados globais, com decomposição e o porquê (04/12/2026, pedido dele no dia em
que a Nvidia caiu 9% e o Nasdaq 2.6% com o S&P equal weight positivo: "Precisa entrar na nossa rotina. Informação relevante
que mexe mercado").

A cada 15 min em dia útil (06:00-19:00, agendar_lafora.ps1):
1. Medidores (Yahoo): futuros e índices dos EUA, semis, VIX, Treasuries, DXY, Europa, Ásia, petróleo, ouro, bitcoin.
   z = retorno do dia ÷ σ dos retornos diários de 1 ano (Treasuries: Δ em bps ÷ σ dos Δ diários). Com 60 pregões o
   choque pós-eleição inflava o σ (semis 4%/dia) e o dia de 04/12 não disparava. Só conta cotação com data de hoje (o
   S&P à vista antes das 11:30 ainda mostra ontem; para o pré-mercado valem os futuros).
2. Dispara se um medidor passar do LIMIAR fixo de relevância ou de Z_UM, se uma ação grande passar de LIM_NOME, ou se o
   S&P se descolar do equal weight em LIM_AMPL. Cada gatilho avisa uma vez por dia e repete se crescer REPETE vezes.
3. Decomposição feita aqui, sem modelo: S&P ponderado x equal weight (amplitude), setores, maiores nomes, Ásia, juros e dólar.
4. Porquê: `claude -p` com o Opus (regra dele para análise) lê os números, as fontes primárias do dia (BLS, Fed, Tesouro
   dos EUA, SEC) e a coleta dos jornais. Notícia de imprensa entra só marcada "(imprensa, não verificado)". Se o modelo
   falhar, o aviso sai só com os números.
5. Telegram sem som (SEM_SOM). Episódios do dia em data/lafora.json, para as leituras e o painel.

    python lafora.py                 # uma passada
    python lafora.py --forcar        # avalia e avisa mesmo sem cruzar o limite (teste)
    python lafora.py --sem-telegram  # não manda nada
    python lafora.py --sem-claude    # só números
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
import time
from datetime import date, datetime

import config
from fontes import telegram, yahoo

ARQ = config.DATA / "lafora.json"                 # episódios do dia (para leituras/painel)
ESTADO = config.DATA / "lafora_estado.json"       # o que já foi avisado hoje
SIGMAS = config.DATA / "lafora_sigmas.json"       # σ de 60 pregões por símbolo, recalculado uma vez por dia
EXPLICA = config.DATA / "lafora_porque.html"      # saída do modelo
MODELO = "claude-opus-5-5"
Z_UM, REPETE = 2.5, 1.5
LIM_NOME, LIM_AMPL = 0.05, 0.01        # ação grande ±5%; S&P ponderado x equal weight ±1 p.p.
LIMIAR = {"S&P 500 (fut)": 0.012, "Nasdaq 100 (fut)": 0.015, "S&P 500": 0.012, "Nasdaq": 0.015, "Russell 2000": 0.02,
          "Semis (SMH)": 0.03, "VIX": 0.10, "Treasury 10a": 8, "Treasury 5a": 8, "DXY": 0.007, "Euro Stoxx 50": 0.015,
          "Nikkei": 0.02, "Kospi": 0.025, "Hang Seng": 0.02, "Brent": 0.03, "Ouro": 0.02, "Bitcoin": 0.05, "USD/JPY": 0.008}

MEDIDORES = {   # nome: (símbolo, é taxa em % a.a.)
    "S&P 500 (fut)": ("ES=F", False), "Nasdaq 100 (fut)": ("NQ=F", False),
    "S&P 500": ("^GSPC", False), "Nasdaq": ("^IXIC", False), "Russell 2000": ("^RUT", False),
    "Semis (SMH)": ("SMH", False), "VIX": ("^VIX", False),
    "Treasury 10a": ("^TNX", True), "Treasury 5a": ("^FVX", True), "DXY": ("DX-Y.NYB", False),
    "Euro Stoxx 50": ("^STOXX50E", False), "Nikkei": ("^N225", False), "Kospi": ("^KS11", False),
    "Hang Seng": ("^HSI", False), "Brent": ("BZ=F", False), "Ouro": ("GC=F", False), "Bitcoin": ("BTC-USD", False),
    "USD/JPY": ("JPY=X", False),
}
SETORES = {"S&P equal weight": "RSP", "Tecnologia": "XLK", "Comunicação": "XLC", "Consumo discr.": "XLY",
           "Consumo básico": "XLP", "Financeiro": "XLF", "Energia": "XLE", "Saúde": "XLV", "Indústria": "XLI",
           "Utilities": "XLU", "Materiais": "XLB", "Imobiliário": "XLRE"}
NOMES = ["NVDA", "MSFT", "AAPL", "GOOGL", "AMZN", "META", "AVGO", "TSLA", "ORCL", "AMD", "TSM", "MU", "JPM", "LLY", "XOM", "BRK-B"]
ASIA = ("Nikkei", "Kospi", "Hang Seng")


def _pct(v, d=1):
    return f"{v * 100:+.{d}f}%".replace("+-", "-")


def _sigmas() -> dict:
    """σ diário de 1 ano (252 pregões) por símbolo (cache do dia)."""
    hoje = date.today().isoformat()
    try:
        c = json.loads(SIGMAS.read_text(encoding="utf-8"))
        if c.get("dia") == hoje:
            return c["s"]
    except (OSError, ValueError, KeyError):
        pass
    s = {}
    for nome, (sym, taxa) in MEDIDORES.items():
        h = [v for d, v in yahoo.historico(sym, "2y") if d < hoje and v]
        if len(h) < 60:
            continue
        h = h[-253:]
        r = [(h[i] - h[i - 1]) * 100 if taxa else math.log(h[i] / h[i - 1]) for i in range(1, len(h))]
        mu = sum(r) / len(r)
        s[sym] = (sum((x - mu) ** 2 for x in r) / (len(r) - 1)) ** 0.5
    SIGMAS.write_text(json.dumps({"dia": hoje, "s": s}), encoding="utf-8")
    return s


def medir() -> dict:
    hoje = date.today().isoformat()
    sig = _sigmas()
    cot = yahoo.cotacoes({n: s for n, (s, _) in MEDIDORES.items()})
    med = {}
    for nome, (sym, taxa) in MEDIDORES.items():
        q = cot.get(nome)
        if not q or not q.get("fech_anterior") or not (q.get("hora") or "").startswith(hoje):
            continue
        var = (q["preco"] - q["fech_anterior"]) * 100 if taxa else q["var_dia"]          # bps ou fração
        base = var if taxa else math.log(1 + var)
        z = base / sig[sym] if sig.get(sym) else None
        med[nome] = {"sym": sym, "preco": q["preco"], "var": var, "taxa": taxa, "z": z, "hora": q["hora"]}
    setores = {n: v["var_dia"] for n, v in yahoo.cotacoes(SETORES).items() if (v.get("hora") or "").startswith(hoje)}
    nomes = {n: v["var_dia"] for n, v in yahoo.cotacoes({t: t for t in NOMES}).items() if (v.get("hora") or "").startswith(hoje)}
    return {"hora": datetime.now().strftime("%Y-%m-%d %H:%M"), "medidores": med, "setores": setores, "nomes": nomes}


def _fmt_med(nome: str, m: dict) -> str:
    v = f"{m['var']:+.0f} bp" if m["taxa"] else _pct(m["var"])
    return f"{nome} {v}" + (f" ({abs(m['z']):.1f}σ)" if m.get("z") is not None else "")


def decompor(M: dict) -> list[str]:
    med, st, nm = M["medidores"], M["setores"], M["nomes"]
    linhas = []
    fora = sorted((x for x in med.items() if x[1]["z"] is not None), key=lambda x: -abs(x[1]["z"]))
    linhas.append(" · ".join(_fmt_med(n, m) for n, m in fora[:6]))
    sp = (med.get("S&P 500") or {}).get("var")
    if sp is not None and "S&P equal weight" in st:
        ew = st["S&P equal weight"]
        tipo = "concentrado nas grandes" if (sp - ew) < -0.006 else "puxado pelas grandes" if (sp - ew) > 0.006 else "espalhado"
        linhas.append(f"<i>Amplitude:</i> S&P {_pct(sp)} x equal weight {_pct(ew)}, movimento {tipo}")
    s = sorted(((n, v) for n, v in st.items() if n != "S&P equal weight"), key=lambda x: x[1])
    if s:
        linhas.append("<i>Setores:</i> " + " · ".join(f"{n} {_pct(v)}" for n, v in s[:3] + s[-2:]))
    if nm:
        n = sorted(nm.items(), key=lambda x: -abs(x[1]))[:6]
        linhas.append("<i>Nomes:</i> " + " · ".join(f"{t} {_pct(v)}" for t, v in n))
    asia = [f"{n} {_pct(med[n]['var'])}" for n in ASIA if n in med]
    if asia:
        linhas.append("<i>Ásia hoje:</i> " + " · ".join(asia))
    jd = [_fmt_med(n, med[n]) for n in ("Treasury 10a", "Treasury 5a", "DXY", "Brent") if n in med]
    if jd:
        linhas.append("<i>Juros, dólar e petróleo:</i> " + " · ".join(jd))
    return linhas


def gatilhos(M: dict) -> dict[str, float]:
    """{gatilho: intensidade} — intensidade = múltiplo do limite (1.0 = no limite)."""
    g = {}
    for n, m in M["medidores"].items():
        k = abs(m["var"]) / LIMIAR[n] if n in LIMIAR else 0
        kz = abs(m["z"]) / Z_UM if m["z"] is not None else 0
        if max(k, kz) >= 1:
            g[n] = max(k, kz)
    for t, v in M["nomes"].items():
        if abs(v) >= LIM_NOME:
            g[t] = abs(v) / LIM_NOME
    sp, ew = (M["medidores"].get("S&P 500") or {}).get("var"), M["setores"].get("S&P equal weight")
    if sp is not None and ew is not None and abs(sp - ew) >= LIM_AMPL:
        g["S&P x equal weight"] = abs(sp - ew) / LIM_AMPL
    return g


def disparos(M: dict, est: dict, forcar: bool) -> list[str]:
    g = gatilhos(M)
    M["gatilhos"] = g
    novos = [n for n, k in g.items() if n not in est["enviados"] or k >= REPETE * est["enviados"][n]]
    return novos or (sorted(g, key=lambda n: -g[n])[:1] if forcar else [])


def _claude_exe() -> str | None:
    from leitura_headless import _claude_exe as f
    return f()


PROMPT = """Tarefa automática (não é um pedido interativo; não faça perguntas). Os mercados de fora saíram do padrão agora.
Explique POR QUE, em no máximo 5 linhas curtas, em português, e grave o texto (HTML simples: só <b> e <i>; uma linha por item, quebra de linha comum, sem <br>) em {saida}.

Números de agora (z = movimento ÷ σ diário de 60 pregões; var em fração, Treasuries em bps):
{numeros}

Regras (do usuário, não negociáveis):
- Fonte primária primeiro: divulgações do dia (BLS, BEA, Fed, Tesouro dos EUA, ECB, BoJ), filings na SEC (8-K) e
  comunicados das próprias empresas. Pode usar WebFetch só nesses sites oficiais. Não busque portais de notícia.
- A coleta de jornais do dia está em {coleta} (JSON: jornal, titulo, url, texto). Pode citar o que ela diz como gatilho,
  sempre marcado "(imprensa, não verificado)" e com o veículo. Nunca apresente notícia como fato confirmado.
- Use a sequência dos números para separar causa de reação: se a Ásia caiu antes do dado americano sair, o dado não é a
  causa; se juros caíram com bolsa caindo, é crescimento/risco, não inflação.
- Diga o que o mercado está precificando e se é concentrado (setor/nomes) ou amplo. Sem recomendação, sem adjetivo.
- Números com ponto decimal. Se não achar o gatilho, escreva "gatilho não identificado" e pare aí; não invente.
- Linha 1 = veredito (o que mexeu). Linhas seguintes = evidência. Nada além do arquivo.
"""


def porque(M: dict, linhas: list[str]) -> str | None:
    exe = _claude_exe()
    if not exe:
        print("claude CLI não encontrado"); return None
    coleta = config.RAIZ.parent / "jornais-resumo-diario" / "state" / "coleta.json"
    p = PROMPT.format(saida=EXPLICA, coleta=coleta, numeros=json.dumps(M, ensure_ascii=False) + "\n" + "\n".join(linhas))
    t0 = time.time()
    cmd = [exe, "-p", "--model", MODELO, "--output-format", "text", "--permission-mode", "acceptEdits",
           "--allowedTools", "Read", "Write", "Grep", "Glob", "WebFetch",
           "--add-dir", str(coleta.parent), "--max-turns", "40"]
    try:
        r = subprocess.run(cmd, input=p, cwd=str(config.RAIZ), capture_output=True, text=True, encoding="utf-8", timeout=600)
    except subprocess.TimeoutExpired:
        print("claude: timeout"); return None
    if not EXPLICA.exists() or EXPLICA.stat().st_mtime < t0:
        print(f"claude rc={r.returncode}: não gravou {EXPLICA.name} · {(r.stdout or r.stderr or '')[:200]}"); return None
    print(f"claude ok em {time.time() - t0:.0f}s")
    return EXPLICA.read_text(encoding="utf-8").strip()


def main() -> int:
    a = sys.argv[1:]
    agora = datetime.now()
    if "--forcar" not in a and agora.weekday() >= 5:
        print("fim de semana"); return 0
    M = medir()
    hoje = date.today().isoformat()
    try:
        est = json.loads(ESTADO.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        est = {}
    if est.get("dia") != hoje:
        est = {"dia": hoje, "enviados": {}}
    novos = disparos(M, est, "--forcar" in a)
    print(f"{M['hora']}: {len(M['medidores'])} medidores, disparos {novos}")
    if not novos:
        return 0
    linhas = decompor(M)
    pq = None if "--sem-claude" in a else porque(M, linhas)
    texto = f"<b>Lá fora · fora do padrão</b> ({M['hora'][11:]})\n" + "\n".join(linhas) + (f"\n\n<b>Por quê</b>\n{pq}" if pq else "")
    print(texto)
    if "--sem-telegram" in a or "--forcar" in a:      # teste: não grava estado nem episódio
        return 0
    if not telegram.enviar(texto):
        print("telegram falhou: tenta de novo na próxima rodada"); return 1
    for n in novos:
        est["enviados"][n] = M["gatilhos"][n]
    ESTADO.write_text(json.dumps(est, ensure_ascii=False), encoding="utf-8")
    try:
        ep = json.loads(ARQ.read_text(encoding="utf-8")) if ARQ.exists() else {}
    except ValueError:
        ep = {}
    if ep.get("dia") != hoje:
        ep = {"dia": hoje, "episodios": []}
    ep["episodios"].append({"hora": M["hora"], "disparos": novos, "linhas": linhas, "porque": pq, "medidores": M["medidores"]})
    ARQ.write_text(json.dumps(ep, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
