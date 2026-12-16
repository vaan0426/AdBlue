"""Нормализиране на номера на карти и регистрационни номера.

Каноничен номер на карта = 10-цифрено десетично число на 32-битовия UID
(форматът на старата система, напр. "0001193046").
"""
import re

# Кирилски букви, допустими в БГ рег. номера -> латиница (след upper()).
_CYR_TO_LAT = str.maketrans("АВЕКМНОРСТУХ", "ABEKMHOPCTYX")

_LEGACY_GLUED = re.compile(r"[A-Z0-9А-Я]+?(\d{10})")  # напр. CB9494TO0001234567
_HEX = re.compile(r"(?:0X)?([0-9A-F]{1,8})")


def normalize_registration(value) -> str:
    if value is None:
        return ""
    s = re.sub(r"[\s\-.]", "", str(value)).upper()
    return s.translate(_CYR_TO_LAT)


def normalize_card(value) -> str:
    """Връща 10-цифрен десетичен номер или вдига ValueError.

    Приема:
      * само цифри (до 10)            -> десетично
      * 1–8 HEX знака с поне една буква (или 0x...) -> HEX UID
      * стар запис "<рег.номер><10 цифри>" -> последните 10 цифри
    """
    if value is None:
        raise ValueError("празен номер на карта")
    s = re.sub(r"[\s\-:]", "", str(value)).upper()
    if not s:
        raise ValueError("празен номер на карта")

    if s.isdigit():
        if len(s) > 10:
            raise ValueError(f"твърде дълъг номер: {value!r}")
        v = int(s)
    elif m := _HEX.fullmatch(s):
        v = int(m.group(1), 16)
    elif m := _LEGACY_GLUED.fullmatch(s):
        v = int(m.group(1))
    else:
        raise ValueError(f"неразпознат формат на карта: {value!r}")

    if v > 0xFFFFFFFF:
        raise ValueError(f"номерът е извън 32 бита: {value!r}")
    if v == 0:
        raise ValueError("нулев номер на карта")
    return f"{v:010d}"
