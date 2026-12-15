"""Картинки за дисплея Kinco GL043E (480x272): бялото лого на Транспрес върху синия цвят на марката (#21398f)."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

D = Path(__file__).parent
BLUE = (0x21, 0x39, 0x8F)
logo = Image.open(D / "transpress-logo@2x.png").convert("RGBA")


def fit(img, w, h):
    s = min(w / img.width, h / img.height)
    return img.resize((round(img.width * s), round(img.height * s)), Image.LANCZOS)


def font(sz):
    for f in ("C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf"):
        try:
            return ImageFont.truetype(f, sz)
        except OSError:
            pass
    return ImageFont.load_default()


def save(img, name):
    img.convert("RGB").save(D / f"{name}.png")
    img.convert("RGB").save(D / f"{name}.bmp")  # 24-bit BMP – най-сигурно за по-стари HMI


# 1) Лента за горната част на всеки екран: 480x64
band = Image.new("RGBA", (480, 64), BLUE)
l = fit(logo, 400, 44)
band.alpha_composite(l, ((480 - l.width) // 2, (64 - l.height) // 2))
save(band, "logo_band_480x64")

# 2) Начален екран (цял): 480x272
spl = Image.new("RGBA", (480, 272), BLUE)
l = fit(logo, 420, 60)
spl.alpha_composite(l, ((480 - l.width) // 2, 70))
d = ImageDraw.Draw(spl)
d.text((240, 175), "AdBlue", fill="white", font=font(40), anchor="mm")
d.text((240, 220), "Поднесете карта", fill=(200, 215, 255), font=font(22), anchor="mm")
save(spl, "splash_480x272")

print("готово:", sorted(p.name for p in D.glob("*_4*")))
