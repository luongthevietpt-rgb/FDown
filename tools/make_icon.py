"""Tạo logo.ico / logo.png cho FDown (vẽ giống web/logo.svg)."""
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
S = 512
k = S / 128


def grad(size):
    g = Image.new("RGBA", (size, size))
    px = g.load()
    for y in range(size):
        for x in range(size):
            t = (x + y) / (2 * size)
            px[x, y] = (255, int(160 - 70 * t), int(58 - 58 * t), 255)
    return g


img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle([4 * k, 4 * k, 124 * k, 124 * k], radius=30 * k, fill=(20, 20, 23, 255))
g = grad(S)
# viền cam
m = Image.new("L", (S, S), 0)
md = ImageDraw.Draw(m)
md.rounded_rectangle([4 * k, 4 * k, 124 * k, 124 * k], radius=30 * k, outline=255, width=int(5 * k))
# chữ F
md.rounded_rectangle([34 * k, 28 * k, 90 * k, 40 * k], radius=6 * k, fill=255)
md.rounded_rectangle([34 * k, 28 * k, 48 * k, 81 * k], radius=7 * k, fill=255)
md.rounded_rectangle([34 * k, 54 * k, 82 * k, 66 * k], radius=6 * k, fill=255)
img.paste(g, (0, 0), m)
# mũi tên trắng
d.rounded_rectangle([74 * k, 54 * k, 82 * k, 82 * k], radius=4 * k, fill="white")
d.polygon([(62 * k, 78 * k), (94 * k, 78 * k), (78 * k, 96 * k)], fill="white")
d.rounded_rectangle([34 * k, 100 * k, 96 * k, 107 * k], radius=3.5 * k, fill=(255, 255, 255, 230))

img.save(ROOT / "web" / "logo.png")
img.save(ROOT / "logo.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("OK")
