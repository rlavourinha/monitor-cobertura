"""Coletor de relatórios novos do portal BTG Research (btgpactual.com/research).

    python btg_relatorios.py --login          # 1ª vez (ou quando a sessão expirar): abre janela, você faz login, fecha sozinho
    python btg_relatorios.py                  # rotina: lista os últimos 100, baixa os novos (PDF + texto), avisa no Telegram
    python btg_relatorios.py --dias 7 --max 60

O que grava (data/btg/, fora do git):
    pdf/<id>.pdf, txt/<id>.txt      relatório e texto extraído (pypdf)
    indice.json                     {id: {data, empresa, titulo, analista, rating, kb, paginas, chars, destaque, coletado}}
    novos.json                      os relatórios encontrados NESTA passada (a leitura na nuvem/sessão parte daqui)
Se existir o repositório privado ../btg-research (git), copia índice + textos novos para lá e faz push — é o que a
rotina na nuvem "BTG · leitura" lê. Agendamento: agendar_btg.ps1 (07:40, 12:40 e 18:40 em dias úteis).
"""
from __future__ import annotations

import argparse
import io
import json
import re
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta

import config
from fontes import btg, telegram, escopo

DIR = config.DATA / "btg"
PDF, TXT = DIR / "pdf", DIR / "txt"
ANEXOS = DIR / "anexos"          # planilhas que o portal publica na mesma lista (LatAm Valuation Summary, BRAVE...)
INDICE, NOVOS, ESTADO = DIR / "indice.json", DIR / "novos.json", DIR / "estado.json"
ESPELHO = config.RAIZ.parent / "btg-research"          # repo privado opcional (lido pela rotina na nuvem)

# O que merece estrela no aviso: cobertura, carteira 10SIM, estratégia/macro Brasil, setores acompanhados.
DESTAQUE = escopo.destaque_rx()   # escopo = cobertura.json + setores dela + macro Brasil (fontes/escopo.py, 27/11/2026)
EXCLUI = re.compile(r"FIBRA|Mexico|Mexican|Chile|Argentin|Colombia|Peru", re.I)     # relatórios de outros países nunca são destaque
MAX_PAGINAS = 1000   # sem corte por página: a leitura corta nos avisos legais (fontes/recorte.py)


def _limpa(s: str | None) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def texto_pdf(dados: bytes) -> tuple[str, int]:
    from pypdf import PdfReader
    r = PdfReader(io.BytesIO(dados))
    n = len(r.pages)
    partes = []
    for i, pg in enumerate(r.pages[:MAX_PAGINAS]):
        try:
            t = pg.extract_text() or ""
        except Exception:
            t = ""
        partes.append(f"[página {i + 1}]\n{t.strip()}")
    txt = re.sub(r"\n{3,}", "\n\n", "\n\n".join(partes))
    return txt, n


def _carrega(arq, padrao):
    return json.loads(arq.read_text(encoding="utf-8")) if arq.exists() else padrao


def _grava(arq, obj):
    arq.parent.mkdir(parents=True, exist_ok=True)
    arq.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def aviso_sessao() -> None:
    """Sessão do portal expirou: avisa uma vez por dia."""
    try:                                   # 01/12/2026: registro central de quedas (saúde repete com som às 06:35)
        from fontes import quedas
        quedas.registra("btg", "BTG", "python btg_relatorios.py --login")
    except Exception:
        pass
    est = _carrega(ESTADO, {})
    hoje = date.today().isoformat()
    print("sessão do portal BTG expirada: rode `python btg_relatorios.py --login`", file=sys.stderr)
    if est.get("aviso_sessao") != hoje and telegram.disponivel():
        telegram.enviar(urgente=True, texto="<b>BTG Research</b> · a sessão do portal expirou. No laptop: <code>python btg_relatorios.py --login</code>")
        est["aviso_sessao"] = hoje
        _grava(ESTADO, est)


def espelhar(novos: list[dict]) -> bool:
    """Copia índice, novos.json e os textos novos para o repo privado ../btg-research e faz push."""
    if not (ESPELHO / ".git").exists():
        return False
    (ESPELHO / "txt").mkdir(exist_ok=True)
    shutil.copy2(INDICE, ESPELHO / "indice.json")
    shutil.copy2(NOVOS, ESPELHO / "novos.json")
    for m in novos:
        src = TXT / f"{m['id']}.txt"
        if src.exists():
            shutil.copy2(src, ESPELHO / "txt" / src.name)
    def git(*a):
        return subprocess.run(["git", *a], cwd=str(ESPELHO), capture_output=True, text=True, timeout=180)
    git("add", "-A")
    if git("diff", "--cached", "--quiet").returncode == 0:
        return True
    git("commit", "-q", "-m", f"btg: {len(novos)} relatórios novos {datetime.now():%Y-%m-%d %H:%M}")
    git("pull", "--rebase", "-q", "origin", "main")
    r = git("push", "-q", "origin", "main")
    if r.returncode:
        print(f"push do espelho falhou: {r.stderr.strip()[:200]}", file=sys.stderr)
    return r.returncode == 0


def avisar(novos: list[dict]) -> None:
    if not novos or not telegram.disponivel():
        return
    ordem = sorted(novos, key=lambda m: (not m["destaque"], m["data"]), reverse=False)
    linhas = []
    for m in ordem[:20]:
        est = "⭐ " if m["destaque"] else "• "
        linhas.append(f"{est}<b>{m['empresa']}</b> — {m['titulo']} <i>({m['analista']})</i>")
    if len(novos) > 20:
        linhas.append(f"… e mais {len(novos) - 20}")
    dez = [m for m in novos if "10SIM" in m["titulo"].upper()]
    cab = f"<b>BTG Research</b> · {len(novos)} relatório(s) novo(s)"
    if dez:
        cab += " · <b>10SIM novo!</b>"
    telegram.enviar(cab + "\n" + "\n".join(linhas))


def _meta(d: dict) -> dict:
    """Metadados a partir de um item da lista do portal (campos da API ou os curtos {id,d,co,t,an,rating,kb})."""
    id_ = int(d.get("document_id") or d["id"])
    meta = {"id": id_, "data": (d.get("publish_date") or d.get("d") or d.get("data") or "")[:10],
            "empresa": _limpa(d.get("company_sector") or d.get("co") or d.get("empresa")),
            "titulo": _limpa(d.get("title") or d.get("t") or d.get("titulo")),
            "analista": _limpa(d.get("main_analyst") or d.get("an") or d.get("analista")), "rating": d.get("rating"),
            "kb": int(d.get("file_size") or d.get("kb") or 0), "paginas": None, "chars": 0, "erro": None,
            "coletado": datetime.now().strftime("%Y-%m-%d %H:%M")}
    if d.get("arquivo"):                     # planilha guardada em anexos/ (12/12/2026)
        meta["arquivo"] = d["arquivo"]
    chave = meta["empresa"] + " " + meta["titulo"]
    meta["destaque"] = escopo.destaque(chave) and not EXCLUI.search(chave)   # diários entram desde 02/12/2026
    return meta


def modo_novos(arq: str, dias: int) -> int:
    """Modo Chrome (sessão do Claude): recebe a lista do portal em JSON e imprime os novos, destaque primeiro."""
    lista = json.loads(open(arq, encoding="utf-8").read())
    indice = _carrega(INDICE, {})
    limite = (date.today() - timedelta(days=dias)).isoformat()
    novos = [_meta(d) for d in lista if str(d.get("document_id") or d.get("id")) not in indice]
    novos = [m for m in novos if m["data"] >= limite]
    novos.sort(key=lambda m: (not m["destaque"], m["data"]))
    print(json.dumps([{k: m[k] for k in ("id", "data", "empresa", "titulo", "analista", "rating", "kb", "destaque")} for m in novos],
                     ensure_ascii=False, indent=0))
    return 0


def modo_conhecidos(dias: int) -> int:
    """Modo Chrome: imprime os ids já indexados com data recente (para o JS da lista devolver só os novos)."""
    indice = _carrega(INDICE, {})
    limite = (date.today() - timedelta(days=dias + 4)).isoformat()
    print(json.dumps(sorted(int(k) for k, m in indice.items() if m.get("data", "") >= limite)))
    return 0


MARCA = re.compile(r"<<<BTG (\d{3,8})>>>\n")


def modo_clip(arquivo: str | None = None) -> int:
    """Modo Chrome: blocos '<<<BTG id>>>\\ntexto' vindos da área de transferência (padrão) ou de um arquivo (--arquivo,
    quando o clipboard falha: tela bloqueada, Chrome sem foco); grava txt/<id>.txt e imprime os ids gravados."""
    if arquivo:
        import pathlib
        bruto = pathlib.Path(arquivo).read_text(encoding="utf-8")
        tmp = DIR / "_nao_apagar"
    else:
        tmp = DIR / "_clip.txt"
        ps = f"[IO.File]::WriteAllText('{tmp}', [string](Get-Clipboard -Raw), [Text.Encoding]::UTF8)"
        _r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=60)
        if _r.returncode:                    # 12/12/2026: falha na leitura passava como "nada novo"
            print(f"  área de transferência: PowerShell saiu com código {_r.returncode}: {_r.stderr.strip()[:160]}", file=sys.stderr)
        bruto = tmp.read_text(encoding="utf-8") if tmp.exists() else ""
    partes = MARCA.split(bruto)          # ['', id1, txt1, id2, txt2, ...]
    n = 0
    for i in range(1, len(partes) - 1, 2):
        id_, txt = partes[i], partes[i + 1].strip()
        if txt:
            TXT.mkdir(parents=True, exist_ok=True)
            (TXT / f"{id_}.txt").write_text(txt, encoding="utf-8")
            n += 1
            print(f"  {id_}: {len(txt)} chars")
    tmp.unlink(missing_ok=True)
    print(f"{n} textos gravados da área de transferência")
    return 0 if n else 1


def modo_registrar(arq: str, sem_telegram: bool, sem_espelho: bool) -> int:
    """Modo Chrome: recebe a lista de metadados dos novos (texto já gravado em txt/<id>.txt quando houver) e fecha a passada."""
    metas = json.loads(open(arq, encoding="utf-8").read())
    indice = _carrega(INDICE, {})
    novos = []
    for d in metas:
        m = _meta(d)
        t = TXT / f"{m['id']}.txt"
        if t.exists():
            txt = t.read_text(encoding="utf-8")
            m["chars"] = len(txt)
            m["paginas"] = d.get("paginas") or (txt.count("[página ") or None)
        indice[str(m["id"])] = m
        novos.append(m)
    _grava(INDICE, indice)
    _grava(NOVOS, {"hora": datetime.now().strftime("%Y-%m-%d %H:%M"), "novos": novos})
    if novos and not sem_telegram:
        avisar(novos)
    if novos and not sem_espelho:
        espelhar(novos)
    print(f"{len(novos)} registrados ({sum(1 for m in novos if m['chars'])} com texto); índice com {len(indice)}")
    return 0


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")      # as saídas JSON (--novos, --conhecidos) vão para arquivo via redirecionamento
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--login", action="store_true", help="abre janela para você fazer login no portal")
    ap.add_argument("--novos", metavar="LISTA.json", help="modo Chrome: lista do portal -> imprime os novos")
    ap.add_argument("--registrar", metavar="METAS.json", help="modo Chrome: fecha a passada (índice, novos.json, Telegram, espelho)")
    ap.add_argument("--conhecidos", action="store_true", help="modo Chrome: imprime ids já indexados (recentes)")
    ap.add_argument("--clip", action="store_true", help="modo Chrome: grava os textos que a página copiou para a área de transferência")
    ap.add_argument("--arquivo", metavar="BLOCOS.txt", help="com --clip: lê os blocos deste arquivo em vez da área de transferência")
    ap.add_argument("--dias", type=int, default=3, help="só relatórios publicados nos últimos N dias (padrão 3)")
    ap.add_argument("--max", type=int, default=40, help="máximo de PDFs por passada")
    ap.add_argument("--headed", action="store_true", help="mostra a janela do navegador")
    ap.add_argument("--sem-telegram", action="store_true")
    ap.add_argument("--sem-espelho", action="store_true")
    args = ap.parse_args()

    if args.login:
        return 0 if btg.login_interativo() else 1
    for d in (PDF, TXT):
        d.mkdir(parents=True, exist_ok=True)
    if args.conhecidos:
        return modo_conhecidos(args.dias)
    if args.clip:
        return modo_clip(args.arquivo)
    if args.novos:
        return modo_novos(args.novos, args.dias)
    if args.registrar:
        return modo_registrar(args.registrar, args.sem_telegram, args.sem_espelho)

    indice = _carrega(INDICE, {})
    limite = (date.today() - timedelta(days=args.dias)).isoformat()
    novos: list[dict] = []
    with btg.Portal(headless=not args.headed) as p:
        if not p.abrir_lista():
            # 12/12/2026: desde 11/12 20:00 o portal devolve "Access Denied" ao navegador sem janela. Não é sessão vencida
            # (com janela ela respondia logada), então não registra queda nem manda "a sessão expirou". Saída 7.
            try:
                titulo = p.page.title()
            except Exception:
                titulo = ""
            if "access denied" in titulo.lower():
                print("o portal do BTG barrou o navegador sem janela (Access Denied); a sessão não foi testada. "
                      "Coleta pelo Chrome: btg_rotina.py", file=sys.stderr)
                return 7
            aviso_sessao()
            return 1
        try:                                   # 01/12/2026: sessão ok -> apaga a queda registrada (fontes/quedas.py)
            from fontes import quedas
            quedas.resolve("btg")
        except Exception:
            pass
        docs = p.listar(100)
        cand = [d for d in docs if str(d.get("document_id")) not in indice and (d.get("publish_date") or "")[:10] >= limite]
        print(f"{len(docs)} listados, {len(cand)} novos (últimos {args.dias} dias)")
        for d in sorted(cand, key=lambda d: d["publish_date"])[-args.max:]:       # do mais antigo ao mais novo
            meta = _meta(d)
            id_ = meta["id"]
            try:
                dados = p.pdf(id_)
                if dados[:2] == b"PK":             # planilha: era gravada como .pdf e marcada com erro de leitura (12/12/2026)
                    ANEXOS.mkdir(parents=True, exist_ok=True)
                    (ANEXOS / f"{id_}.xlsx").write_bytes(dados)
                    meta["arquivo"] = f"anexos/{id_}.xlsx"
                    indice[str(id_)] = meta
                    novos.append(meta)
                    print(f"  {meta['data']} planilha {meta['titulo'][:60]} -> anexos/{id_}.xlsx")
                    continue
                (PDF / f"{id_}.pdf").write_bytes(dados)
                txt, n = texto_pdf(dados)
                (TXT / f"{id_}.txt").write_text(f"{meta['empresa']} — {meta['titulo']} ({meta['analista']}, {meta['data']})\n\n{txt}", encoding="utf-8")
                meta["paginas"], meta["chars"] = n, len(txt)
            except Exception as e:
                meta["erro"] = str(e)[:200]
                print(f"  {id_}: {meta['erro']}", file=sys.stderr)
            indice[str(id_)] = meta
            novos.append(meta)
            print(f"  {meta['data']} {meta['empresa'][:40]:40} {meta['titulo'][:60]} ({meta['paginas']} p.)")
    _grava(INDICE, indice)
    _grava(NOVOS, {"hora": datetime.now().strftime("%Y-%m-%d %H:%M"), "novos": novos})
    if not args.sem_telegram:
        avisar(novos)
    if not args.sem_espelho and novos:
        espelhar(novos)
    print(f"{len(novos)} novos; índice com {len(indice)} relatórios")
    return 0


if __name__ == "__main__":
    sys.exit(main())
