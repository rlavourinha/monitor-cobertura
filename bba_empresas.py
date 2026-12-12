"""Itaú BBA Smart — foto da página da empresa: rating, preço-alvo, histórico de mudanças e Modelo Financeiro (Excel).

Criado em 12/12/2026 (comparativo entre as casas: só JPMorgan tinha foto de rating/alvo, e modelo só vinha de MS, Goldman,
UBS e BofA). A página https://www.itau.com.br/itaubba-pt/portal/equity/company/<TICKER> traz o quadro de Rating, a tabela
"Atualizações de Rating" (2 anos) e o botão de download do modelo. A leitura é feita no Chrome logado (só DOM) com
bba_chrome_empresa.js; este script cuida do lado Python:

    python bba_empresas.py --tickers [--todos]       # papéis da cobertura a visitar (um por linha; --todos inclui os sem cobertura do BBA)
    python bba_empresas.py --foto FOTO.txt|.json     # grava a foto do dia e junta o histórico (btg-research/bba/empresas/)
    python bba_empresas.py --modelos [--minutos 60]  # guarda os <TICKER>.xlsx recém-baixados (Downloads) em research-pdfs/bba/modelos
    python bba_empresas.py --pendentes               # papéis cujo modelo no portal é mais novo que o guardado
    python bba_empresas.py --bradesco FOTO.txt       # tabela Companies do Bradesco BBI (bradesco_chrome_empresas.js)

FOTO: um JSON por empresa (saída do bba_chrome_empresa.js, lista ou um por linha) ou o formato curto
TICKER|nome|rating|alvo|moeda|preço|data do rating|data do modelo|xy|data rating alvo preço;... (um por linha).
Saídas (espelho privado btg-research/bba/): empresas/<AAAA-MM-DD>.json (foto), ratings_historico.json (tabela acumulada
por papel) e modelos_estado.json. fontes/ratings.py usa o histórico como fonte do Itaú BBA.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import time
from datetime import date
from pathlib import Path

import config

ESPELHO = config.RAIZ.parent / "btg-research" / "bba"
FOTOS, HIST, ESTADO = ESPELHO / "empresas", ESPELHO / "ratings_historico.json", ESPELHO / "modelos_estado.json"
MODELOS = config.RAIZ.parent / "research-pdfs" / "bba" / "modelos"
DOWNLOADS = Path.home() / "Downloads"


def _carrega(arq: Path, padrao):
    try:
        return json.loads(arq.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return padrao


def _grava(arq: Path, obj) -> None:
    arq.parent.mkdir(parents=True, exist_ok=True)
    arq.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def _num(s):
    try:
        return float(s) if s not in (None, "", "null") else None
    except (TypeError, ValueError):
        return None


def _curto(linha: str) -> dict | None:
    c = linha.rstrip("\n").split("|")
    if len(c) < 10 or not c[0].strip():
        return None
    hist = []
    for h in filter(None, c[9].split(";")):
        m = re.match(r"(\d{4}-\d{2}-\d{2}) (.+?) (\S+) (\S+)$", h.strip())
        if m:
            hist.append({"data": m.group(1), "rating": m.group(2), "alvo": _num(m.group(3)), "preco": _num(m.group(4))})
    return {"ticker": c[0].strip(), "nome": c[1], "rating": c[2], "alvo": _num(c[3]), "moeda": c[4], "preco": _num(c[5]),
            "rating_data": c[6], "modelo_data": c[7], "historico": hist}


def le_foto(arq: str) -> list[dict]:
    t = Path(arq).read_text(encoding="utf-8").strip()
    if t.startswith("["):
        return [e for e in json.loads(t) if e.get("ticker")]
    out = []
    for linha in t.splitlines():
        linha = linha.strip()
        e = json.loads(linha) if linha.startswith("{") else _curto(linha)
        if e and e.get("ticker"):
            out.append(e)
    return out


def modo_foto(arq: str) -> int:
    emps = le_foto(arq)
    cobre = [e for e in emps if e.get("rating") or e.get("historico") or e.get("modelo_data")]
    foto = {"data": date.today().isoformat(), "empresas": {}}
    hist = _carrega(HIST, {})
    for e in cobre:
        tk = e["ticker"]
        foto["empresas"][tk] = {k: e.get(k) for k in ("nome", "rating", "alvo", "moeda", "preco", "rating_data", "modelo_data")}
        linhas = {h["data"]: h for h in hist.get(tk, [])}
        for h in e.get("historico") or []:
            linhas[h["data"]] = {"data": h["data"], "rating": h.get("rating") or "", "alvo": h.get("alvo"),
                                 "moeda": h.get("moeda") or e.get("moeda") or ("BRL" if tk[-1].isdigit() else "USD"), "preco": h.get("preco")}
        hist[tk] = sorted(linhas.values(), key=lambda h: h["data"])
    if not cobre:
        print("foto vazia: nenhuma empresa com rating, histórico ou modelo (sessão do portal?)", file=sys.stderr)
        return 5
    _grava(FOTOS / f"{foto['data']}.json", foto)
    _grava(HIST, hist)
    sem = [e["ticker"] for e in emps if e not in cobre]
    print(f"Itaú BBA: foto de {len(cobre)} empresa(s), {sum(len(v) for v in hist.values())} linha(s) de histórico"
          + (f"; sem cobertura no portal: {', '.join(sem)}" if sem else ""))
    return 0


def _ultima_foto() -> dict:
    fs = sorted(FOTOS.glob("*.json")) if FOTOS.exists() else []
    return _carrega(fs[-1], {}).get("empresas", {}) if fs else {}


def pendentes() -> list[str]:
    est = _carrega(ESTADO, {})
    return [tk for tk, e in _ultima_foto().items() if e.get("modelo_data") and e["modelo_data"] > est.get(tk, "")]


def modo_modelos(minutos: int) -> int:
    """<TICKER>.xlsx (ou '<TICKER> (n).xlsx') baixado há menos de `minutos` -> research-pdfs/bba/modelos/<TICKER>_<data>.xlsx."""
    foto, est = _ultima_foto(), _carrega(ESTADO, {})
    MODELOS.mkdir(parents=True, exist_ok=True)
    corte, n, faltou = time.time() - minutos * 60, 0, []
    for tk, e in foto.items():
        if not e.get("modelo_data") or e["modelo_data"] <= est.get(tk, ""):
            continue
        cands = [f for f in DOWNLOADS.glob(f"{tk}*.xlsx") if re.fullmatch(re.escape(tk) + r"( \(\d+\))?\.xlsx", f.name) and f.stat().st_mtime >= corte]
        if not cands:
            faltou.append(tk)
            continue
        f = max(cands, key=lambda x: x.stat().st_mtime)
        if f.read_bytes()[:2] != b"PK":
            print(f"  {tk}: {f.name} não é planilha (ignorado)", file=sys.stderr)
            faltou.append(tk)
            continue
        dest = MODELOS / f"{tk}_{e['modelo_data']}.xlsx"
        shutil.move(str(f), str(dest))
        est[tk] = e["modelo_data"]
        n += 1
        print(f"  modelo {e['modelo_data']} {dest.name} ({dest.stat().st_size // 1024} KB)")
    _grava(ESTADO, est)
    print(f"Itaú BBA: {n} modelo(s) guardado(s)" + (f"; não baixado(s): {', '.join(faltou)}" if faltou else ""))
    return 0 if not faltou else 4


def modo_bradesco(arq: str) -> int:
    """Linhas 'Empresa|TICKER BZ|analista|setor|RATING|alvo|upside|preço' -> btg-research/bradesco/ratings_historico.json.
    A tabela não diz quando o rating mudou: cada linha do histórico guarda `data` (1ª foto com esses valores) e `visto` (última)."""
    emp = json.loads((config.RAIZ / "cobertura.json").read_text(encoding="utf-8"))["empresas"]
    arq_h = ESPELHO.parent / "bradesco" / "ratings_historico.json"
    hist, hoje, n, mud = _carrega(arq_h, {}), date.today().isoformat(), 0, []
    for linha in Path(arq).read_text(encoding="utf-8").splitlines():
        c = [x.strip() for x in linha.split("|")]
        if len(c) < 8:
            continue
        tk = c[1].split()[0]
        if tk not in emp:
            continue
        novo = {"rating": c[4].title(), "alvo": _num(c[5].replace(",", "")), "moeda": "USD" if c[7].startswith("US$") else "BRL"}
        linhas = hist.setdefault(tk, [])
        if linhas and all(linhas[-1].get(k) == v for k, v in novo.items()):
            linhas[-1]["visto"] = hoje
        else:
            if linhas:
                mud.append(f"{tk} {linhas[-1].get('rating')} {linhas[-1].get('alvo')} -> {novo['rating']} {novo['alvo']}")
            linhas.append({"data": hoje, "visto": hoje, **novo})
        n += 1
    if not n:
        print("Bradesco BBI: nenhuma empresa da cobertura na tabela lida (acesso do portal?)", file=sys.stderr)
        return 5
    _grava(arq_h, hist)
    print(f"Bradesco BBI: rating e alvo de {n} empresa(s)" + (f"; mudou: {'; '.join(mud)}" if mud else ""))
    return 0


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Foto de rating/alvo e modelos do Itaú BBA (página da empresa).")
    ap.add_argument("--tickers", action="store_true")
    ap.add_argument("--todos", action="store_true", help="com --tickers: inclui os papéis que o Itaú BBA não cobre")
    ap.add_argument("--foto", metavar="ARQ")
    ap.add_argument("--modelos", action="store_true")
    ap.add_argument("--minutos", type=int, default=60)
    ap.add_argument("--pendentes", action="store_true")
    ap.add_argument("--bradesco", metavar="ARQ")
    a = ap.parse_args()
    if a.tickers:
        emp = json.loads((config.RAIZ / "cobertura.json").read_text(encoding="utf-8"))["empresas"]
        sem = set(_carrega(ESPELHO / "sem_cobertura.json", []))
        print("\n".join(tk for tk in emp if a.todos or tk not in sem))
        return 0
    if a.foto:
        return modo_foto(a.foto)
    if a.bradesco:
        return modo_bradesco(a.bradesco)
    if a.pendentes:
        print("\n".join(pendentes()))
        return 0
    if a.modelos:
        return modo_modelos(a.minutos)
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
