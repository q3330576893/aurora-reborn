# -*- coding: utf-8 -*-
"""adgod 启动图标生成器：黑曜石底 + 香槟金 A 字标 + 小皇冠 + 玻璃高光。
用法：python3 tools/make_icon.py [--preview path]
产出 res/mipmap-{mdpi,hdpi,xhdpi,xxhdpi,xxxhdpi}/ic_launcher.png
依赖 Pillow（CI 里 pip install pillow）。
"""
import os
import sys

from PIL import Image, ImageDraw, ImageFilter, ImageFont

S = 2048  # 超采样画布，最后降采样抗锯齿
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DENSITIES = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSerif-Bold.ttf",
    "C:/Windows/Fonts/georgiab.ttf",
    "C:/Windows/Fonts/timesbd.ttf",
]


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def vertical_gradient(size, top, bottom):
    img = Image.new("RGB", (1, size))
    for y in range(size):
        img.putpixel((0, y), lerp(top, bottom, y / max(1, size - 1)))
    return img.resize((size, size))


def gold_gradient(size):
    """香槟金竖向渐变：亮金 -> 古铜金 -> 亮金，金属感。"""
    stops = [(0.0, (255, 240, 190)), (0.35, (232, 200, 116)),
             (0.62, (160, 120, 40)), (0.82, (212, 175, 55)),
             (1.0, (255, 233, 176))]
    img = Image.new("RGB", (1, size))
    for y in range(size):
        t = y / max(1, size - 1)
        for i in range(len(stops) - 1):
            if stops[i][0] <= t <= stops[i + 1][0]:
                span = stops[i + 1][0] - stops[i][0]
                img.putpixel((0, y), lerp(stops[i][1], stops[i + 1][1],
                                          (t - stops[i][0]) / span))
                break
    return img.resize((size, size))


def load_font(px):
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            return ImageFont.truetype(path, px)
    return ImageFont.load_default()


def draw_master():
    img = vertical_gradient(S, (26, 21, 8), (5, 5, 5)).convert("RGBA")

    # 顶部金色辉光
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([-S * 0.25, -S * 0.55, S * 1.25, S * 0.45],
               fill=(232, 200, 116, 70))
    glow = glow.filter(ImageFilter.GaussianBlur(S // 10))
    img.alpha_composite(glow)

    d = ImageDraw.Draw(img)
    # 双层金色细边框（豪华铭牌感）
    m1, m2 = int(S * 0.045), int(S * 0.075)
    d.rounded_rectangle([m1, m1, S - m1, S - m1], radius=int(S * 0.20),
                        outline=(212, 175, 55, 200), width=max(2, S // 340))
    d.rounded_rectangle([m2, m2, S - m2, S - m2], radius=int(S * 0.175),
                        outline=(232, 200, 116, 90), width=max(2, S // 512))

    # A 字标（金渐变填充）
    font = load_font(int(S * 0.62))
    mask = Image.new("L", (S, S), 0)
    md = ImageDraw.Draw(mask)
    bbox = md.textbbox((0, 0), "A", font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    x = (S - tw) // 2 - bbox[0]
    y = int(S * 0.30) - bbox[1]
    md.text((x, y), "A", font=font, fill=255)
    # 字标投影
    shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    shadow.paste((0, 0, 0, 160), (0, int(S * 0.012)), mask)
    shadow = shadow.filter(ImageFilter.GaussianBlur(S // 160))
    img.alpha_composite(shadow)
    img.paste(gold_gradient(S).convert("RGBA"), (0, 0), mask)
    d = ImageDraw.Draw(img)

    # A 上方小皇冠
    cx, cy = S // 2, int(S * 0.235)
    w, h = int(S * 0.20), int(S * 0.085)
    crown = [(cx - w // 2, cy + h // 2), (cx - w // 2, cy - h // 3),
             (cx - w // 5, cy + h // 6), (cx, cy - h // 2),
             (cx + w // 5, cy + h // 6), (cx + w // 2, cy - h // 3),
             (cx + w // 2, cy + h // 2)]
    cmask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(cmask).polygon(crown, fill=255)
    img.paste(gold_gradient(S).convert("RGBA"), (0, 0), cmask)
    d = ImageDraw.Draw(img)
    for px in (cx - w // 2, cx, cx + w // 2):
        py = cy - h // 3 if px != cx else cy - h // 2
        r = int(S * 0.014)
        d.ellipse([px - r, py - r * 2, px + r, py], fill=(255, 240, 190, 255))

    # A 下方细线 + 中央菱形
    ly = int(S * 0.845)
    lx1, lx2 = int(S * 0.30), int(S * 0.70)
    d.line([lx1, ly, lx2, ly], fill=(212, 175, 55, 220), width=max(2, S // 420))
    r = int(S * 0.016)
    d.polygon([(cx, ly - r), (cx + r, ly), (cx, ly + r), (cx - r, ly)],
              fill=(255, 240, 190, 255))

    # 玻璃斜面高光（左上）
    shine = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shine)
    sd.polygon([(0, 0), (int(S * 0.72), 0), (int(S * 0.28), int(S * 0.52)),
                (0, int(S * 0.52))], fill=(255, 255, 255, 15))
    shine = shine.filter(ImageFilter.GaussianBlur(S // 36))
    # 裁到圆角内
    clip = Image.new("L", (S, S), 0)
    ImageDraw.Draw(clip).rounded_rectangle(
        [0, 0, S, S], radius=int(S * 0.22), fill=255)
    img.paste(Image.alpha_composite(img, shine), (0, 0), clip)
    return img


def main():
    master = draw_master()
    for name, px in DENSITIES.items():
        out_dir = os.path.join(ROOT, "app", "res", "mipmap-" + name)
        os.makedirs(out_dir, exist_ok=True)
        out = os.path.join(out_dir, "ic_launcher.png")
        master.resize((px, px), Image.LANCZOS).save(out)
        print("icon", out, px)
    if "--preview" in sys.argv:
        i = sys.argv.index("--preview")
        path = sys.argv[i + 1]
        master.resize((512, 512), Image.LANCZOS).save(path)
        print("preview", path)


if __name__ == "__main__":
    main()
