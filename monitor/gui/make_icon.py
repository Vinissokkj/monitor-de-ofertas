"""Gera assets/icon.ico (etiqueta de preço com gráfico). Uso: python -m monitor.gui.make_icon"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent / "assets" / "icon.ico"
SIZES = [16, 24, 32, 48, 64, 128, 256]


def draw(size: int = 256) -> Image.Image:
    s = size / 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # fundo arredondado azul
    d.rounded_rectangle([8 * s, 8 * s, 248 * s, 248 * s], radius=52 * s, fill=(37, 99, 235))
    # etiqueta de preço (branca), inclinada para a esquerda
    tag = [(60 * s, 70 * s), (150 * s, 70 * s), (206 * s, 126 * s), (150 * s, 182 * s),
           (60 * s, 182 * s)]
    d.polygon(tag, fill=(255, 255, 255))
    d.ellipse([160 * s, 116 * s, 180 * s, 136 * s], fill=(37, 99, 235))
    # gráfico descendente (verde) dentro da etiqueta
    pts = [(76 * s, 100 * s), (100 * s, 128 * s), (118 * s, 116 * s), (140 * s, 160 * s)]
    d.line(pts, fill=(5, 150, 105), width=max(1, int(12 * s)), joint="curve")
    r = 8 * s
    x, y = pts[-1]
    d.ellipse([x - r, y - r, x + r, y + r], fill=(5, 150, 105))
    return img


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    big = draw(256)
    big.save(OUT, format="ICO", sizes=[(n, n) for n in SIZES])
    print(f"Ícone gerado em {OUT}")


if __name__ == "__main__":
    main()
