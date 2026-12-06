#!/usr/bin/env python3
"""
Claude Video Effects: один клип с говорящей головой -> ролик с эффектами.
Нужны только Python 3.9+, numpy, Pillow и ffmpeg.

Примеры:
  python fx.py in.mp4 out.mp4 --auto                 # все эффекты по кругу, как в референсе
  python fx.py in.mp4 out.mp4 --plan plan.json       # свой план эффектов
  python fx.py --list                                # список эффектов

Формат plan.json:
{
  "focus": [0.5, 0.33],          # где лицо (доли ширины/высоты), для зума и рамок
  "counter": true,               # плашка "03/12 Название" слева вверху
  "checklist": true,             # карточка-чеклист справа
  "checklist_title": "Эффекты",
  "green_screen": false,         # фон аватара однотонный зелёный -> работает backdrop_word
  "effects": [
    {"name": "vertigo", "start": 0.0, "end": 1.5},
    {"name": "giant_captions", "start": 1.5, "end": 3, "text": "ДЕНЬГИ", "sub": "без кредитов"},
    {"name": "tier_list", "start": 3, "end": 6, "items": {"S": "депозит", "B": "рассрочка", "F": "микрозайм"}}
  ],
  "captions": [ {"start": 0.0, "end": 0.4, "text": "Привет"} ]   # субтитры по слову (необязательно)
}
"""
import argparse, json, math, os, random, subprocess, sys
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 720, 1280

# ---------------------------------------------------------------- шрифты
FONT_CANDIDATES = {
    "black": ["/usr/share/fonts/opentype/inter/Inter-Black.otf",
              "/System/Library/Fonts/Supplemental/Arial Black.ttf",
              "/Library/Fonts/Arial Black.ttf", "C:/Windows/Fonts/ariblk.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
    "bold": ["/usr/share/fonts/opentype/inter/Inter-Bold.otf",
             "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
             "/Library/Fonts/Arial Bold.ttf", "C:/Windows/Fonts/arialbd.ttf",
             "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
    "regular": ["/usr/share/fonts/opentype/inter/Inter-Medium.otf",
                "/System/Library/Fonts/Supplemental/Arial.ttf",
                "/Library/Fonts/Arial.ttf", "C:/Windows/Fonts/arial.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"],
    "serif": ["/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
              "/System/Library/Fonts/Supplemental/Georgia Italic.ttf",
              "/System/Library/Fonts/Supplemental/Times New Roman Italic.ttf",
              "C:/Windows/Fonts/georgiai.ttf"],
    "mono": ["/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
             "/System/Library/Fonts/Menlo.ttc", "C:/Windows/Fonts/consola.ttf"],
}
_font_cache = {}


def font(kind, size):
    key = (kind, size)
    if key in _font_cache:
        return _font_cache[key]
    f = None
    for p in FONT_CANDIDATES[kind]:
        if os.path.exists(p):
            try:
                f = ImageFont.truetype(p, size)
                break
            except OSError:
                pass
    if f is None:
        f = ImageFont.load_default(size=size)
    _font_cache[key] = f
    return f


# ---------------------------------------------------------------- утилиты
def fit(kind, txt, maxw, maxsize):
    size = maxsize
    while size > 10 and font(kind, size).getlength(txt) > maxw:
        size -= 4
    return size


def plural(n, one, few, many):
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def n_effects(plan):
    n = plan.get("_n", 24)
    if plan.get("lang") == "en":
        return f"{n} EFFECTS."
    return f"{n} {plural(n, 'ЭФФЕКТ', 'ЭФФЕКТА', 'ЭФФЕКТОВ')}."


def ease(x):
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


def pop(x):  # 0 -> перелёт 1.15 -> 1
    x = max(0.0, min(1.0, x))
    if x < 0.6:
        return ease(x / 0.6) * 1.15
    return 1.15 - 0.15 * ease((x - 0.6) / 0.4)


def zoom(arr, z, cx=0.5, cy=0.4):
    """Увеличить кадр в z раз вокруг точки (cx, cy)."""
    if abs(z - 1) < 1e-3:
        return arr
    h, w = arr.shape[:2]
    if z < 1:  # уменьшение: кадр на тёмном фоне
        img = Image.fromarray(arr).resize((int(w * z), int(h * z)), Image.LANCZOS)
        bg = Image.fromarray(arr).resize((w // 8, h // 8)).filter(ImageFilter.GaussianBlur(3)).resize((w, h))
        bg = Image.blend(bg, Image.new("RGB", (w, h), (0, 0, 0)), 0.5)
        bg.paste(img, ((w - img.width) // 2, (h - img.height) // 2))
        return np.asarray(bg)
    cw, ch = w / z, h / z
    x0 = min(max(cx * w - cw / 2, 0), w - cw)
    y0 = min(max(cy * h - ch / 2, 0), h - ch)
    img = Image.fromarray(arr).crop((int(x0), int(y0), int(x0 + cw), int(y0 + ch)))
    return np.asarray(img.resize((w, h), Image.LANCZOS))


def text_center(d, xy, txt, f, fill, stroke=0, stroke_fill=(0, 0, 0), anchor="mm"):
    d.text(xy, txt, font=f, fill=fill, anchor=anchor, stroke_width=stroke, stroke_fill=stroke_fill)


def rounded(d, box, r, fill, outline=None, width=1):
    d.rounded_rectangle(box, r, fill=fill, outline=outline, width=width)


def shadow_layer(size, box, r=24, blur=18, alpha=90):
    sh = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle(box, r, fill=(0, 0, 0, alpha))
    return sh.filter(ImageFilter.GaussianBlur(blur))


def green_mask(arr):
    """1 там, где человек, 0 где зелёный фон."""
    a = arr.astype(np.int16)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    bg = (g > 90) & (g > r * 1.25) & (g > b * 1.25)
    m = Image.fromarray(((~bg) * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(1.5))
    return np.asarray(m).astype(np.float32) / 255.0


def despill(arr):
    a = arr.astype(np.int16).copy()
    lim = np.maximum(a[..., 0], a[..., 2])
    a[..., 1] = np.minimum(a[..., 1], lim + 10)
    return a.clip(0, 255).astype(np.uint8)


# ---------------------------------------------------------------- контекст кадра
class Ctx:
    def __init__(self, t, start, end, fx, plan, frame_idx):
        self.t, self.start, self.end, self.fx, self.plan, self.i = t, start, end, fx, plan, frame_idx
        self.p = (t - start) / max(end - start, 1e-6)   # прогресс эффекта 0..1
        self.lt = t - start                               # локальное время, с
        fo = plan.get("focus", [0.5, 0.33])
        self.fx_c, self.fy_c = fo[0], fo[1]


# ---------------------------------------------------------------- ЭФФЕКТЫ
# каждый эффект: f(arr: np.uint8 HxWx3, ctx) -> np.uint8 HxWx3
EFFECTS = {}
LABELS = {}
LABELS_EN = {}


def effect(name, label):
    def deco(fn):
        EFFECTS[name] = fn
        LABELS[name] = label
        LABELS_EN[name] = name.replace("_", " ").capitalize()
        return fn
    return deco


@effect("vertigo", "Головокружение")
def fx_vertigo(arr, c):
    z = 1.0 + 0.18 * math.sin(c.p * math.pi)
    out = zoom(arr, z, c.fx_c, c.fy_c)
    # лёгкое «двоение» по краям
    ghost = zoom(arr, z * 1.06, c.fx_c, c.fy_c)
    return (out * 0.8 + ghost * 0.2).astype(np.uint8)


@effect("digital_zoom", "Цифровой зум")
def fx_digital_zoom(arr, c):
    z = 1.0 + 0.9 * ease(c.p * 1.4)
    out = Image.fromarray(zoom(arr, z, c.fx_c, c.fy_c))
    d = ImageDraw.Draw(out)
    m, L, wd = 40, 70, 5
    for (x, y, sx, sy) in [(m, 150, 1, 1), (W - m, 150, -1, 1), (m, H - 220, 1, -1), (W - m, H - 220, -1, -1)]:
        d.line([(x, y), (x + sx * L, y)], fill="white", width=wd)
        d.line([(x, y), (x, y + sy * L)], fill="white", width=wd)
    if int(c.lt * 2) % 2 == 0:
        d.ellipse((W - 150, 190, W - 130, 210), fill=(235, 40, 40))
    d.text((W - 120, 200), "REC", font=font("bold", 26), fill="white", anchor="lm")
    d.text((m + 10, H - 250), f"00:00:{int(c.t):02d}:{int((c.t % 1) * 25):02d}", font=font("mono", 22), fill="white")
    d.text((W - m - 10, H - 250), f"x{z:.1f}", font=font("mono", 26), fill="white", anchor="ra")
    return np.asarray(out)


@effect("locked_on", "Захват цели")
def fx_locked_on(arr, c):
    out = Image.fromarray(zoom(arr, 1.0 + 0.12 * ease(c.p * 2), c.fx_c, c.fy_c))
    d = ImageDraw.Draw(out)
    k = ease(c.p * 2.5)
    cx, cy = c.fx_c * W, c.fy_c * H
    half = 300 - 150 * k
    L = 45
    col = (255, 255, 255) if k < 1 else (255, 214, 64)
    for sx in (-1, 1):
        for sy in (-1, 1):
            x, y = cx + sx * half, cy + sy * half * 1.1
            d.line([(x, y), (x - sx * L, y)], fill=col, width=5)
            d.line([(x, y), (x, y - sy * L)], fill=col, width=5)
    if k >= 1:
        d.text((cx, cy + half * 1.1 + 40), "TARGET LOCKED" if c.plan.get("lang") == "en" else "ЦЕЛЬ ЗАХВАЧЕНА", font=font("bold", 26), fill=col, anchor="mm")
    return np.asarray(out)


@effect("glitter_spotlight", "Прожектор")
def fx_glitter(arr, c):
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    cx, cy = c.fx_c * W, c.fy_c * H + 120
    dist = np.sqrt(((xx - cx) / (W * 0.55)) ** 2 + ((yy - cy) / (H * 0.45)) ** 2)
    k = ease(c.p * 3)
    light = np.clip(1.15 - dist, 0.25, 1.15)
    light = 1 - k + k * light
    out = (arr.astype(np.float32) * light[..., None] * np.array([1.05, 1.0, 0.9])).clip(0, 255).astype(np.uint8)
    img = Image.fromarray(out).convert("RGBA")
    lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    rnd = random.Random(7)
    for n in range(70):
        x, y = rnd.uniform(0, W), rnd.uniform(0, H * 0.7)
        ph = rnd.uniform(0, 6.28)
        a = (math.sin(c.lt * 9 + ph) + 1) / 2
        s = rnd.uniform(2, 6) * a
        if s < 0.8:
            continue
        col = (255, 225, 140, int(230 * a * k))
        d.line([(x - s * 2, y), (x + s * 2, y)], fill=col, width=2)
        d.line([(x, y - s * 2), (x, y + s * 2)], fill=col, width=2)
        d.ellipse((x - s / 2, y - s / 2, x + s / 2, y + s / 2), fill=col)
    word = c.fx.get("text")
    if word:
        f = font("serif", 150)
        d.text((W / 2, 230), word, font=f, fill=(255, 255, 255, int(110 * k)), anchor="mm")
    return np.asarray(Image.alpha_composite(img, lay).convert("RGB"))


@effect("backdrop_word", "Слово за спиной")
def fx_backdrop(arr, c):
    word = c.fx.get("text", "VIDEO" if c.plan.get("lang") == "en" else "ВИДЕО")
    lines = word.split("\n")
    lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    k = ease(c.p * 3)
    size = int(170 if max(len(l) for l in lines) <= 6 else 1000 / max(len(l) for l in lines))
    f = font("black", size)
    y0 = 200 + (1 - k) * 60
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for i, ln in enumerate(lines):
        y = y0 + i * size * 1.0
        gd.text((W / 2, y), ln, font=f, fill=(255, 200, 40, int(200 * k)), anchor="mm")
        d.text((W / 2, y), ln, font=f, fill=(255, 226, 90, int(255 * k)), anchor="mm")
    glow = glow.filter(ImageFilter.GaussianBlur(18))
    base = Image.fromarray(arr).convert("RGBA")
    if c.plan.get("green_screen"):
        mask = green_mask(arr)
        bg = c.plan.get("_bg")
        bgimg = bg.copy() if bg is not None else Image.new("RGBA", (W, H), (30, 26, 22, 255))
        bgimg = Image.alpha_composite(bgimg, glow)
        bgimg = Image.alpha_composite(bgimg, lay)
        person = despill(arr)
        out = np.asarray(bgimg.convert("RGB")).astype(np.float32) * (1 - mask[..., None]) + person * mask[..., None]
        return out.astype(np.uint8)
    # без зелёного фона: слово над головой, полупрозрачное
    lay2 = Image.alpha_composite(glow, lay)
    a = np.asarray(lay2).astype(np.float32)
    a[..., 3] *= 0.85
    return np.asarray(Image.alpha_composite(base, Image.fromarray(a.astype(np.uint8))).convert("RGB"))


@effect("moody", "Мрачный фильтр")
def fx_moody(arr, c):
    g = arr.astype(np.float32) @ np.array([0.3, 0.59, 0.11])
    g = ((g - 128) * 1.35 + 110).clip(0, 255)
    rnd = np.random.default_rng(c.i).normal(0, 9, g.shape)
    g = (g + rnd).clip(0, 255)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    vig = 1 - 0.55 * (((xx - W / 2) / W) ** 2 + ((yy - H / 2) / H) ** 2) * 2.2
    k = ease(c.p * 4)
    g3 = np.stack([g * vig] * 3, -1)
    return (arr * (1 - k) + g3 * k).clip(0, 255).astype(np.uint8)


@effect("red_collage", "Красный коллаж")
def fx_red(arr, c):
    g = arr.astype(np.float32) @ np.array([0.3, 0.59, 0.11])
    g = ((g - 128) * 1.3 + 120).clip(0, 255)
    img = Image.fromarray(np.stack([g] * 3, -1).astype(np.uint8)).convert("RGBA")
    lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    big = c.fx.get("text", "FREE" if c.plan.get("lang") == "en" else "БЕСПЛАТНО")
    s = pop(c.p * 3)
    fs = int(fit("black", big, (W - 50) / 1.15, 190) * s)
    if fs > 4:
        glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(glow).text((W / 2, 300), big, font=font("black", fs), fill=(255, 30, 30, 255), anchor="mm")
        lay = Image.alpha_composite(lay, glow.filter(ImageFilter.GaussianBlur(20)))
        d = ImageDraw.Draw(lay)
        d.text((W / 2, 300), big, font=font("black", fs), fill=(255, 40, 40, 255), anchor="mm")
    en = c.plan.get("lang") == "en"
    lines = c.fx.get("lines", ["ONE CLIP." if en else "ОДИН КЛИП.", n_effects(c.plan),
                               "ZERO APPS." if en else "НОЛЬ ПРОГРАММ."])
    for i, ln in enumerate(lines):
        k = ease((c.p * 3) - 0.4 - i * 0.25)
        if k <= 0:
            continue
        col = (255, 40, 40, int(255 * k)) if i == 1 else (255, 255, 255, int(255 * k))
        d.text((50, 760 + i * 80), ln, font=font("black", fit("black", ln, W - 100, 64)), fill=col, stroke_width=2, stroke_fill=(0, 0, 0, int(160 * k)))
    if int(c.lt * 2) % 2 == 0:
        d.ellipse((50, 1080, 66, 1096), fill=(235, 40, 40, 255))
    d.text((78, 1088), "REC", font=font("mono", 22), fill=(235, 40, 40, 255), anchor="lm")
    return np.asarray(Image.alpha_composite(img, lay).convert("RGB"))


@effect("giant_captions", "Гигантские титры")
def fx_giant(arr, c):
    img = Image.fromarray(arr).convert("RGBA")
    lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    en = c.plan.get("lang") == "en"
    word = c.fx.get("text", "GIANT" if en else "ГИГАНТСКИЕ")
    sub = c.fx.get("sub", "captions" if en else "титры")
    s = pop(c.p * 3.5)
    fs = int(fit("black", word, (W - 40) / 1.15, 200) * s)
    if fs > 4:
        d.text((W / 2, 200), word, font=font("black", fs), fill=(255, 232, 92, 255), anchor="mm",
               stroke_width=3, stroke_fill=(120, 90, 0, 255))
    k = ease(c.p * 3.5 - 0.5)
    if k > 0 and sub:
        d.text((250, 330), sub, font=font("serif", fit("serif", sub, 440, 96)), fill=(255, 255, 255, int(255 * k)), anchor="mm",
               stroke_width=2, stroke_fill=(0, 0, 0, int(120 * k)))
    return np.asarray(Image.alpha_composite(img, lay).convert("RGB"))


@effect("the_bill", "Чек")
def fx_bill(arr, c):
    img = Image.fromarray(arr).convert("RGBA")
    n = c.plan.get("_n", 24)
    if c.plan.get("lang") == "en":
        items = c.fx.get("items", [["Editor", "$0"], ["Apps", "$0"], ["Editing hours", "0 h"],
                                   ["Effects", f"{n} pcs"], ["Claude", "free"]])
        total = c.fx.get("total", ["TOTAL", "$0"])
    else:
        items = c.fx.get("items", [["Монтажёр", "0 ₸"], ["Программы", "0 ₸"], ["Часы монтажа", "0 ч"],
                                   ["Эффекты", f"{n} шт"], ["Claude", "бесплатно"]])
        total = c.fx.get("total", ["ИТОГО", "0 ₸"])
    bw, lh = 430, 44
    bh = 140 + lh * len(items) + 170
    rec = Image.new("RGBA", (bw, bh), (250, 246, 236, 255))
    d = ImageDraw.Draw(rec)
    fm = font("mono", 24)
    d.text((bw / 2, 40), c.fx.get("title", "RECEIPT #024" if c.plan.get("lang") == "en" else "ЧЕК #024"), font=font("mono", 30), fill=(30, 30, 30), anchor="mm")
    d.line([(24, 80), (bw - 24, 80)], fill=(60, 60, 60), width=2)
    y = 105
    for name, val in items:
        d.text((28, y), str(name), font=fm, fill=(30, 30, 30))
        d.text((bw - 28, y), str(val), font=fm, fill=(30, 30, 30), anchor="ra")
        y += lh
    for x in range(24, bw - 24, 14):
        d.line([(x, y + 8), (x + 7, y + 8)], fill=(60, 60, 60), width=2)
    d.text((28, y + 30), total[0], font=font("mono", 32), fill=(20, 20, 20))
    d.text((bw - 28, y + 30), total[1], font=font("mono", 32), fill=(200, 30, 30), anchor="ra")
    rnd = random.Random(3)
    bx = 40
    while bx < bw - 40:
        wbar = rnd.choice([2, 3, 5])
        d.rectangle((bx, y + 90, bx + wbar, y + 140), fill=(20, 20, 20))
        bx += wbar + rnd.choice([2, 3, 4])
    # зубчатый низ
    for x in range(0, bw, 20):
        d.polygon([(x, bh), (x + 10, bh - 12), (x + 20, bh)], fill=(0, 0, 0, 0))
    k = ease(c.p * 2.2)
    visible = int(bh * k)
    if visible > 2:
        part = rec.crop((0, bh - visible, bw, bh))
        x0 = 30
        img.alpha_composite(shadow_layer((W, H), (x0, 120, x0 + bw, 120 + visible)), (0, 0))
        img.alpha_composite(part, (x0, 120))
    return np.asarray(img.convert("RGB"))


@effect("reject_stamp", "Штамп «Отклонено»")
def fx_stamp(arr, c):
    lt = c.lt
    out = arr
    if 0.15 < lt < 0.45:  # тряска при ударе
        dx = int(14 * math.sin(lt * 90))
        out = np.roll(arr, dx, axis=1)
    img = Image.fromarray(out).convert("RGBA")
    word = c.fx.get("text", "REJECTED" if c.plan.get("lang") == "en" else "ОТКЛОНЕНО")
    fs = fit("black", word, 400, 110)
    tw = int(font("black", fs).getlength(word)) + 60
    st = Image.new("RGBA", (tw, fs + 60), (0, 0, 0, 0))
    d = ImageDraw.Draw(st)
    col = (215, 30, 30, 235)
    d.rounded_rectangle((4, 4, tw - 4, fs + 56), 14, outline=col, width=8)
    d.text((tw / 2, (fs + 60) / 2), word, font=font("black", fs), fill=col, anchor="mm")
    rnd = np.random.default_rng(5)
    a = np.asarray(st).copy()
    holes = rnd.random(a.shape[:2]) < 0.12
    a[holes, 3] = (a[holes, 3] * 0.3).astype(np.uint8)
    st = Image.fromarray(a)
    s = 2.4 - 1.4 * ease(lt / 0.2) if lt < 0.2 else 1.0
    st = st.resize((max(1, int(st.width * s)), max(1, int(st.height * s))))
    st = st.rotate(-14, expand=True, resample=Image.BICUBIC)
    img.alpha_composite(st, (max(10, int(250 - st.width / 2)), int(240 - st.height / 2)))
    return np.asarray(img.convert("RGB"))


@effect("countdown", "Обратный отсчёт")
def fx_countdown(arr, c):
    img = Image.fromarray(arr).convert("RGBA")
    secs = max(0, c.fx.get("from", 137) - int(c.lt * 6))
    mm, ss = secs // 60, secs % 60
    lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    k = ease(c.p * 4)
    y = 100 - (1 - k) * 80
    units = ["MIN", "SEC"] if c.plan.get("lang") == "en" else ["МИН", "СЕК"]
    for i, val in enumerate([f"{mm:02d}", f"{ss:02d}"]):
        x = W / 2 - 190 + i * 210
        lay.alpha_composite(shadow_layer((W, H), (x, y, x + 170, y + 170), 24))
        d.rounded_rectangle((x, y, x + 170, y + 170), 24, fill=(22, 22, 24, int(240 * k)))
        d.line([(x, y + 85), (x + 170, y + 85)], fill=(0, 0, 0, int(255 * k)), width=3)
        d.text((x + 85, y + 87), val, font=font("black", 118), fill=(255, 255, 255, int(255 * k)), anchor="mm")
        d.text((x + 85, y + 190), units[i], font=font("bold", 20), fill=(255, 255, 255, int(200 * k)), anchor="mm")
    d.text((W / 2 + 5, y + 85), ":", font=font("black", 96), fill=(255, 255, 255, int(255 * k)), anchor="mm")
    return np.asarray(Image.alpha_composite(img, lay).convert("RGB"))


TIER_COLORS = {"S": (255, 127, 127), "A": (255, 191, 127), "B": (255, 223, 127),
               "C": (191, 255, 127), "D": (127, 191, 255), "F": (191, 127, 255)}


@effect("tier_list", "Тир-лист")
def fx_tier(arr, c):
    img = Image.fromarray(arr).convert("RGBA")
    items = c.fx.get("items", {"S": "Claude", "A": "templates", "B": "timelines", "C": "apps", "D": "", "F": "by hand"}
                     if c.plan.get("lang") == "en" else
                     {"S": "Claude", "A": "шаблоны", "B": "таймлайн", "C": "приложения", "D": "", "F": "вручную"})
    rows = c.fx.get("rows", list(TIER_COLORS.keys()))
    k = ease(c.p * 2.5)
    x0 = -460 + 490 * k
    y0 = 560
    rh = 74
    panel = (x0, y0 - 14, x0 + 440, y0 + rh * len(rows) + 4)
    img.alpha_composite(shadow_layer((W, H), panel, 20))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle(panel, 20, fill=(28, 28, 32, 235))
    for i, r in enumerate(rows):
        y = y0 + i * rh
        d.rounded_rectangle((x0 + 12, y, x0 + 72, y + 60), 10, fill=TIER_COLORS.get(r, (200, 200, 200)) + (255,))
        d.text((x0 + 42, y + 31), r, font=font("black", 34), fill=(30, 30, 30), anchor="mm")
        label = items.get(r, "")
        appear = ease(c.p * 4 - 0.6 - i * 0.35)
        if label and appear > 0:
            tw = font("bold", 26).getlength(label) + 30
            d.rounded_rectangle((x0 + 86, y + 10, x0 + 86 + tw, y + 52), 10, fill=(70, 70, 78, int(255 * appear)))
            d.text((x0 + 101, y + 31), label, font=font("bold", 26), fill=(255, 255, 255, int(255 * appear)), anchor="lm")
    title = c.fx.get("title")
    if title:
        d.text((W / 2, 200), title, font=font("serif", 56), fill=(255, 225, 120, int(255 * k)), anchor="mm",
               stroke_width=2, stroke_fill=(0, 0, 0, 120))
    return np.asarray(img.convert("RGB"))


@effect("dot_reveal", "Проявление из точек")
def fx_dots(arr, c):
    step = 14
    small = Image.fromarray(arr).resize((W // step, H // step), Image.BILINEAR)
    s = np.asarray(small).astype(np.float32)
    lum = s @ np.array([0.3, 0.59, 0.11]) / 255
    out = Image.new("RGB", (W, H), (12, 10, 10))
    d = ImageDraw.Draw(out)
    k = ease(c.p * 1.6)
    hh, ww = lum.shape
    for y in range(hh):
        for x in range(ww):
            r = (step / 2) * (0.25 + 0.85 * lum[y, x]) * min(1, k * 1.5)
            if r < 0.6:
                continue
            col = (int(255 * (0.7 + 0.3 * lum[y, x])), int(150 * lum[y, x] + 60), int(60 * lum[y, x] + 20))
            cx, cy = x * step + step / 2, y * step + step / 2
            d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=col)
    mix = ease((c.p - 0.6) / 0.4)
    return (np.asarray(out) * (1 - mix) + arr * mix).astype(np.uint8)


@effect("shortcut_rain", "Дождь из клавиш")
def fx_rain(arr, c):
    img = Image.fromarray(arr).convert("RGBA")
    keys = c.fx.get("keys", ["esc", "tab", "cmd", "enter", "shift", "opt", "Z", "C", "V", "⌘"])
    rnd = random.Random(11)
    for n in range(26):
        key = rnd.choice(keys)
        x = rnd.uniform(20, W - 140)
        delay = rnd.uniform(0, 0.5)
        speed = rnd.uniform(900, 1500)
        y = -120 + (c.lt - delay) * speed
        if y < -110:
            continue
        y = min(y, rnd.uniform(380, 700))
        ang = rnd.uniform(-35, 35)
        f = font("bold", 30)
        tw = int(f.getlength(key)) + 46
        cap = Image.new("RGBA", (tw + 12, 86), (0, 0, 0, 0))
        cd = ImageDraw.Draw(cap)
        cd.rounded_rectangle((6, 10, tw + 6, 80), 14, fill=(180, 180, 186, 255))
        cd.rounded_rectangle((6, 4, tw + 6, 72), 14, fill=(250, 250, 252, 255))
        cd.text((6 + tw / 2, 38), key, font=f, fill=(40, 40, 40), anchor="mm")
        cap = cap.rotate(ang, expand=True, resample=Image.BICUBIC)
        img.alpha_composite(cap, (int(x), int(y)))
    return np.asarray(img.convert("RGB"))


@effect("scribble", "Каракули")
def fx_scribble(arr, c):
    img = Image.fromarray(arr).convert("RGBA")
    d = ImageDraw.Draw(img)
    k = ease(c.p * 2)
    cx, cy = c.fx_c * W, c.fy_c * H
    col = c.fx.get("color", (255, 230, 60))
    col = tuple(col) + (255,)
    pts = []
    n = int(140 * k)
    for i in range(n):
        a = i / 140 * 2 * math.pi * 1.15 - 1.2
        rr = 1 + 0.06 * math.sin(i * 0.4)
        pts.append((cx + math.cos(a) * 200 * rr, cy + math.sin(a) * 240 * rr))
    if len(pts) > 1:
        d.line(pts, fill=col, width=9, joint="curve")
    k2 = ease(c.p * 2 - 0.8)
    if k2 > 0:
        ax, ay = cx + 300, cy + 380
        bx, by = ax + (cx + 150 - ax) * k2, ay + (cy + 220 - ay) * k2
        d.line([(ax, ay), (bx, by)], fill=col, width=9)
        if k2 > 0.95:
            d.line([(bx, by), (bx + 10, by + 50)], fill=col, width=9)
            d.line([(bx, by), (bx + 50, by + 8)], fill=col, width=9)
    note = c.fx.get("text")
    if note and k2 > 0.5:
        d.text((cx + 210, cy + 440), note, font=font("serif", 54), fill=col, anchor="mm")
    return np.asarray(img.convert("RGB"))


@effect("pullback", "Отъезд камеры")
def fx_pullback(arr, c):
    k = ease(c.p * 1.3)
    n = 1 + 2 * k  # от 1 кадра к сетке 5x5
    z = 1 / (1 + 4 * k)
    tile = Image.fromarray(arr).resize((max(1, int(W * z)), max(1, int(H * z))), Image.LANCZOS)
    out = Image.new("RGB", (W, H), (10, 10, 10))
    tw, th = tile.width, tile.height
    gap = int(8 * k)
    cols = int(math.ceil(W / (tw + gap))) + 2
    rows = int(math.ceil(H / (th + gap))) + 2
    ox = W / 2 - tw / 2
    oy = H / 2 - th / 2
    for j in range(-rows, rows + 1):
        for i in range(-cols, cols + 1):
            x = int(ox + i * (tw + gap))
            y = int(oy + j * (th + gap))
            if x > W or y > H or x + tw < 0 or y + th < 0:
                continue
            t = tile if (i == 0 and j == 0) else Image.blend(tile, Image.new("RGB", tile.size, (0, 0, 0)), 0.35)
            out.paste(t, (x, y))
    word = c.fx.get("text")
    if word and k > 0.6:
        ImageDraw.Draw(out).text((W / 2, H / 2 + th / 2 + 60), word, font=font("serif", 70),
                                 fill=(255, 225, 120), anchor="mm", stroke_width=2, stroke_fill=(0, 0, 0))
    return np.asarray(out)


@effect("phone_fan", "Веер телефонов")
def fx_phones(arr, c):
    img = Image.fromarray(arr).convert("RGBA")
    k = ease(c.p * 2.5)
    pw, ph = 190, 380
    thumb = Image.fromarray(arr).resize((pw - 16, ph - 16))
    for i, ang in enumerate([24, 8, -8, -24]):
        ph_img = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
        pd = ImageDraw.Draw(ph_img)
        pd.rounded_rectangle((0, 0, pw - 1, ph - 1), 26, fill=(20, 20, 22, 255))
        mask = Image.new("L", thumb.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, thumb.width - 1, thumb.height - 1), 20, fill=255)
        ph_img.paste(thumb, (8, 8), mask)
        a = ang * k
        r = ph_img.rotate(a, expand=True, resample=Image.BICUBIC)
        x = int(W / 2 - r.width / 2 + (i - 1.5) * 120 * k)
        y = int(H - 520 + abs(i - 1.5) * 30 * k + (1 - k) * 400)
        img.alpha_composite(r, (x, y))
    en = c.plan.get("lang") == "en"
    title = c.fx.get("text", n_effects(c.plan).lower() + ("\nzero editing apps." if en else "\nноль программ."))
    d = ImageDraw.Draw(img)
    for i, ln in enumerate(title.split("\n")):
        f = font("bold", 50)
        tw = f.getlength(ln)
        y = 160 + i * 70
        if i == 1:
            d.rectangle((W / 2 - tw / 2 - 12, y - 34, W / 2 + tw / 2 + 12, y + 34), fill=(255, 255, 255, int(240 * k)))
            d.text((W / 2, y), ln, font=f, fill=(20, 20, 20, int(255 * k)), anchor="mm")
        else:
            d.text((W / 2, y), ln, font=f, fill=(255, 255, 255, int(255 * k)), anchor="mm",
                   stroke_width=2, stroke_fill=(0, 0, 0, 140))
    return np.asarray(img.convert("RGB"))


@effect("flash_cut", "Вспышка")
def fx_flash(arr, c):
    a = max(0.0, 1 - c.lt / 0.25)
    z = 1.08 if c.lt < 0.25 else 1.0
    out = zoom(arr, z, c.fx_c, c.fy_c).astype(np.float32)
    return (out * (1 - a) + 255 * a).astype(np.uint8)


# ---------------------------------------------------------------- интерфейс поверх
def draw_counter(img, idx, total, label, appear):
    d = ImageDraw.Draw(img)
    f1, f2 = font("bold", 22), font("bold", 24)
    num = f"{idx:02d}/{total:02d}"
    w1 = f1.getlength(num) + 22
    w2 = f2.getlength(label) + 24
    x, y = 24, 70
    a = int(255 * appear)
    img.alpha_composite(shadow_layer(img.size, (x, y, x + w1 + w2 + 8, y + 44), 22, 10, 70))
    d.rounded_rectangle((x, y, x + w1 + w2 + 8, y + 44), 22, fill=(30, 30, 30, int(200 * appear)))
    d.rounded_rectangle((x + 4, y + 4, x + 4 + w1, y + 40), 18, fill=(239, 108, 58, a))
    d.text((x + 4 + w1 / 2, y + 22), num, font=f1, fill=(255, 255, 255, a), anchor="mm")
    d.text((x + w1 + 16, y + 22), label, font=f2, fill=(255, 255, 255, a), anchor="lm")


def draw_checklist(img, names, cur, title):
    d = ImageDraw.Draw(img)
    cw, rh, vis = 230, 30, 10
    x, y = W - cw - 18, 300
    start = max(0, min(cur - 3, len(names) - vis))
    shown = names[start:start + vis]
    hgt = 60 + rh * len(shown) + 12
    img.alpha_composite(shadow_layer(img.size, (x, y, x + cw, y + hgt), 18, 14, 80))
    d.rounded_rectangle((x, y, x + cw, y + hgt), 18, fill=(255, 255, 255, 245))
    d.text((x + 16, y + 18), "• Notes", font=font("bold", 14), fill=(239, 108, 58))
    d.text((x + 16, y + 34), title, font=font("bold", 20), fill=(20, 20, 20))
    d.rounded_rectangle((x + cw - 64, y + 34, x + cw - 14, y + 56), 11, fill=(25, 25, 25))
    d.text((x + cw - 39, y + 45), f"{cur + 1:02d}/{len(names):02d}", font=font("bold", 13), fill="white", anchor="mm")
    for i, nm in enumerate(shown):
        gi = start + i
        yy = y + 68 + i * rh
        done = gi < cur
        if done:
            d.ellipse((x + 16, yy, x + 36, yy + 20), fill=(240, 176, 30))
            d.line([(x + 21, yy + 10), (x + 25, yy + 15), (x + 32, yy + 6)], fill="white", width=3)
        else:
            d.ellipse((x + 16, yy, x + 36, yy + 20), outline=(180, 180, 180), width=2)
        f = font("bold", 17) if gi == cur else font("regular", 17)
        col = (20, 20, 20) if gi == cur else ((150, 150, 150) if done else (60, 60, 60))
        d.text((x + 46, yy + 10), "/" + nm, font=f, fill=col, anchor="lm")


def draw_caption(img, text, appear):
    d = ImageDraw.Draw(img)
    s = pop(appear)
    fs = max(4, int(64 * s))
    d.text((W / 2, int(H * 0.62)), text, font=font("black", fs), fill=(255, 255, 255), anchor="mm",
           stroke_width=4, stroke_fill=(0, 0, 0, 170))


# ---------------------------------------------------------------- рендер
def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=r_frame_rate:format=duration", "-of", "json", path],
                         capture_output=True, text=True, check=True).stdout
    j = json.loads(out)
    num, den = j["streams"][0]["r_frame_rate"].split("/")
    return float(num) / float(den), float(j["format"]["duration"])


def has_audio(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                          "-of", "csv=p=0", path], capture_output=True, text=True).stdout
    return bool(out.strip())


AUTO_ORDER = ["vertigo", "locked_on", "glitter_spotlight", "backdrop_word", "digital_zoom", "the_bill",
              "reject_stamp", "giant_captions", "dot_reveal", "tier_list", "red_collage", "phone_fan",
              "shortcut_rain", "scribble", "moody", "countdown", "pullback"]


def auto_plan(duration, every=None, tail=0.0):
    if not every:  # каждый эффект один раз на всю длину ролика
        every = max(0.8, (duration - tail) / len(AUTO_ORDER))
    effects, t, i = [], 0.0, 0
    while t < duration - tail - 0.3 and i < len(AUTO_ORDER):
        name = AUTO_ORDER[i % len(AUTO_ORDER)]
        effects.append({"name": name, "start": round(t, 2), "end": round(min(t + every, duration - tail), 2)})
        t += every
        i += 1
    return {"counter": True, "checklist": True, "effects": effects}


def render(inp, outp, plan, fps_out=None, crf=19, hd=False):
    fps, dur = probe(inp)
    fps = fps_out or fps
    effects = sorted(plan.get("effects", []), key=lambda e: e["start"])
    for e in effects:
        if e["name"] not in EFFECTS:
            sys.exit(f"Неизвестный эффект: {e['name']}. Список: python fx.py --list")
    lab = LABELS_EN if plan.get("lang") == "en" else LABELS
    names = [e.get("label") or lab[e["name"]] for e in effects]
    plan["_n"] = len([e for e in effects if not e.get("hide_ui")])
    slugs = [e["name"].replace("_", "-") for e in effects if not e.get("hide_ui")]
    caps = plan.get("captions", [])
    if plan.get("background"):
        plan["_bg"] = Image.open(plan["background"]).convert("RGBA").resize((W, H))
    dec = subprocess.Popen(["ffmpeg", "-v", "error", "-i", inp, "-vf",
                            f"fps={fps},scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}",
                            "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
    enc_cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
               "-r", str(fps), "-i", "-"]
    if has_audio(inp):
        enc_cmd += ["-i", inp, "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "160k", "-shortest"]
    if hd:
        enc_cmd += ["-vf", "scale=1080:1920:flags=lanczos"]
    enc_cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", outp]
    enc = subprocess.Popen(enc_cmd, stdin=subprocess.PIPE)
    fsize = W * H * 3
    i = 0
    total_frames = int(dur * fps)
    while True:
        raw = dec.stdout.read(fsize)
        if len(raw) < fsize:
            break
        t = i / fps
        arr = np.frombuffer(raw, np.uint8).reshape(H, W, 3)
        cur = -1
        for k, e in enumerate(effects):
            if e["start"] <= t < e["end"]:
                cur = k
        if cur >= 0:
            e = effects[cur]
            arr = EFFECTS[e["name"]](arr, Ctx(t, e["start"], e["end"], e, plan, i))
        img = Image.fromarray(arr).convert("RGBA")
        ui = cur >= 0 and not effects[cur].get("hide_ui")
        if ui and plan.get("counter", True):
            draw_counter(img, cur + 1, plan["_n"], names[cur], ease((t - effects[cur]["start"]) / 0.2))
        if ui and plan.get("checklist", True):
            draw_checklist(img, slugs, cur, plan.get("checklist_title",
                           "Effects to try" if plan.get("lang") == "en" else "Эффекты"))
        for cp in caps:
            if cp["start"] <= t < cp["end"]:
                draw_caption(img, cp["text"], (t - cp["start"]) / 0.12)
        try:
            enc.stdin.write(img.convert("RGB").tobytes())
        except BrokenPipeError:  # звук короче видео: ffmpeg закончил по -shortest
            break
        i += 1
        if i % 50 == 0:
            print(f"  кадр {i}/{total_frames}", file=sys.stderr)
    try:
        enc.stdin.close()
    except BrokenPipeError:
        pass
    enc.wait()
    dec.kill()
    dec.wait()
    print(f"Готово: {outp}")


def main():
    ap = argparse.ArgumentParser(description="Claude Video Effects")
    ap.add_argument("input", nargs="?")
    ap.add_argument("output", nargs="?")
    ap.add_argument("--plan", help="JSON с планом эффектов")
    ap.add_argument("--auto", action="store_true", help="все эффекты по кругу")
    ap.add_argument("--every", type=float, default=None, help="длина одного эффекта в --auto, с (по умолчанию делится поровну)")
    ap.add_argument("--start", type=float, default=0.0, help="с какой секунды начинать эффекты в --auto")
    ap.add_argument("--lang", choices=["ru", "en"], default="ru", help="язык надписей")
    ap.add_argument("--tail", type=float, default=0.0, help="сколько секунд в конце оставить без эффектов")
    ap.add_argument("--green", action="store_true", help="у аватара зелёный фон")
    ap.add_argument("--background", help="картинка вместо зелёного фона")
    ap.add_argument("--hd", action="store_true", help="на выходе 1080x1920 (по умолчанию 720x1280)")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    if a.list:
        for k in EFFECTS:
            print(f"{k:20s} {LABELS[k]}")
        return
    if not a.input or not a.output:
        ap.error("нужны input и output")
    if a.plan:
        plan = json.load(open(a.plan, encoding="utf-8"))
    elif a.auto:
        _, dur = probe(a.input)
        plan = auto_plan(dur - a.start, a.every, a.tail)
        for e in plan["effects"]:
            e["start"] = round(e["start"] + a.start, 2)
            e["end"] = round(e["end"] + a.start, 2)
    else:
        ap.error("укажите --plan или --auto")
    if a.lang != "ru" or "lang" not in plan:
        plan["lang"] = a.lang
    if a.green:
        plan["green_screen"] = True
    if a.background:
        plan["background"] = a.background
        plan["green_screen"] = True
    render(a.input, a.output, plan, hd=a.hd)


if __name__ == "__main__":
    main()
