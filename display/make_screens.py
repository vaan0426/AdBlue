"""Фонове за екраните на Kinco GL043E (480x272) + схема къде се поставят обектите в DTools.
Екран 0  – Зареждане (лого + прогрес бар, 4x21)
Екран 10 – Готов (лого + „Поднесете карта“ + съобщение 4x7)
Екран 11 – Зареждане на МПС (рег. номер с големи букви 4x11, литри 4x3, STOP долу вдясно 0x1)
Екран 12 – Калибрация (отчетено 4x4, реално 4x5, бутони + − ++ −− ГОТОВО ОТКАЗ)"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

D = Path(__file__).parent
W, H = 480, 272
BLUE = (0x21, 0x39, 0x8F)
LIGHT = (0xF4, 0xF7, 0xFA)
GREY = (0x59, 0x63, 0x6E)
logo = Image.open(D / "transpress-logo@2x.png").convert("RGBA")


def font(sz, bold=True):
    for f in (("C:/Windows/Fonts/segoeuib.ttf" if bold else "C:/Windows/Fonts/segoeui.ttf"), "C:/Windows/Fonts/arialbd.ttf"):
        try:
            return ImageFont.truetype(f, sz)
        except OSError:
            pass
    return ImageFont.load_default()


def fit(img, w, h):
    s = min(w / img.width, h / img.height)
    return img.resize((round(img.width * s), round(img.height * s)), Image.LANCZOS)


def save(img, name):
    img.convert("RGB").save(D / f"{name}.png")
    img.convert("RGB").save(D / f"{name}.bmp")


# ---------------------------------------------------------------- 0: зареждане (голямо лого)
im = Image.new("RGBA", (W, H), BLUE)
l = fit(logo, 464, 90)
im.alpha_composite(l, ((W - l.width) // 2, 40))
d = ImageDraw.Draw(im)
d.text((W // 2, 168), "AdBlue · зареждане на системата", fill=(200, 215, 255), font=font(20, False), anchor="mm")
d.rounded_rectangle([20, 196, 460, 232], radius=8, outline="white", width=3)  # рамка за прогрес бара
save(im, "screen0_loading")
PROGRESS = (23, 199, 457, 229)

# ---------------------------------------------------------------- 10: готов (голямо лого)
im = Image.new("RGBA", (W, H), BLUE)
l = fit(logo, 464, 90)
im.alpha_composite(l, ((W - l.width) // 2, 30))
d = ImageDraw.Draw(im)
d.text((W // 2, 150), "AdBlue", fill="white", font=font(38), anchor="mm")
d.text((W // 2, 195), "Поднесете карта", fill=(200, 215, 255), font=font(22), anchor="mm")
save(im, "screen10_idle")
MSG10 = (40, 222, 440, 258)

# ---------------------------------------------------------------- 11: зареждане на МПС
im = Image.new("RGBA", (W, H), LIGHT)
d = ImageDraw.Draw(im)
d.rectangle([0, 0, W, 6], fill=BLUE)
d.text((20, 16), "МПС", fill=GREY, font=font(15, False))
d.text((20, 112), "Налято", fill=GREY, font=font(15, False))
d.text((300, 170), "литра", fill=GREY, font=font(22, False))
d.line([20, 104, 460, 104], fill=(0xD8, 0xDE, 0xE4), width=2)
save(im, "screen11_fill")
REG11 = (20, 34, 460, 100)
LIT11 = (20, 130, 290, 205)
CNT11 = (20, 222, 220, 258)
STOP11 = (330, 196, 470, 264)

# ---------------------------------------------------------------- 12: калибрация
im = Image.new("RGBA", (W, H), LIGHT)
d = ImageDraw.Draw(im)
d.rectangle([0, 0, W, 34], fill=BLUE)
d.text((W // 2, 17), "КАЛИБРАЦИЯ", fill="white", font=font(20), anchor="mm")
d.text((20, 46), "Отчетено от колонката", fill=GREY, font=font(14, False))
d.text((250, 46), "Реално в съда", fill=GREY, font=font(14, False))
d.text((196, 80), "L", fill=GREY, font=font(22, False))
d.text((440, 80), "L", fill=GREY, font=font(22, False))
save(im, "screen12_cal")
MEAS12 = (20, 66, 190, 112)
REAL12 = (250, 66, 435, 112)
BTN12 = {"−−": (20, 128, 120, 180), "−": (130, 128, 230, 180), "+": (250, 128, 350, 180), "++": (360, 128, 460, 180),
         "ОТКАЗ": (20, 200, 220, 262), "ГОТОВО": (260, 200, 460, 262)}
COIL = {"+": 2, "−": 3, "++": 4, "−−": 5, "ГОТОВО": 6, "ОТКАЗ": 7}

# ---------------------------------------------------------------- схема за DTools
items = {
    "screen0_loading": [(PROGRESS, "Bar Picture 4x21 (0–100)")],
    "screen10_idle": [(MSG10, "Message Display 4x7")],
    "screen11_fill": [(REG11, "ASCII Display 4x11, 16 зн, ГОЛЕМИ"), (LIT11, "Number 4x3, 2 знака"),
                      (CNT11, "Number 4x10 (сек)"), (STOP11, "STOP  0x1")],
    "screen12_cal": [(MEAS12, "Number 4x4"), (REAL12, "Number 4x5")] +
                    [(r, f"{k}  0x{COIL[k]}") for k, r in BTN12.items()],
}
titles = {"screen0_loading": "Екран 0 – Зареждане", "screen10_idle": "Екран 10 – Готов",
          "screen11_fill": "Екран 11 – МПС и литри", "screen12_cal": "Екран 12 – Калибрация"}
sheet = Image.new("RGB", (W * 2 + 30, H * 2 + 70), "white")
sd = ImageDraw.Draw(sheet)
for i, (name, objs) in enumerate(items.items()):
    ox, oy = (i % 2) * (W + 30), (i // 2) * (H + 35) + 28
    bg = Image.open(D / f"{name}.png").convert("RGB")
    od = ImageDraw.Draw(bg)
    for (x1, y1, x2, y2), label in objs:
        od.rectangle([x1, y1, x2, y2], outline=(230, 0, 0), width=2)
        od.text((x1 + 4, y1 + 2), f"{label}  [{x1},{y1} {x2 - x1}x{y2 - y1}]", fill=(230, 0, 0), font=font(11))
    sheet.paste(bg, (ox, oy))
    sd.text((ox, oy - 22), titles[name], fill="black", font=font(16))
sheet.save(D / "LAYOUT_dtools.png")
print("ok")
