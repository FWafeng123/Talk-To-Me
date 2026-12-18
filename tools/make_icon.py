"""Rebuild assets/coco.ico from assets/coco_head.png.

Why this exists: a naive "resize the 512px portrait to 16px" icon turns into a
brown blur in the Windows caption bar.  Small sizes need their own framing —
a slightly tighter crop, a dark circular plate and a light unsharp pass — so the
icon still reads as Coco at 16 and 20 pixels.

Framing is expressed as FILL: how much of the icon width the head takes.  A
small FILL leaves a breathing ring of plate around the head (the look of a
normal app icon); a large FILL crops into the face (reads better at 16px).

Run with the interpreter that has Pillow:
    python tools/make_icon.py
"""

import os

from PIL import Image, ImageDraw, ImageFilter, ImageEnhance

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "assets", "coco_head.png")
ICO = os.path.join(ROOT, "assets", "coco.ico")

# size -> how much of the icon width the head occupies (lower = smaller head)
PLAN = {
    256: 0.86,
    128: 0.87,
    64: 0.88,
    48: 0.89,
    40: 0.90,
    32: 0.91,
    24: 0.92,
    20: 0.93,
    16: 0.94,
}
PLATE = None                   # 不垫圆盘：头像直接浮在透明底上（用户要求去掉黑底）
RIM = None


def square_with_padding(base):
    """Paste the portrait in the middle of a transparent canvas big enough that
    any crop we ask for stays inside the image."""
    src = base
    pad = max(base.size) * 2
    out = Image.new("RGBA", (base.width + pad * 2, base.height + pad * 2), (0, 0, 0, 0))
    out.alpha_composite(src, (pad, pad))
    return out, pad


def face_master(padded, pad, fill):
    """Crop around the head so that the head spans `fill` of the square."""
    alpha = padded.split()[-1]
    left, top, right, bottom = alpha.getbbox()
    w, h = right - left, bottom - top
    side = int(round(max(w, h) / fill))
    cx = (left + right) // 2
    cy = (top + bottom) // 2
    box = (cx - side // 2, cy - side // 2, cx + side // 2, cy + side // 2)
    return padded.crop(box).resize((1024, 1024), Image.LANCZOS)


def circle_avatar(master, size):
    """头像直接缩放成图标，保留原图的透明轮廓，不垫圆盘、也不切圆。
    这样桌面/任务栏上只看到人像本身，背后没有色块。"""
    out = master.resize((size, size), Image.LANCZOS)
    if PLATE:
        s = 1024
        disc = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        ImageDraw.Draw(disc).ellipse((0, 0, s - 1, s - 1), fill=PLATE)
        disc.alpha_composite(master, (0, 0))
        mask = Image.new("L", (s * 2, s * 2), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, s * 2 - 1, s * 2 - 1), fill=255)
        disc.putalpha(mask.resize((s, s), Image.LANCZOS))
        if RIM:
            ring = Image.new("RGBA", (s, s), (0, 0, 0, 0))
            ImageDraw.Draw(ring).ellipse((1, 1, s - 3, s - 3), outline=RIM, width=int(s * 0.012))
            disc.alpha_composite(ring)
        out = disc.resize((size, size), Image.LANCZOS)
    if size <= 64:
        out = out.filter(ImageFilter.UnsharpMask(radius=0.7, percent=70, threshold=2))
        out = ImageEnhance.Contrast(out).enhance(1.04)
    return out


def main():
    base = Image.open(SRC).convert("RGBA")
    padded, pad = square_with_padding(base)
    cache, frames = {}, []
    for size, fill in PLAN.items():
        if fill not in cache:
            cache[fill] = face_master(padded, pad, fill)
        frames.append(circle_avatar(cache[fill], size))
    frames.sort(key=lambda im: im.size[0])
    frames[-1].save(ICO, format="ICO", sizes=[im.size for im in frames])
    print("wrote %s (%d bytes, sizes %s)" % (
        ICO, os.path.getsize(ICO), [im.size[0] for im in frames]))

    # Transparent stand-in used to blank the caption icon (see
    # desktop_app._paint_window_chrome) while the taskbar keeps the real one.
    blank = os.path.join(ROOT, "assets", "_blank.ico")
    Image.new("RGBA", (32, 32), (0, 0, 0, 0)).save(
        blank, format="ICO", sizes=[(16, 16), (32, 32)])
    print("wrote %s" % blank)

    # proof sheet: every size on one strip, at 1:1 and at 4x for inspection
    sheet = Image.new("RGBA", (sum(f.size[0] for f in frames) + 12 * len(frames), 264), (245, 245, 245, 255))
    x = 0
    for f in frames:
        sheet.alpha_composite(f, (x, 0))
        big = f.resize((f.size[0] * 4, f.size[0] * 4), Image.LANCZOS)
        sheet.alpha_composite(big, (x, 260 - big.size[1]))
        x += f.size[0] + 12
    sheet.save(os.path.join(ROOT, "_archive", "icon_sheet.png"))
    print("wrote _archive/icon_sheet.png")


if __name__ == "__main__":
    main()