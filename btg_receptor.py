"""Receptor local (WebSocket) para o modo Chrome do coletor BTG.

A página do portal (dirigida pela extensão Claude in Chrome, dentro da sessão do Claude) extrai o texto do PDF com o
pdf.js do próprio portal e manda para cá; este servidor grava em data/btg/txt/<id>.txt. Por que WebSocket: a CSP do
portal (connect-src) bloqueia fetch/XHR para localhost, mas libera `ws:`/`wss:` para qualquer origem.

    python btg_receptor.py            # escuta em ws://127.0.0.1:8766 (só loopback); agendar_receptor.ps1 mantém no ar

Protocolo: o cliente manda um JSON {"id": 122940, "txt": "..."}; resposta "ok <bytes>" ou "erro ...".
           BBA/Bradesco: {"casa": "bba"|"bradesco", "nome": "blocos", "txt": "..."} -> data/<casa>/_recebido/<nome>.txt.
           {"ping": 1} responde "pong".
"""
from __future__ import annotations

import asyncio
import base64
import json
import re
import sys

import config

TXT = config.DATA / "btg" / "txt"
PDF = config.DATA / "btg" / "pdf"
INDICE = config.DATA / "btg" / "indice.json"
PORTA = 8766


async def trata(ws):
    async for msg in ws:
        try:
            d = json.loads(msg)
            if d.get("ping"):
                await ws.send("pong"); continue
            # 12/12/2026: rotina do BTG pelo Chrome do usuário (btg_rotina.py): o portal passou a barrar o navegador sem janela.
            if d.get("btg") == "conhecidos":                       # ids já indexados, para a página baixar só os novos
                try:
                    ids = sorted(int(k) for k in json.loads(INDICE.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    ids = []
                await ws.send(json.dumps(ids)); continue
            if d.get("pdf"):                                       # PDF inteiro em base64 -> data/btg/pdf/<id>.pdf
                id_ = str(d.get("id", ""))
                dados = base64.b64decode(d["pdf"])
                if re.fullmatch(r"\d{3,8}", id_) and dados.startswith(b"PK"):
                    # 12/12/2026: ~6% do que o BTG publica é planilha (LatAm Valuation Summary, BRAVE...). Era recusada
                    # aqui e a rotina tentava de novo a cada rodada; guarda como anexo (padrão do coletor do BofA).
                    (PDF.parent / "anexos").mkdir(parents=True, exist_ok=True)
                    (PDF.parent / "anexos" / f"{id_}.xlsx").write_bytes(dados)
                    print(f"{id_}.xlsx: {len(dados)} bytes", flush=True)
                    await ws.send(f"ok xlsx {len(dados)}"); continue
                if not re.fullmatch(r"\d{3,8}", id_) or not dados.startswith(b"%PDF"):
                    await ws.send("erro: id inválido ou conteúdo que não é PDF nem planilha"); continue
                PDF.mkdir(parents=True, exist_ok=True)
                (PDF / f"{id_}.pdf").write_bytes(dados)
                print(f"{id_}.pdf: {len(dados)} bytes", flush=True)
                await ws.send(f"ok {len(dados)}"); continue
            casa = d.get("casa")
            if casa in ("bba", "bradesco", "btg"):                        # BBA/Bradesco: blocos de texto/listas para os coletores do modo Chrome
                nome = str(d.get("nome", ""))
                txt = d.get("txt") or ""
                if not re.fullmatch(r"[a-z0-9_]{1,40}", nome) or not txt:
                    await ws.send("erro: nome ou txt inválido"); continue
                pasta = config.DATA / casa / "_recebido"; pasta.mkdir(parents=True, exist_ok=True)
                dados = txt.encode("utf-8"); (pasta / f"{nome}.txt").write_bytes(dados)
                print(f"{casa}/{nome}: {len(dados)} bytes", flush=True)
                await ws.send(f"ok {len(dados)}"); continue
            id_ = str(d.get("id", ""))
            txt = d.get("txt") or ""
            if not re.fullmatch(r"\d{3,8}", id_) or not txt:
                await ws.send("erro: id ou txt inválido"); continue
            TXT.mkdir(parents=True, exist_ok=True)
            dados = txt.encode("utf-8")
            (TXT / f"{id_}.txt").write_bytes(dados)
            print(f"{id_}: {len(dados)} bytes", flush=True)
            await ws.send(f"ok {len(dados)}")
        except Exception as e:
            await ws.send(f"erro: {str(e)[:200]}")


async def main():
    import websockets
    print(f"receptor BTG em ws://127.0.0.1:{PORTA} -> {TXT}", flush=True)
    async with websockets.serve(trata, "127.0.0.1", PORTA, max_size=64 * 1024 * 1024,
                                origins=["https://www.btgpactual.com", "https://www.itau.com.br",
                                         "https://bradesco-portal.bluematrix.com", "https://bradescobbi.bluematrix.com"]):
        await asyncio.Future()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)
