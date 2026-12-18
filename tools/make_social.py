# -*- coding: utf-8 -*-
"""生成两张 16:9 的社交预览图（深色 / 浅色）以及 1280x640 的 GitHub social preview。"""
import os
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS = os.path.join(ROOT, "docs")
HERO = os.path.join(DOCS, "coco-hero.png")

W, H = 1600, 900
F_LATIN_B = r"C:\Windows\Fonts\segoeuib.ttf"
F_LATIN_SB = r"C:\Windows\Fonts\seguisb.ttf"
F_CN_B = r"C:\Windows\Fonts\msyhbd.ttc"
F_CN = r"C:\Windows\Fonts\msyh.ttc"


def vgrad(size, top, bottom):
    w, h = size
    img = Image.new("RGB", (1, h))
    d = ImageDraw.Draw(img)
    for y in range(h):
        t = y / max(1, h - 1)
        d.point((0, y), tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)))
    return img.resize((w, h))


def glow(size, center, radius, color, strength=90):
    layer = Image.new("L", size, 0)
    d = ImageDraw.Draw(layer)
    d.ellipse([center[0] - radius, center[1] - radius, center[0] + radius, center[1] + radius], fill=strength)
    layer = layer.filter(ImageFilter.GaussianBlur(radius // 2))
    tint = Image.new("RGB", size, color)
    return tint, layer


def feather_mask(w, h, start_ratio=0.10, soft=0.42):
    """左边缘透明，向右渐变到不透明。"""
    m = Image.new("L", (w, 1))
    px = m.load()
    for x in range(w):
        t = x / max(1, w - 1)
        if t <= start_ratio:
            v = 0
        elif t >= start_ratio + soft:
            v = 255
        else:
            v = int(255 * (t - start_ratio) / soft)
        px[x, 0] = v
    return m.resize((w, h))


def letterspace(draw, xy, text, font, fill, spacing=6):
    x, y = xy
    for ch in text:
        draw.text((x, y), ch, font=font, fill=fill)
        x += draw.textlength(ch, font=font) + spacing
    return x


def compose(dark=True):
    if dark:
        bg = vgrad((W, H), (12, 15, 19), (26, 32, 40))
    else:
        bg = vgrad((W, H), (250, 245, 240), (236, 226, 217))

    canvas = bg.convert("RGB")

    # 光晕
    if dark:
        tint, mask = glow((W, H), (1250, 330), 620, (255, 190, 150), 70)
    else:
        tint, mask = glow((W, H), (1220, 320), 600, (255, 205, 170), 120)
    canvas = Image.composite(tint, canvas, mask)

    # 人物
    hero = Image.open(HERO).convert("RGB")
    target_h = int(H * 1.16)
    ratio = target_h / hero.height
    hero = hero.resize((int(hero.width * ratio), target_h), Image.LANCZOS)
    hero = hero.crop((0, 0, hero.width, H)) if hero.height > H else hero
    mask = feather_mask(hero.width, hero.height, 0.06, 0.46)
    canvas.paste(hero, (W - hero.width + int(hero.width * 0.06), (H - hero.height) // 2), mask)

    d = ImageDraw.Draw(canvas)

    if dark:
        c_kicker, c_title, c_sub, c_meta = (150, 170, 190), (255, 255, 255), (214, 224, 234), (140, 158, 176)
        line = (255, 255, 255, 40)
    else:
        c_kicker, c_title, c_sub, c_meta = (162, 112, 90), (34, 25, 21), (74, 60, 53), (140, 120, 110)
        line = (34, 25, 21, 30)

    x0 = 108
    f_kicker = ImageFont.truetype(F_LATIN_SB, 26)
    f_title = ImageFont.truetype(F_LATIN_B, 132)
    f_sub = ImageFont.truetype(F_CN, 42)
    f_meta = ImageFont.truetype(F_CN, 30)

    letterspace(d, (x0, 176), "LOCAL  ·  REALTIME  ·  ENGLISH", f_kicker, c_kicker, 7)

    d.text((x0 - 6, 232), "Talk To Me", font=f_title, fill=c_title)

    # 分隔线
    d.line([x0, 408, x0 + 120, 408], fill=c_kicker, width=4)

    d.text((x0, 452), "和她聊天，而不是和一台批改机", font=f_sub, fill=c_sub)
    d.text((x0, 512), "按住说话 · 她会先反应，再回答", font=f_meta, fill=c_meta)

    # 标签胶囊（画在透明浮层上，避免出现灰底方块）
    chips = ["Qwen 实时语音", "Ollama 本地大脑", "Windows 桌面"]
    f_chip = ImageFont.truetype(F_CN, 26)
    fill_fg = (222, 231, 240) if dark else (68, 55, 48)
    ov = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    cx, cy = x0, 640
    for text in chips:
        tw = od.textlength(text, font=f_chip)
        w_chip, h_chip = int(tw + 48), 62
        fill = (255, 255, 255, 24) if dark else (255, 255, 255, 150)
        outline = (255, 255, 255, 52) if dark else (34, 25, 21, 38)
        od.rounded_rectangle([cx, cy, cx + w_chip, cy + h_chip], radius=31,
                             fill=fill, outline=outline, width=2)
        od.text((cx + 24, cy + 15), text, font=f_chip, fill=fill_fg)
        cx += w_chip + 18
    canvas = Image.alpha_composite(canvas.convert("RGBA"), ov).convert("RGB")
    d = ImageDraw.Draw(canvas)

    # 左下角签名
    f_sig = ImageFont.truetype(F_LATIN_SB, 24)
    sig = "github.com/FWafeng123/Talk-To-Me"
    d.text((x0, H - 92), sig, font=f_sig,
           fill=(116, 130, 144) if dark else (146, 124, 112))

    return canvas


def main():
    dark = compose(True)
    light = compose(False)
    dark.save(os.path.join(DOCS, "social-dark.png"), optimize=True)
    light.save(os.path.join(DOCS, "social-light.png"), optimize=True)

    # GitHub 社交预览 1280x640（2:1）
    preview = dark.resize((1280, 720), Image.LANCZOS).crop((0, 40, 1280, 680))
    preview.save(os.path.join(DOCS, "social-preview.png"), optimize=True)

    for name in ("social-dark.png", "social-light.png", "social-preview.png"):
        p = os.path.join(DOCS, name)
        print(name, Image.open(p).size, os.path.getsize(p))


if __name__ == "__main__":
    main()
