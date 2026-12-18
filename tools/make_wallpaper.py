# -*- coding: utf-8 -*-
"""把应用内截图里的 Coco 干净地做成 16:10 桌面壁纸。

源图是一张应用窗口截图（2248x1678），左边是对白文字、右上角有窗口按钮。
做法：
  1. 只裁右侧人像区（x>=900），去掉左侧文字；
  2. 把右上角残留的窗口按钮用邻近背景修补掉（翻转移位 + 大模糊 + 边缘羽化）；
  3. 人像缩放到画布高度 1800，贴右；
  4. 左半幅用同一张图的背景横向拉伸模糊延伸，接缝处 160px 羽化；
  5. 左侧叠一层很淡的水蓝冷调（呼应应用配色），最后统一暗角。

用法： python tools/make_wallpaper.py [源图] [输出]
"""
import os
import sys

import numpy as np
from PIL import Image, ImageFilter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_SRC = os.path.join(
    os.environ["LOCALAPPDATA"], "Doubao", "User Data", "ClipboardTemp",
    "df2f4788-4c3d-452b-ae70-71c9adf38bb0.png",
)
DEFAULT_OUT = os.path.join(os.environ["USERPROFILE"], "Pictures", "Wallpaper", "coco_2880x1800.jpg")

W, H = 2880, 1800
CROP_X = 900          # 丢掉左侧对白区
BTN_BOX = (742, 4, 1316, 106)   # 窗口按钮残留区域（相对裁切图，裁切从 x=900 起）
FEATHER = 280         # 人像左缘羽化宽度


def build(src, out):
    im = Image.open(src).convert("RGB")
    im = im.crop((CROP_X, 8, im.width - 16, im.height - 4))      # 去掉截图边框与左侧对白

    # ---- 1. 抹掉右上角的窗口按钮（音量/时间/主题/最小化） ----
    # 那片是虚化的墙面，横向色差很小，所以按行做左右两端的线性插值即可无痕。
    bx0, by0, bx1, by1 = BTN_BOX
    hgt = by1 - by0
    lcol = im.crop((bx0 - 8, by0, bx0 - 2, by1)).resize((1, hgt), Image.LANCZOS)
    rcol = im.crop((bx1 + 2, by0, bx1 + 8, by1)).resize((1, hgt), Image.LANCZOS)
    lcol = np.asarray(lcol).astype(np.float32)          # (h,1,3)
    rcol = np.asarray(rcol).astype(np.float32)
    w = (np.arange(bx1 - bx0, dtype=np.float32) / float(bx1 - bx0))[None, :, None]
    fill = lcol * (1.0 - w) + rcol * w
    fill += np.random.RandomState(7).normal(0, 1.5, fill.shape)
    patch = Image.fromarray(np.clip(fill, 0, 255).astype("uint8")).filter(ImageFilter.GaussianBlur(9))
    # 羽化贴入，避免出现矩形边界
    fm = Image.new("L", patch.size, 255).filter(ImageFilter.GaussianBlur(14))
    im.paste(patch, (bx0, by0), fm)

    # ---- 2. 人像缩放到画布高 ----
    scale = H / float(im.height)
    ph = im.resize((int(round(im.width * scale)), H), Image.LANCZOS)
    px = W - ph.width                                            # 右贴边

    # ---- 3. 左半幅：设计过的深蓝渐变，而不是把照片糊掉 ----
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    ty = (yy / (H - 1))[..., None]
    top = np.array([34, 56, 76], np.float32)
    mid = np.array([18, 34, 48], np.float32)
    bot = np.array([9, 19, 28], np.float32)
    lower = top + (mid - top) * np.clip(ty / 0.55, 0, 1)
    upper = mid + (bot - mid) * np.clip((ty - 0.55) / 0.45, 0, 1)
    bg = np.where(ty <= 0.55, lower, upper)

    # 人像方向的暖光溢出，让左右两半连成一片
    gl_cx, gl_cy = px + ph.width * 0.18, H * 0.42
    gr = np.sqrt(((xx - gl_cx) / (W * 0.62)) ** 2 + ((yy - gl_cy) / (H * 1.05)) ** 2)
    glow = np.clip(1.0 - gr, 0, 1)[..., None] ** 2.0
    warm = np.array([226, 178, 150], np.float32)
    bg = bg + (warm - bg) * (glow * 0.30)

    # 左上一抹冷光，呼应应用的水蓝
    cw = np.clip(1.0 - np.sqrt(((xx - W * 0.05) / (W * 0.55)) ** 2 + ((yy - H * 0.12) / (H * 0.8)) ** 2), 0, 1)[..., None] ** 2.4
    cool = np.array([124, 190, 232], np.float32)
    bg = bg + (cool - bg) * (cw * 0.14)

    canvas = Image.fromarray(np.clip(bg, 0, 255).astype("uint8"))

    # ---- 4. 人像贴入，左缘羽化 ----
    alpha = Image.new("L", ph.size, 255)
    ramp = Image.linear_gradient("L").rotate(90).resize((FEATHER, H))   # 0 左 -> 255 右
    a = np.asarray(alpha).copy()
    a[:, :FEATHER] = np.minimum(a[:, :FEATHER], np.asarray(ramp))
    canvas.paste(ph, (px, 0), Image.fromarray(a))

    # ---- 5. 左侧水蓝冷调 + 暗角 ----
    arr = np.asarray(canvas).astype(np.float32)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    tx = np.clip(1.0 - xx / (W * 0.60), 0, 1) ** 1.25
    cool = np.array([124, 190, 232], np.float32)
    arr += (cool - arr) * (tx[..., None] * 0.15)

    span = max(W, H) * 0.72
    r = np.sqrt(((xx - W * 0.62) / span) ** 2 + ((yy - H * 0.52) / (span * 0.86)) ** 2)
    vig = np.clip(1.0 - np.clip(r - 0.42, 0, 1) ** 1.4 * 0.75, 0, 1)[..., None]
    arr *= vig

    # 顶部渐隐：原截图顶部留着应用标题栏的一条暗带，硬处理会切到头发，
    # 所以让它整体融进上边（同时起到压边作用），界面感就没了。
    t = np.clip(yy / 130.0, 0, 1)
    t = t * t * (3.0 - 2.0 * t)                      # smoothstep
    arr *= (0.42 + 0.58 * t)[..., None]

    # 右上角压一点：截图右边缘残留着窗口的浅色阴影，压进暗角里
    corner = np.clip(1.0 - np.sqrt(((xx - W) / 520.0) ** 2 + ((yy + 40) / 300.0) ** 2), 0, 1) ** 1.6
    arr *= (1.0 - 0.55 * corner)[..., None]

    out_im = Image.fromarray(np.clip(arr, 0, 255).astype("uint8"))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    out_im.save(out, quality=95, subsampling=1)
    return out, out_im.size


if __name__ == "__main__":
    src = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_SRC
    out = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_OUT
    p, size = build(src, out)
    print("saved", p, size, os.path.getsize(p), "bytes")