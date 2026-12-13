"""Coletor de research do BofA (Mercury, markets.ml.com) — modo Chrome. Criado 11/12/2026.

O Mercury barra o navegador automatizado (headless cai em "Access Denied" / login). A LISTA sai da aba logada no
Chrome do usuário (Claude in Chrome); o DOWNLOAD não precisa de sessão: o portal devolve, por relatório, um link de
PDF com token pessoal (research1.ml.com/C?q=..&e=..&h=..) que abre sem login.

Fluxo (a rotina `bofa_rotina.ps1` faz isso com `claude -p --chrome`):
    1. aba logada em markets.ml.com: rodar bofa_chrome_lista.js e esperar sessionStorage bofa_status {fim:true}
    2. clique neutro + bofa_chrome_copia.js  -> JSON na área de transferência
    3. python bofa_relatorios.py --clip       -> baixa os PDFs novos, grava texto completo onde a leitura.py já lê

Grava em btg-research/globais/ (casa "BofA"): txt/bofa_<id>.txt ("FONTE: PDF completo") + indice.json; PDF em
Claude/research-pdfs/bofa/. Modelos (arquivo que não é PDF) vão para research-pdfs/bofa/modelos/.

TOKENS: os links dão acesso ao relatório em nome do usuário. Nunca vão para índice, log, Telegram ou git: são usados
para baixar e descartados (o arquivo temporário da área de transferência é apagado ao fim).

    python bofa_relatorios.py --clip            # lê da área de transferência
    python bofa_relatorios.py --arquivo X.json  # lê de um arquivo (apagado ao fim)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import urllib.request
from datetime import datetime
from pathlib import Path

import config
from jpm_relatorios import ESPELHO, INDICE, TXT, _carrega, _grava, _texto_pdf, _tipo

PDFS = config.RAIZ.parent / "research-pdfs" / "bofa"
MODELOS = PDFS / "modelos"
ESTADO = ESPELHO / "bofa_estado.json"
MODELOS_IDX = ESPELHO / "bofa_modelos.json"   # modelos (Excel) fora do indice.json: não têm texto p/ a leitura
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
# ticker do BofA (formato Bloomberg) -> ticker da cobertura.json
COBERTURA = {"NU US": "NU", "XP US": "XP", "INTR US": "INTR", "V US": "V", "MA US": "MA", "VZ US": "VZ", "TEF SQ": "TEF"}
RATING = re.compile(r"\b(BUY|NEUTRAL|UNDERPERFORM|Buy|Neutral|Underperform)\b")
LINK_OK = re.compile(r"^https://[\w.-]+\.ml\.com/")


def _cob(tk_bofa: str) -> str:
    return COBERTURA.get(tk_bofa, tk_bofa.split()[0])


def _le_clipboard() -> str:
    tmp = Path(tempfile.gettempdir()) / "bofa_clip.json"
    ps = f"[IO.File]::WriteAllText('{tmp}', [string](Get-Clipboard -Raw), [Text.Encoding]::UTF8)"
    _r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=60)
    if _r.returncode:                    # 12/12/2026: falha na leitura passava como "nada novo"
        print(f"  área de transferência: PowerShell saiu com código {_r.returncode}", file=sys.stderr)
    try:
        return tmp.read_text(encoding="utf-8-sig")
    finally:
        tmp.unlink(missing_ok=True)
        # limpa a área de transferência (tinha os links com token)
        subprocess.run(["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value ' '"], capture_output=True, timeout=30)


def _baixa(url: str) -> tuple[bytes, str]:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read(), (r.headers.get("content-type") or "")


def _hora24(h: str) -> str:
    """'05:00:23 PM' -> '17:00' (12/12/2026: mesmo formato das outras casas). O Mercury não diz o fuso: fica como o portal
    mostra, e o registro leva hora_fuso = 'portal' para a leitura não tratar como hora de Brasília."""
    m = re.match(r"(\d{1,2}):(\d{2})(?::\d{2})? ?([AP]M)?$", (h or "").strip(), re.I)
    if not m:
        return h or ""
    hh = int(m.group(1)) % 12 + (12 if (m.group(3) or "").upper() == "PM" else 0) if m.group(3) else int(m.group(1))
    return f"{hh:02d}:{m.group(2)}"


def registrar(lista: dict) -> list[dict]:
    TXT.mkdir(parents=True, exist_ok=True)
    PDFS.mkdir(parents=True, exist_ok=True)
    indice = _carrega(INDICE, {})
    mods = _carrega(MODELOS_IDX, {})
    novos = []
    for it in sorted(lista.get("itens", []), key=lambda x: (x.get("data", ""), x.get("hora", ""))):
        rid = f"bofa_{it['id']}"
        if rid in indice or rid in mods:
            continue
        url = it.get("pdf") or ""
        if not LINK_OK.match(url):
            print(f"  {it['id']}: sem link de PDF — pulado", file=sys.stderr)
            continue
        try:
            dados, ctype = _baixa(url)
        except Exception as e:
            print(f"  {it['id']}: falha no download ({type(e).__name__})", file=sys.stderr)
            continue
        tks = sorted({_cob(t) for t in it.get("tickers", [])})
        titulo = " - ".join(x for x in (it.get("titulo"), it.get("subtitulo")) if x)[:200]
        tema = it.get("tema") if it.get("tema") in ("macro", "estrategia", "eua") else ""   # 12/12/2026: página do analista
        if dados[:4] != b"%PDF":                       # modelo (Excel) ou outro anexo: guarda, não entra na leitura
            MODELOS.mkdir(parents=True, exist_ok=True)
            ext = ".xlsx" if dados[:2] == b"PK" else ".bin"
            nome = f"{'_'.join(tks)}_{it.get('data', '')}_{it['id']}{ext}"
            (MODELOS / nome).write_bytes(dados)
            print(f"  = modelo/anexo {it.get('data')} [{', '.join(tks)}] {titulo[:70]} -> modelos/{nome}")
            mods[rid] = {"id": rid, "casa": "BofA", "tipo": "modelo", "titulo": titulo, "data": it.get("data", ""),
                         "cobertura_bofa": tks, "arquivo": f"modelos/{nome}",
                         "coletado": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
            _grava(MODELOS_IDX, mods)
            continue
        texto, npag = _texto_pdf(dados)
        (PDFS / f"{it['id']}.pdf").write_bytes(dados)
        (TXT / f"{rid}.txt").write_text("FONTE: PDF completo\n\n" + texto, encoding="utf-8")
        mr = None if (tema and not tks) else RATING.search(texto[:4000])   # macro/estratégia não tem recomendação
        reg = {"id": rid, "casa": "BofA", "titulo": titulo, "empresa": "" if (tema and not tks) else it.get("titulo", ""),
               "analista": it.get("analista", ""), "rating": mr.group(1).title() if mr else "",
               "data": it.get("data", ""), "hora": _hora24(it.get("hora", "")), "hora_fuso": "portal", "paginas": npag, "chars": len(texto),
               "coletado": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "arquivo": f"{it['id']}.pdf",
               "sha1": hashlib.sha1(dados).hexdigest()[:16], "cobertura_bofa": tks,
               "fonte_url": f"BofA Mercury id {it['id']}"}        # nunca o link (tem token)
        if tema:                                       # mesmos campos do JPMorgan e do Morgan Stanley: a leitura decide o bloco
            reg.update(tema=tema, tipo=_tipo(tema, titulo), serie=it.get("serie") or it.get("titulo", ""))
        indice[rid] = reg
        _grava(INDICE, indice)                         # grava a cada um: se cair no meio, não perde o que já veio
        novos.append(reg)
        print(f"  + {reg['data']} [{', '.join(tks) or tema}] {titulo[:80]} · {npag}p")
    return novos


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Coletor BofA Mercury (lista do Chrome, PDF por link).")
    ap.add_argument("--clip", action="store_true", help="lê a lista da área de transferência")
    ap.add_argument("--arquivo", metavar="LISTA.json", help="lê a lista deste arquivo (apagado ao fim)")
    a = ap.parse_args()
    if a.arquivo:
        p = Path(a.arquivo)
        bruto = p.read_text(encoding="utf-8-sig")
        p.unlink(missing_ok=True)
    elif a.clip:
        bruto = _le_clipboard()
    else:
        ap.print_help()
        return 0
    try:
        lista = json.loads(bruto)
    except Exception:
        print("BofA: área de transferência sem a lista (rode bofa_chrome_copia.js antes)", file=sys.stderr)
        return 2
    erros = lista.get("erros") or []
    if any("login" in e for e in erros):
        print("BofA: a aba do Mercury caiu no login — entre de novo no Chrome", file=sys.stderr)
        try:
            from fontes import quedas
            quedas.registra("bofa", "BofA", "entrar no Mercury (markets.ml.com) no Chrome")
        except Exception:
            pass
        return 3
    novos = registrar(lista)
    est = _carrega(ESTADO, {})
    est["ultima_execucao"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    _grava(ESTADO, est)
    print(f"BofA: {len(novos)} relatório(s) novo(s) de {len(lista.get('itens', []))} listado(s)"
          + (f" · erros: {'; '.join(erros)}" if erros else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
