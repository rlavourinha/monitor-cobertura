"""Trava entre as rotinas locais que fazem commit + push no repositório (vigia de 5 em 5 min, alerta de documentos de 10
em 10 min). Em 30/11/2026 as duas rodaram juntas e uma deixou .git/rebase-merge pendurado. Arquivo criado com O_EXCL;
trava com mais de 5 min é considerada abandonada (processo morto) e é retomada.

    from fontes.trava_git import trava
    with trava("vigia") as ok:
        if ok: ...publica...
"""
from __future__ import annotations

import os
import time
from contextlib import contextmanager

import config

ARQ = config.RAIZ / ".git" / "monitor-publica.lock"
VELHA_S = 300
INDEX_LOCK = config.RAIZ / ".git" / "index.lock"
INDEX_VELHO_S = 900


def limpa_index_lock() -> str:
    """11/12/2026: um .git/index.lock de 10/12 16:44 (git morto no meio) travou toda publicação por ~20 h, e cada rodada
    falhava calada. As operações de git daqui duram segundos: lock com mais de 15 min não é de nenhum git vivo.
    Apaga o velho e devolve o que fez (para o log de quem chamou); "" se não havia lock."""
    try:
        idade = time.time() - INDEX_LOCK.stat().st_mtime
    except OSError:
        return ""
    if idade < INDEX_VELHO_S:
        return f"index.lock recente ({idade:.0f}s): outro git em andamento"
    try:
        INDEX_LOCK.unlink()
        return f"index.lock velho ({idade / 60:.0f} min) apagado"
    except OSError as e:
        return f"index.lock velho ({idade / 60:.0f} min) NÃO apagado: {e}"


@contextmanager
def trava(quem: str, espera_s: int = 90):
    fim = time.time() + espera_s
    pegou = False
    while True:
        try:
            fd = os.open(str(ARQ), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"{quem} {os.getpid()} {time.strftime('%Y-%m-%d %H:%M:%S')}".encode())
            os.close(fd)
            pegou = True
            break
        except FileExistsError:
            try:
                if time.time() - ARQ.stat().st_mtime > VELHA_S:
                    ARQ.unlink()
                    continue
            except FileNotFoundError:
                continue
            if time.time() > fim:
                break
            time.sleep(3)
    try:
        yield pegou
    finally:
        if pegou:
            try:
                ARQ.unlink()
            except FileNotFoundError:
                pass
