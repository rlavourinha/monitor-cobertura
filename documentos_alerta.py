"""Alerta de documentos regulatórios da cobertura (fato relevante, comunicado, aviso, atas, resultado; 8-K/6-K/10-Q...)
por Telegram, de 10 em 10 min. Usa fontes/documentos.py (RAD/ENET em tempo real + SEC; IPE do dados abertos 1x/dia).

Criado em 30/11/2026: o fato relevante da Porto ("Investimento na Porto Saúde", RAD 06:47) só chegou pelo UBS, porque o
coletor de documentos estava pronto no branch e nunca foi ligado.

    python documentos_alerta.py            # rodada rápida (RAD + SEC)
    python documentos_alerta.py --ipe      # rodada completa (inclui o índice IPE do dados abertos, pesado)
    python documentos_alerta.py --teste    # mostra o que mandaria, sem Telegram

1ª rodada (sem ledger): semeia em silêncio e só alerta o que foi entregue hoje.
Só alerta documento de hoje ou de ontem; documento antigo que aparece tarde (IPE atrasado) entra no ledger calado.
Se o RAD não responder para nenhuma empresa em 3 rodadas seguidas, avisa uma vez por dia (não confiar em silêncio).
"""
from __future__ import annotations

import argparse
import html
import json
import sys
from datetime import date, datetime, time, timedelta

import config
from fontes import documentos as D

ESTADO = config.DATA / "documentos_alerta_estado.json"
# Com som; o resto vai silencioso (atas, editais, avisos de resultado, 10-Q/424B...)
COM_SOM = {"Fato Relevante", "Comunicado ao Mercado", "Aviso aos Acionistas"}
SEC_COM_SOM = ("8-K", "6-K", "SC 13D")


def _carrega(p, padrao):
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else padrao
    except (OSError, ValueError):
        return padrao


def _som(d: dict) -> bool:
    if d.get("ambiente") == "CVM":
        return d.get("categoria") in COM_SOM
    return any((d.get("form") or "").upper().startswith(f) for f in SEC_COM_SOM)


def _linha(d: dict) -> str:
    quando = (d.get("data") or "")[8:10] + "/" + (d.get("data") or "")[5:7] + (f" {d['hora']}" if d.get("hora") else " (sem hora)")
    tipo = d.get("categoria") if d.get("ambiente") == "CVM" else f'SEC · {d.get("form") or ""}'
    link = d.get("link") or ""
    titulo = html.escape(d.get("titulo") or "(sem título)")
    tt = f'<a href="{html.escape(link, quote=True)}">{titulo}</a>' if D._link_ok(link) else titulo
    return f"<b>{html.escape(d.get('ticker') or '?')}</b> · {html.escape(tipo or '')} · {quando}\n{tt}"


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Alerta de documentos CVM/SEC da cobertura.")
    ap.add_argument("--ipe", action="store_true", help="inclui o índice IPE do dados abertos (rodada completa)")
    ap.add_argument("--teste", action="store_true", help="não manda Telegram")
    a = ap.parse_args()

    semente = not D.LEDGER.exists()
    resumo = D.atualiza(ipe=a.ipe or semente)
    novos = D.carrega_novos()
    hoje = date.today()
    recentes = {hoje.isoformat()} if semente else {hoje.isoformat(), (hoje - timedelta(days=1)).isoformat()}
    alerta = [d for d in novos if (d.get("data") or "") in recentes]
    print(f"{datetime.now():%Y-%m-%d %H:%M} {resumo} · RAD {D.RAD_STATUS} · alerta {len(alerta)}"
          + (" · SEMENTE" if semente else ""))

    from fontes import telegram
    est = _carrega(ESTADO, {})
    # saúde do RAD: 3 rodadas seguidas sem nenhuma empresa respondida = aviso (1x/dia)
    if D.RAD_STATUS.get("empresas") and not D.RAD_STATUS.get("ok"):
        est["rad_falhas"] = est.get("rad_falhas", 0) + 1
    else:
        est["rad_falhas"] = 0
    if est["rad_falhas"] >= 3 and est.get("aviso_rad") != hoje.isoformat() and not a.teste:
        if telegram.enviar("<b>Documentos CVM</b> · o RAD da CVM não respondeu em 3 rodadas seguidas; "
                           "fatos relevantes podem estar passando sem alerta."):
            est["aviso_rad"] = hoje.isoformat()

    for grupo, som in ((sorted([d for d in alerta if _som(d)], key=lambda d: (d.get("data"), d.get("hora") or "")), True),
                       (sorted([d for d in alerta if not _som(d)], key=lambda d: (d.get("data"), d.get("hora") or "")), False)):
        if not grupo:
            continue
        msg = ("<b>Documentos da cobertura</b> (CVM/SEC)\n\n" if som else "<b>Documentos da cobertura</b> · rotina\n\n") \
            + "\n\n".join(_linha(d) for d in grupo)
        if a.teste:
            print(("[com som]\n" if som else "[silencioso]\n") + msg)
        elif not telegram.enviar(msg, silencioso=not som):
            print(f"  telegram falhou: {telegram.ultimo_erro}", file=sys.stderr)
            # devolve ao ledger como não visto, para tentar de novo na próxima rodada
            led = D._carrega_ledger()
            for d in grupo:
                led.pop(d["id"], None)
            D.LEDGER.write_text(json.dumps(led, ensure_ascii=False, indent=0), encoding="utf-8")

    # 12/12/2026: quem vigia o verificador. saude_rotinas roda de hora em hora (06:35-23:35); se parasse, só o quadro do
    # celular acusava. Avisa quando ele está parado há mais de 2h30 E esta rotina já viu isso há 70 min (laptop acordado).
    try:
        agora = datetime.now()
        u = datetime.fromisoformat(_carrega(config.DATA / "saude_ultima.json", {}).get("hora"))
        if agora - u > timedelta(hours=2, minutes=30) and time(8, 30) < agora.time() < time(23, 50):
            desde = datetime.fromisoformat(est.setdefault("saude_parado_visto", agora.isoformat(timespec="minutes")))
            if agora - desde >= timedelta(minutes=70) and est.get("aviso_saude") != hoje.isoformat() and not a.teste:
                if telegram.enviar(f"⚠️ <b>Rotinas do screening</b>\n• o verificador de saúde não roda desde {u:%d/%m %H:%M}. "
                                   "Os avisos de sessão caída e de site parado dependem dele.", urgente=True):
                    est["aviso_saude"] = hoje.isoformat()
        else:
            est.pop("saude_parado_visto", None)
    except (TypeError, ValueError):
        pass

    est["ultima"] = datetime.now().isoformat(timespec="seconds")
    est["rad"] = D.RAD_STATUS
    # 11/12/2026: a SEC não tinha contagem; se bloqueasse todas as consultas, 8-K/6-K paravam de chegar sem aviso.
    # saude_rotinas avisa com 3 rodadas seguidas sem nenhuma empresa respondida.
    est["sec"] = D.SEC_STATUS
    est["sec_falhas"] = est.get("sec_falhas", 0) + 1 if D.SEC_STATUS.get("empresas") and not D.SEC_STATUS.get("ok") else 0
    if a.ipe:                              # 1x/dia (07:05): aba Recompra (tesouraria ITR/DFP + programas; Opus só se houver doc novo)
        try:
            import recompra_cobertura, recompra_programas, recompra_diaria
            est["recompra"] = (recompra_cobertura.atualiza() + " | " + recompra_programas.atualiza()
                               + " | " + recompra_diaria.atualiza())          # execução diária (formulários VLMO individuais)
        except Exception as e:
            est["recompra"] = f"erro: {e}"
        try:                               # 09/12/2026: recompra das globais (SEC); Opus só se houver arquivamento novo
            import recompra_globais
            est["recompra_globais"] = recompra_globais.atualiza()
        except Exception as e:
            est["recompra_globais"] = f"erro: {e}"
        try:                               # NTN-B: o runner do GitHub não baixa o CSV do Tesouro (30/11/2026); o laptop calcula
            import tesouro_local
            est["tesouro"] = tesouro_local.atualiza()
        except Exception as e:
            est["tesouro"] = f"erro: {e}"
    # 09/12/2026: formulário individual da CVM 44 novo no RAD (Itaú às 08:39) -> recompra diária na hora, não só às 07:05
    vlmo_novo = {d["ticker"] for d in novos if d.get("fonte") == "rad" and "Negociados e Detidos" in (d.get("categoria") or "")
                 and "Individual" in (d.get("titulo") or "")}
    if vlmo_novo and not a.ipe:
        try:
            import recompra_diaria
            est["recompra_rad"] = f"{datetime.now():%d/%m %H:%M} {sorted(vlmo_novo)}: " + recompra_diaria.atualiza(rad_tks=vlmo_novo)
        except Exception as e:
            est["recompra_rad"] = f"erro: {e}"
    try:                                   # lucro por casa (aba Cobertura): Opus lê só versão NOVA de modelo MS/GS/UBS, até 2 por rodada
        from fontes import lucro_modelos
        est["lucro_modelos"] = lucro_modelos.atualiza(max_novos=2)
    except Exception as e:
        est["lucro_modelos"] = f"erro: {e}"
    try:                                   # aba Notícias do celular (cifrada); falha aqui não pode derrubar o alerta
        import pesquisa_cifrada
        est["pesquisa"] = pesquisa_cifrada.atualiza()
    except Exception as e:
        est["pesquisa"] = f"erro: {e}"
    if not a.teste:
        from fontes.trava_git import trava
        with trava("documentos") as ok:              # não publicar junto com o vigia (30/11: rebase pendurado)
            est["publicar"] = publicar() if ok else "trava ocupada (vigia publicando); fica para a próxima"
        if est["publicar"] in ("push ok", "sem mudança"):    # saude_rotinas avisa se isto ficar velho (publicação parada)
            est["publicar_ok"] = datetime.now().isoformat(timespec="minutes")
    ESTADO.write_text(json.dumps(est, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


def publicar() -> str:
    """Commit + push de data/documentos_recentes.json quando mudou: o push dispara o build do site (aba CVM do celular).
    Mesmo roteiro do vigia (pull --rebase --autostash favorecendo o local). Se falhar (ex.: index.lock do vigia), o arquivo
    continua modificado e a próxima rodada tenta de novo."""
    import subprocess
    raiz = str(config.RAIZ)
    arqs = [D.RECENTES, config.DATA / "pesquisa_cifrada.json",      # aba CVM e aba Notícias (cifrada) do celular
            config.DATA / "recompra_cobertura.json", config.DATA / "recompra_programas.json",   # aba Recompra
            config.DATA / "recompra_diaria.json", config.DATA / "recompra_globais.json",
            config.DATA / "tesouro_ntnb.json", config.DATA / "curva_tesouro.json"]          # NTN-B calculada no laptop
    arqs += [config.DATA / "agenda.json", config.DATA / "lafora.json"]   # 04/12/2026: aba Agenda e card "Lá fora" da Main
    arqs += [config.DATA / "cobertura_web_cifrada.json"]                 # 11/12/2026: tabela comparativa da cobertura na versão web (cifrada)

    def git(*args):
        # 11/12/2026: utf-8, não cp1252. Com o caminho "Área" na mensagem de erro do git, a leitura quebrava e o motivo
        # sumia ("commit falhou: "); um index.lock velho de 10/12 16:44 travou a publicação por ~20 h sem dizer por quê.
        return subprocess.run(["git", *args], cwd=raiz, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=120)

    rels = []
    for p in arqs:
        if not p.exists():
            continue
        rel = str(p.relative_to(config.RAIZ))
        if git("ls-files", "--error-unmatch", rel).returncode != 0 or git("diff", "--quiet", "HEAD", "--", rel).returncode != 0:
            rels.append(rel)
    img = config.DATA / "pesquisa_img"              # 08/12/2026: gráficos cifrados da aba Notícias (novos e apagados)
    if img.exists() and (git("status", "--porcelain", "--", str(img.relative_to(config.RAIZ))).stdout or "").strip():
        rels.append(str(img.relative_to(config.RAIZ)))
    if not rels:
        return "sem mudança"
    from fontes.trava_git import limpa_index_lock
    lk = limpa_index_lock()                 # 11/12/2026: lock de git morto travou a publicação por ~20 h
    if lk:
        print(f"  git: {lk}")
    # 07/12/2026: de 06/12 19:20 a 07/12 09:11 nada publicou: sobrou .git/rebase-merge só com o arquivo "autostash" (rebase
    # que terminou sem limpar a pasta) e esta checagem tomava a sobra por rebase em andamento. Rebase de verdade tem
    # head-name; sem ele, guarda o stash numa ref (refs/backup/...) e apaga a sobra.
    for nome in ("rebase-merge", "rebase-apply"):
        d = config.RAIZ / ".git" / nome
        if not d.exists():
            continue
        if (d / "head-name").exists():
            return "repo em rebase (vigia); fica para a próxima"
        import shutil
        auto = d / "autostash"
        if auto.exists() and auto.read_text().strip():
            git("update-ref", f"refs/backup/autostash-{datetime.now():%Y%m%d-%H%M%S}", auto.read_text().strip())
        shutil.rmtree(d, ignore_errors=True)
    git("add", *rels)
    c = git("commit", "-q", "-m", f"documentos: CVM/SEC e notícias (cifradas) {datetime.now():%Y-%m-%d %H:%M}", "--", *rels)
    if c.returncode != 0:
        return f"commit falhou: {(c.stderr or c.stdout).strip()[:120]}"
    def resolve_autostash():
        # volta do autostash conflitou num JSON gerado (30/11: data/estado.json): fica a versão do repositório, solta o stash
        st = git("status", "--porcelain").stdout or ""
        uu = [ln[3:].strip() for ln in st.splitlines() if ln[:2] in ("UU", "AA", "DU", "UD")]
        if uu:
            git("checkout", "HEAD", "--", *uu)
            git("reset", "-q")
            git("stash", "drop", "-q")

    pull = git("pull", "--rebase", "--autostash", "-X", "theirs", "-q", "origin", "main")
    resolve_autostash()
    if pull.returncode != 0 and "would be overwritten" in (pull.stderr or ""):
        # cache criado aqui que o GitHub passou a versionar (30/11: data/ettj/2026-11-27.json): apaga a cópia local e repete
        for ln in pull.stderr.splitlines():
            ln = ln.strip()
            if ln and not ln.startswith(("error", "Please", "Aborting", "fatal", "warning")) and (config.RAIZ / ln).is_file():
                (config.RAIZ / ln).unlink()
        pull = git("pull", "--rebase", "--autostash", "-X", "theirs", "-q", "origin", "main")
        resolve_autostash()
    if pull.returncode != 0:
        git("rebase", "--abort")
        return f"pull falhou: {pull.stderr.strip()[-160:]}"
    push = git("push", "-q", "origin", "main")
    return "push ok" if push.returncode == 0 else f"push falhou: {push.stderr.strip()[:120]}"


if __name__ == "__main__":
    raise SystemExit(main())
