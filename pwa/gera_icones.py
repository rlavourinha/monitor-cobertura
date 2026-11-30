"""Ícones do app do Screening (PWA): fundo escuro do tema e uma linha de preço subindo com o último ponto marcado.
Gera pwa/icon-192.png, icon-512.png, apple-touch-icon.png (180) e icon-maskable-512.png (margem de segurança de 20%).
    python pwa/gera_icones.py
"""
from pathlib import Path

from PIL import Image, ImageDraw

AQUI = Path(__file__).resolve().parent
FUNDO, LINHA, PONTO, GRADE = (14, 16, 19), (76, 192, 106), (241, 238, 230), (38, 42, 50)
PTS = [(0.10, 0.70), (0.26, 0.58), (0.40, 0.64), (0.55, 0.42), (0.70, 0.50), (0.86, 0.28)]


def icone(n: int, margem: float = 0.0) -> Image.Image:
    esc = 4                                   # desenha 4x maior e reduz: bordas suaves
    N = n * esc
    im = Image.new("RGB", (N, N), FUNDO)
    d = ImageDraw.Draw(im)
    m = margem * N
    area = N - 2 * m
    for y in (0.35, 0.55, 0.75):              # grade discreta
        yy = m + y * area
        d.line([(m + 0.10 * area, yy), (m + 0.90 * area, yy)], fill=GRADE, width=max(1, int(N * 0.008)))
    xy = [(m + x * area, m + y * area) for x, y in PTS]
    d.line(xy, fill=LINHA, width=int(N * 0.055), joint="curve")
    for x, y in xy[:-1]:
        r = N * 0.0275
        d.ellipse([x - r, y - r, x + r, y + r], fill=LINHA)
    x, y = xy[-1]
    r = N * 0.06
    d.ellipse([x - r, y - r, x + r, y + r], fill=PONTO)
    return im.resize((n, n), Image.LANCZOS)


if __name__ == "__main__":
    icone(192).save(AQUI / "icon-192.png")
    icone(512).save(AQUI / "icon-512.png")
    icone(180).save(AQUI / "apple-touch-icon.png")
    icone(512, margem=0.12).save(AQUI / "icon-maskable-512.png")
    print("ícones gerados em", AQUI)
