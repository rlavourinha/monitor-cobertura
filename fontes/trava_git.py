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
