"""Aba "Notícias" do celular: digest do sell-side (leituras manhã/noite/extra) e resumo dos jornais, CIFRADOS.

Pedido de 30/11/2026. O m.html é público (GitHub Pages) e research das casas e resumo de jornal pago não podem ir aberto
para site público; por isso o conteúdo vai cifrado (AES-256-GCM, chave PBKDF2-SHA256 da senha, 600 mil iterações) e só é
decifrado no navegador, com a senha que ele digita uma vez no celular. O GitHub nunca vê a senha nem o texto.

Fonte: btg-research/leituras/AAAA-MM-DD-<edição>.json (privado), últimos 3 dias com edição.
Senha: .secrets/pesquisa.txt (gitignored; trocar a senha = editar o arquivo, a próxima rodada recifra).
Saída: data/pesquisa_cifrada.json (versionado, só texto cifrado). Só regrava quando o conteúdo muda.
Roda dentro do alerta de documentos (documentos_alerta.py, 10 em 10 min), que publica o arquivo quando ele muda.

    python pesquisa_cifrada.py            # atualiza se mudou
    python pesquisa_cifrada.py --forcar   # recifra mesmo sem mudança
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import re
import secrets
import sys
from pathlib import Path

import config

LEITURAS = config.RAIZ.parent / "btg-research" / "leituras"
SENHA = config.RAIZ / ".secrets" / "pesquisa.txt"
SAIDA = config.DATA / "pesquisa_cifrada.json"
ESTADO = config.DATA / "pesquisa_cifrada_estado.json"     # gitignored: hash do texto já cifrado
ITER = 600_000
DIAS = 3
# 08/12/2026: madrugada, pré-abertura e ajustes não apareciam no celular (fora desta lista); catch-up por corretora entra
ORDEM = {"madrugada": -2, "pre-abertura": -1, "ajustes-do-dia": 8, "catch-up": 9, "manha": 0, "jornais": 1, "jornais-complemento": 2, "jornais-evento": 3, "extra": 4, "jornais-tarde": 5, "dia": 6, "noite": 7}
NOME = {"madrugada": "Sell-side · madrugada (06h40)", "pre-abertura": "Sell-side · pré-abertura",
        "ajustes-do-dia": "Sell-side · ajustes do dia", "catch-up": "Sell-side · catch-up",
        "manha": "Sell-side · manhã", "jornais": "Jornais · madrugada", "jornais-complemento": "Jornais · complemento (08h)",
        "jornais-tarde": "Jornais · tarde (17h30)",
        "jornais-evento": "Jornais · meio-dia",
        "extra": "Sell-side · extra", "dia": "Sell-side · tarde", "noite": "Sell-side · noite"}


def _limpa(t: str) -> str:
    """Escapa tudo e devolve só <b>, <i> e <br> (o texto vem do pipeline de leitura; nada de HTML arbitrário)."""
    s = html.escape(t or "", quote=False)
    s = re.sub(r"&lt;(/?)(b|i)&gt;", r"<\1\2>", s)
    return re.sub(r"&lt;br\s*/?&gt;|\n", "<br>", s)


def _edicoes() -> list[tuple[str, str, dict]]:
    arqs = sorted(LEITURAS.glob("????-??-??-*.json"))
    dias = sorted({a.name[:10] for a in arqs}, reverse=True)[:DIAS]
    out = []
    for a in arqs:
        dia, ed = a.name[:10], a.stem[11:]
        m = re.fullmatch(r"(.+?)-(\d+)", ed)               # 2ª rodada do dia: 2026-11-30-manha-2 (leitura.enviar, 30/11/2026)
        base, n = (m.group(1), int(m.group(2))) if m and m.group(1) in ORDEM else (ed, 1)
        if ed.startswith("catch-up-"):                       # 2026-12-08-catch-up-ubs(-2): a casa vem no próprio JSON
            base, n = "catch-up", 1
        if dia not in dias or base not in ORDEM:
            continue
        try:
            d = json.loads(a.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        d["_nome"] = (f"{NOME[base]} · {d['casa']}" if base == "catch-up" and d.get("casa") else NOME[base]) + (f" ({n}ª rodada)" if n > 1 else "")
        out.append((dia, base, d, a.stat().st_mtime))
    out.sort(key=lambda x: (x[0], x[3]), reverse=True)          # dia mais novo primeiro; dentro do dia, a rodada mais recente primeiro
    return [(dia, ed, d) for dia, ed, d, _ in out]


def conteudo() -> str:
    """HTML (só tags simples) que vai cifrado."""
    eds = _edicoes()
    if not eds:
        return '<p class="nota">Nenhuma leitura salva nos últimos dias.</p>'
    partes, dia_ant = [], None
    for i, (dia, ed, d) in enumerate(eds):
        if dia != dia_ant:
            partes.append(f'<h3 class="sub dia">{dia[8:10]}/{dia[5:7]}</h3>')
            dia_ant = dia
        blocos = "".join(f'<div class="nb"><div class="nt">{_limpa(b.get("titulo"))}</div><div class="nx">{_limpa(b.get("texto"))}</div></div>'
                         for b in d.get("blocos") or [])
        fora = d.get("fora") or []
        extra = (f'<p class="nota">{len(fora)} notícia(s) fora do escopo, só títulos no WhatsApp.</p>'
                 if ed.startswith("jornais") and fora else "")
        aberto = " open" if i < 1 else ""      # só a edição mais recente aberta (o quadro de rotinas vem antes)
        partes.append(f'<details class="ned"{aberto}><summary>{html.escape(d.get("_nome") or NOME[ed])}<small>{len(d.get("blocos") or [])} itens</small></summary>'
                      f'<p class="ncab">{_limpa(d.get("cabecalho"))}</p>{blocos}{extra}</details>')
    return "".join(partes)


def _senha() -> str:
    if not SENHA.exists():
        SENHA.parent.mkdir(exist_ok=True)
        alfa = "abcdefghjkmnpqrstuvwxyz23456789"
        s = "-".join("".join(secrets.choice(alfa) for _ in range(4)) for _ in range(4))
        SENHA.write_text(s + "\n", encoding="utf-8")
        print(f"senha nova gravada em {SENHA}")
    return SENHA.read_text(encoding="utf-8").strip()


def cifra(texto: str, senha: str) -> dict:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    sal, iv = os.urandom(16), os.urandom(12)
    chave = hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"), sal, ITER, dklen=32)
    ct = AESGCM(chave).encrypt(iv, texto.encode("utf-8"), None)      # ct || tag(16), como o WebCrypto espera
    b = lambda x: base64.b64encode(x).decode("ascii")
    return {"v": 1, "alg": "AES-GCM", "kdf": "PBKDF2-SHA256", "iter": ITER, "sal": b(sal), "iv": b(iv), "ct": b(ct)}


BATIMENTO_MIN = 60    # republica o quadro de rotinas ao menos 1x/h mesmo sem mudança; a página acusa quadro parado após 90 min


def atualiza(forcar: bool = False) -> str:
    from datetime import datetime
    agora = datetime.now()
    try:                                   # quadro "Rotinas" (status_rotinas.py) no topo da aba
        import status_rotinas
        quadro, n_i, n_a = status_rotinas.quadro(agora)
    except Exception as e:
        quadro, n_i, n_a = f'<p class="nota">Quadro das rotinas falhou: {html.escape(str(e)[:120])}</p>', 1, 0
    try:                                   # aba Cobertura (cobertura_card.py), mesma cifra; o navegador separa pelo marcador
        import cobertura_card
        cob = cobertura_card.gera()
    except Exception as e:
        cob = f'<p class="nota">Card da cobertura falhou: {html.escape(str(e)[:160])}</p>'
    texto = quadro + conteudo() + "<!--COB-->" + cob
    senha = _senha()
    h = hashlib.sha256((texto + "\0" + senha).encode("utf-8")).hexdigest()
    try:
        est = json.loads(ESTADO.read_text(encoding="utf-8")) if ESTADO.exists() else {}
    except (OSError, ValueError):
        est = {}
    try:
        velho = (agora - datetime.fromisoformat(est.get("quando"))).total_seconds() > BATIMENTO_MIN * 60
    except (TypeError, ValueError):
        velho = True
    if not forcar and est.get("hash") == h and SAIDA.exists() and not velho:
        return "sem mudança"
    eds = _edicoes()
    doc = cifra(texto.replace("{{CONFERIDO}}", f"{agora:%d/%m %H:%M}"), senha)
    doc["atualizado"] = (f"{eds[0][0]} {NOME[eds[0][1]]}" if eds else "")
    doc["status"] = {"hora": agora.isoformat(timespec="minutes"), "intervir": n_i, "atencao": n_a}   # aberto: só contagens
    SAIDA.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    ESTADO.write_text(json.dumps({"hash": h, "quando": agora.isoformat(timespec="seconds")}), encoding="utf-8")
    return f"recifrado ({len(texto) // 1024} KB de texto, {len(eds)} edições, rotinas: {n_i} intervir / {n_a} atenção)"


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(atualiza("--forcar" in sys.argv))
