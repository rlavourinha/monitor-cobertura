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


# 08/12/2026 (pedido dele): gráficos dos blocos no celular. Cada imagem vira um arquivo próprio em data/pesquisa_img/,
# cifrado com a mesma senha (chave PBKDF2 derivada UMA vez com o sal de chave.json), em WebP ~760 px. Nome = hash do
# PNG original: cada imagem é gravada e commitada uma vez só (o JSON do texto é recifrado toda hora; imagem dentro dele
# incharia o repositório). Fonte: o .html da edição, que já traz os PNGs embutidos na ordem dos blocos.
IMG = config.DATA / "pesquisa_img"
_CHAVE_IMG: dict = {}


def _chave_img(senha: str) -> tuple[bytes, dict]:
    """(chave AES, {"sal","iter"}). Sal fixo em chave.json; senha trocada (verificador não bate) -> apaga as imagens."""
    if "k" in _CHAVE_IMG:
        return _CHAVE_IMG["k"], _CHAVE_IMG["pub"]
    IMG.mkdir(parents=True, exist_ok=True)
    arq = IMG / "chave.json"
    try:
        pub = json.loads(arq.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pub = {}
    if pub.get("iter") != ITER or not pub.get("sal"):
        pub = {"sal": base64.b64encode(os.urandom(16)).decode("ascii"), "iter": ITER}
    k = hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"), base64.b64decode(pub["sal"]), ITER, dklen=32)
    verif = hashlib.sha256(b"verif" + k).hexdigest()[:16]          # local (gitignored), não vai ao site
    try:
        est = json.loads(ESTADO.read_text(encoding="utf-8")) if ESTADO.exists() else {}
    except (OSError, ValueError):
        est = {}
    if est.get("img_verif") not in (None, verif) or not arq.exists():
        for f in IMG.glob("*.bin"):
            f.unlink()
        arq.write_text(json.dumps(pub), encoding="utf-8")
    _CHAVE_IMG.update(k=k, pub=pub, verif=verif)
    return k, pub


def _pngs_da_edicao(json_arq: Path, n: int) -> list[str | None]:
    """PNG (base64) de cada bloco, tirado do .html da edição (leitura._html: uma <section> por bloco, na ordem)."""
    h = json_arq.with_suffix(".html")
    if not h.exists():
        return [None] * n
    secs = h.read_text(encoding="utf-8").split("<section>")[1:]
    out = []
    for s in secs[:n]:
        m = re.search(r'data:image/png;base64,([A-Za-z0-9+/=]+)', s.split("</section>")[0])
        out.append(m.group(1) if m else None)
    return out + [None] * (n - len(out))


def _img_id(png_b64: str, senha: str) -> str | None:
    """Grava data/pesquisa_img/<id>.bin (iv || AES-GCM(WebP)) se ainda não existe; devolve o id."""
    iid = hashlib.sha256(png_b64.encode("ascii")).hexdigest()[:20]
    arq = IMG / f"{iid}.bin"
    if arq.exists():
        return iid
    try:
        import io
        from PIL import Image
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        im = Image.open(io.BytesIO(base64.b64decode(png_b64))).convert("RGB")
        if im.width > 760:
            im = im.resize((760, round(im.height * 760 / im.width)), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "WEBP", quality=74, method=6)
        k, _ = _chave_img(senha)
        iv = os.urandom(12)
        arq.write_bytes(iv + AESGCM(k).encrypt(iv, buf.getvalue(), None))
        return iid
    except Exception as e:
        print(f"  imagem não cifrada: {e!r}", file=sys.stderr)
        return None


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
        d["_arq"] = a
        out.append((dia, base, d, a.stat().st_mtime))
    out.sort(key=lambda x: (x[0], x[3]), reverse=True)          # dia mais novo primeiro; dentro do dia, a rodada mais recente primeiro
    return [(dia, ed, d) for dia, ed, d, _ in out]


def conteudo(senha: str | None = None, usadas: set | None = None) -> str:
    """HTML (só tags simples) que vai cifrado. Com senha: cada bloco com gráfico ganha <img data-img=id> (o celular baixa e
    decifra data/pesquisa_img/<id>.bin quando a edição abre)."""
    eds = _edicoes()
    if not eds:
        return '<p class="nota">Nenhuma leitura salva nos últimos dias.</p>'
    partes, dia_ant = [], None
    for i, (dia, ed, d) in enumerate(eds):
        if dia != dia_ant:
            partes.append(f'<h3 class="sub dia">{dia[8:10]}/{dia[5:7]}</h3>')
            dia_ant = dia
        bls = d.get("blocos") or []
        pngs = _pngs_da_edicao(d["_arq"], len(bls)) if senha else [None] * len(bls)
        ids = [_img_id(p, senha) if p else None for p in pngs]
        if usadas is not None:
            usadas.update(x for x in ids if x)
        blocos = "".join(f'<div class="nb"><div class="nt">{_limpa(b.get("titulo"))}</div><div class="nx">{_limpa(b.get("texto"))}</div>'
                         + (f'<img class="ng" data-img="{iid}" alt="">' if iid else "") + '</div>'
                         for b, iid in zip(bls, ids))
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
        Dcob = cobertura_card.dados()
        cob = cobertura_card.html_card(Dcob)
    except Exception as e:
        Dcob = None
        cob = f'<p class="nota">Card da cobertura falhou: {html.escape(str(e)[:160])}</p>'
    senha = _senha()
    if Dcob:                               # 11/12/2026: tabela comparativa da versão web, mesmos dados e mesma senha (cobertura_web.py)
        try:
            import cobertura_web
            print(f"  cobertura web: {cobertura_web.atualiza(Dcob, senha, agora, forcar)}")
        except Exception as e:
            print(f"  cobertura web falhou: {str(e)[:160]}")
    usadas: set = set()
    _, pub_img = _chave_img(senha)
    texto = quadro + conteudo(senha, usadas) + "<!--COB-->" + cob
    for f in IMG.glob("*.bin"):                  # fora da janela de 3 dias: sai do site
        if f.stem not in usadas:
            f.unlink()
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
    doc["img"] = pub_img                          # sal e iterações da chave das imagens (públicos; a senha não)
    SAIDA.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    ESTADO.write_text(json.dumps({"hash": h, "quando": agora.isoformat(timespec="seconds"), "img_verif": _CHAVE_IMG.get("verif")}),
                      encoding="utf-8")
    return (f"recifrado ({len(texto) // 1024} KB de texto, {len(eds)} edições, {len(usadas)} gráficos, "
            f"rotinas: {n_i} intervir / {n_a} atenção)")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(atualiza("--forcar" in sys.argv))
