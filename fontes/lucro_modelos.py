"""Lucro estimado por casa, a partir dos modelos em Excel (MS, GS, UBS) e da foto semanal do JPM. Base da "revisão de lucro
por casa" na aba Cobertura do celular (pedido de 01/12/2026). Research das casas: o resultado fica no repo PRIVADO
(btg-research/globais/lucro_modelos.json), nunca no monitor público; no celular só aparece dentro da cifra.

Modelos: cada versão nova que os coletores baixam (Claude/research-pdfs/<casa>/modelos/<RIC ou ticker>_<data>_*.xls*)
vira uma linha. O layout muda por casa e por empresa (MS: aba Multiples/Summary; GS: Summary/Estimate changes; UBS:
aba Model trimestral com anos no fim), então a leitura tem duas etapas:
  1. Python acha as linhas candidatas (rótulo de EPS/lucro líquido) e as colunas ANUAIS pelo cabeçalho (2026E, FY27,
     FY-2027, 2026...), e monta um extrato curto (aba, linha, rótulo, ano: valor).
  2. O Opus (Claude Code CLI, regra do usuário: documento de casa é lido pelo Opus) escolhe a linha certa e devolve JSON
     com EPS e lucro líquido anuais, moeda e a linha usada. Uma chamada por versão de modelo (cache por arquivo).
JPM: foto semanal (btg-research/globais/jpm_estimativas/*.json), linha "Adj. EPS FY" / "Adj. net income FY", e o
consenso Bloomberg que o próprio JPM mostra ("BBG EPS FY").

    python -m fontes.lucro_modelos [--max N] [--casa ms|gs|ubs] [--refaz ARQUIVO]
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import warnings
from datetime import datetime
from pathlib import Path

import config

BTGR = config.RAIZ.parent / "btg-research"
SAIDA = BTGR / "globais" / "lucro_modelos.json"
MODELOS = config.RAIZ.parent / "research-pdfs"
CASAS = {"ms": "Morgan Stanley", "gs": "Goldman Sachs", "ubs": "UBS"}
MODELO_IA = "claude-opus-5-5"

RX_ROTULO = re.compile(r"(?i)\bEPS\b|earnings per share|\bLPA\b|lucro (l[ií]quido|por a[çc][ãa]o)|net (income|profit|earnings)|"
                       r"recurring (net|profit|earnings)|adj(usted)?\.? (net|earnings|profit)|attributable to|controladores")
RX_ANO = re.compile(r"(?i)^\s*(?:FY[- ]?)?'?((?:20)?2[3-9])\s*([EAP]|e|a)?\s*$")
PULA_ABA = re.compile(r"(?i)disclai|disclosure|circular|cover|^va-|important")


def _ano(v) -> str | None:
    """'2026E' / 2026 / 'FY27' / 'FY-2027' / '2026A' -> '2026' (só anos 2023-2029; trimestre fica de fora)."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return str(int(v)) if 2023 <= v <= 2029 and float(v).is_integer() else None
    if not isinstance(v, str):
        return None
    m = RX_ANO.match(v.replace("FY-", "FY"))
    if not m:
        return None
    a = m.group(1)
    return a if len(a) == 4 else "20" + a


def extrato(arq: Path, max_chars: int = 24000) -> str:
    """Linhas candidatas com os valores só nas colunas anuais, aba a aba."""
    import openpyxl
    warnings.filterwarnings("ignore")
    wb = openpyxl.load_workbook(arq, read_only=True, data_only=True)
    out, total = [], 0
    for ws in wb.worksheets:
        if PULA_ABA.search(ws.title):
            continue
        hdr: dict[int, str] = {}
        n_aba = 0
        for i, row in enumerate(ws.iter_rows(max_row=700, max_col=400, values_only=True), start=1):
            if not row:
                continue
            anos = {j: (_ano(v), v) for j, v in enumerate(row) if _ano(v)}
            if len(anos) >= 3:
                cont: dict[str, int] = {}
                for a, _ in anos.values():
                    cont[a] = cont.get(a, 0) + 1
                # cabeçalho trimestral (o mesmo ano em 4+ colunas) não serve: só colunas anuais
                hdr = {} if max(cont.values()) >= 4 else {j: f"{a}{'E' if str(v).upper().endswith('E') else ''}" for j, (a, v) in anos.items()}
                continue
            if not hdr:
                continue
            rot = " ".join(str(v).strip() for v in row[:6] if isinstance(v, str) and v.strip())[:90]
            if not rot or not RX_ROTULO.search(rot):
                continue
            vals = [f"{hdr[j]}={row[j]:.6g}" for j in sorted(hdr) if j < len(row) and isinstance(row[j], (int, float)) and not isinstance(row[j], bool)]
            if len(vals) < 2:
                continue
            lin = f"[{ws.title}] r{i} | {rot} | " + " ".join(vals)
            out.append(lin)
            total += len(lin) + 1
            n_aba += 1
            if n_aba >= 40 or total > max_chars:
                break
        if total > max_chars:
            break
    wb.close()
    return "\n".join(out)


def _claude() -> str | None:
    import cartas_check
    return cartas_check._claude()


PROMPT = """Você recebe um extrato de um modelo em Excel de uma casa de research ({casa}) sobre {nome} ({tk}). Cada linha é
[aba] r<linha> | rótulo | ano=valor nas colunas ANUAIS (E = estimado). Escolha a estimativa de LUCRO da casa:
- "eps": lucro por ação ANUAL ajustado/recorrente se existir (senão o reportado/diluído), da linha consolidada da empresa;
- "lucro": lucro líquido ANUAL atribuível aos controladores (ajustado/recorrente se existir), na unidade do modelo.
Ignore linhas de múltiplos (P/E), crescimento (%), por segmento, de consenso/Street/Visible Alpha, "Old"/"prior" (use "New"
ou a estimativa atual), trimestres e cenários alternativos. Se houver blocos repetidos com os mesmos valores, tanto faz.
Responda SÓ com um JSON, sem texto em volta:
{{"eps": {{"2025": x, "2026": x, "2027": x, "2028": x}} ou null, "eps_linha": "[aba] rN rótulo" ou null,
 "lucro": {{"2025": x, ...}} ou null, "lucro_linha": "[aba] rN rótulo" ou null, "unidade_lucro": "milhões" | "bilhões" | "mil" | null,
 "moeda": "R$" | "US$" | "€" | null, "obs": "uma frase curta se houver dúvida, senão vazio"}}
Use só anos presentes no extrato; não calcule nada que não esteja lá; números como estão (sem arredondar).

=== EXTRATO ===
{extrato}"""


def le_com_ia(casa: str, tk: str, nome: str, ext: str) -> dict | None:
    exe = _claude()
    if not exe or not ext.strip():
        return None
    prompt = PROMPT.format(casa=casa, nome=nome, tk=tk, extrato=ext)
    try:
        r = subprocess.run([exe, "-p", "--model", MODELO_IA, "--max-turns", "1", "--output-format", "text"], input=prompt,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, cwd=str(config.RAIZ))
    except Exception as e:
        print(f"  claude: {e}", file=sys.stderr)
        return None
    out = (r.stdout or "").strip()
    m = re.search(r"\{.*\}", out, re.S)
    if r.returncode != 0 or not m:
        print(f"  claude rc={r.returncode}: {out[:160]} {(r.stderr or '')[:160]}", file=sys.stderr)
        return None
    try:
        return json.loads(m.group(0))
    except ValueError:
        print(f"  JSON inválido: {out[:200]}", file=sys.stderr)
        return None


def _mapa_ids() -> dict[str, dict[str, str]]:
    """{casa: {código no nome do arquivo: ticker da cobertura}}."""
    out = {}
    for c in CASAS:
        try:
            ids = json.loads((BTGR / "globais" / f"{c}_ids.json").read_text(encoding="utf-8"))
        except Exception:
            ids = {}
        m = {str(v): tk for tk, v in ids.items() if v}
        m.update({tk: tk for tk in ids})                      # GS: arquivo começa pelo ticker
        out[c] = m
    return out


def _arquivos(casas=None) -> list[tuple[str, str, str, Path]]:
    """[(casa, ticker, data, caminho)] de todas as versões de modelo baixadas."""
    ids = _mapa_ids()
    out = []
    for c in casas or CASAS:
        for f in sorted((MODELOS / c / "modelos").glob("*.xls*")):
            partes = f.name.split("_")
            if len(partes) < 3 or not re.match(r"\d{4}-\d{2}-\d{2}$", partes[1]):
                continue
            tk = ids[c].get(partes[0])
            if tk:
                out.append((c, tk, partes[1], f))
    return out


def carrega() -> dict:
    try:
        return json.loads(SAIDA.read_text(encoding="utf-8"))
    except Exception:
        return {"modelos": {}}


def atualiza(max_novos: int = 4, casas=None, refaz: str | None = None) -> str:
    """Lê com o Opus as versões de modelo ainda não lidas (até max_novos por rodada)."""
    D = carrega()
    emp = json.loads((config.RAIZ / "cobertura.json").read_text(encoding="utf-8"))["empresas"]
    feitos = falhas = 0
    for c, tk, data, f in _arquivos(casas):
        if f.name in D["modelos"] and f.name != refaz:
            continue
        if feitos + falhas >= max_novos:
            break
        try:
            ext = extrato(f)
        except Exception as e:
            print(f"  {f.name}: extrato falhou: {e}", file=sys.stderr)
            reg = {"casa": CASAS[c], "tk": tk, "data": data, "erro": f"extrato: {e}"[:200]}
            D["modelos"][f.name] = reg                         # gravado: arquivo que o openpyxl não abre não é tentado de novo
            D2 = carrega()
            D2.setdefault("modelos", {})[f.name] = reg
            SAIDA.write_text(json.dumps(D2, ensure_ascii=False, indent=1), encoding="utf-8")
            falhas += 1
            continue
        res = le_com_ia(CASAS[c], tk, (emp.get(tk) or {}).get("nome", tk), ext)
        if res is None:
            falhas += 1                                        # sem registro: tenta de novo na próxima rodada
            continue
        reg = {"casa": CASAS[c], "tk": tk, "data": data, "lido": datetime.now().isoformat(timespec="minutes"),
               "n_linhas_extrato": ext.count("\n") + 1, **res}
        D["modelos"][f.name] = reg
        feitos += 1
        print(f"  {CASAS[c]:15s} {tk:7s} {data} eps={res.get('eps')} lucro={res.get('lucro')} {res.get('moeda')}", flush=True)
        D2 = carrega()                                         # relê antes de gravar: outra rodada (outra casa) pode ter gravado
        D2.setdefault("modelos", {})[f.name] = reg
        SAIDA.write_text(json.dumps(D2, ensure_ascii=False, indent=1), encoding="utf-8")
    pend = sum(1 for *_, f in _arquivos(casas) if f.name not in D["modelos"])
    return f"modelos lidos {feitos}, falhas {falhas}, pendentes {pend}"


# ----------------------------------------------------------------------------------------------- séries por papel
def _num(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def series() -> dict[str, dict[str, list[dict]]]:
    """{ticker: {casa: [{data, eps{ano}, lucro{ano}, moeda, fonte}, ...]}} em ordem de data (versões e fotos)."""
    out: dict[str, dict[str, list[dict]]] = {}
    for nome, r in carrega().get("modelos", {}).items():
        if r.get("erro") or not (r.get("eps") or r.get("lucro")):
            continue
        out.setdefault(r["tk"], {}).setdefault(r["casa"], []).append(
            {"data": r["data"], "eps": {k: _num(v) for k, v in (r.get("eps") or {}).items() if _num(v) is not None},
             "lucro": {k: _num(v) for k, v in (r.get("lucro") or {}).items() if _num(v) is not None},
             "moeda": r.get("moeda"), "fonte": "modelo", "linha": r.get("eps_linha") or r.get("lucro_linha")})
    for f in sorted((BTGR / "globais" / "jpm_estimativas").glob("*.json")):
        try:
            J = json.loads(f.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"  [lucro_modelos] foto do JPM {f.name} não abriu: {type(e).__name__}: {str(e)[:100]}")
            continue
        for tk, e in (J.get("empresas") or {}).items():
            L = e.get("linhas") or {}
            eps = next((v for k, v in L.items() if k.startswith("Adj. EPS FY")), None) or next((v for k, v in L.items() if k.startswith("EPS FY")), None) or {}
            luc = next((v for k, v in L.items() if k.startswith("Adj. net income FY")), None) or {}
            cons = next((v for k, v in L.items() if k.startswith("BBG EPS FY")), None) or {}
            ano = lambda d: {("20" + k[2:4]): _num(v) for k, v in d.items() if re.match(r"FY\d\dE", k) and _num(v) is not None}
            if not (eps or luc):
                continue
            out.setdefault(tk, {}).setdefault("JPMorgan", []).append({"data": f.stem, "eps": ano(eps), "lucro": ano(luc),
                                                                      "moeda": None, "fonte": "foto JPM", "consenso": ano(cons)})
    for tk in out:
        for casa in out[tk]:
            out[tk][casa].sort(key=lambda x: x["data"])
    return out


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=4)
    ap.add_argument("--casa", choices=list(CASAS))
    ap.add_argument("--refaz", help="nome do arquivo de modelo para ler de novo")
    ap.add_argument("--extrato", help="só imprime o extrato de um arquivo (diagnóstico)")
    a = ap.parse_args()
    if a.extrato:
        print(extrato(Path(a.extrato)))
    else:
        print(atualiza(a.max, [a.casa] if a.casa else None, a.refaz))
