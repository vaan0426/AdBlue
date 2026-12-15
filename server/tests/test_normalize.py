import pytest

from app.normalize import normalize_card, normalize_registration


@pytest.mark.parametrize("raw,expected", [
    ("0001193046", "0001193046"),
    ("1193046", "0001193046"),          # без водещи нули
    (" 0001193046 ", "0001193046"),
    ("CB3501TO0001234567", "0001234567"),  # стар запис: рег. номер слепен пред картата
    ("0x00123456", "0001193046"),       # HEX с префикс
    ("12AB56", "0001223510"),           # HEX с букви
    ("4294967295", "4294967295"),       # максимум 32 бита
])
def test_card_ok(raw, expected):
    assert normalize_card(raw) == expected


@pytest.mark.parametrize("raw", ["", None, "0", "0000000000", "4294967296", "12345678901", "ХАХА", "CB2652CO"])
def test_card_rejected(raw):
    with pytest.raises(ValueError):
        normalize_card(raw)


def test_digits_are_decimal_not_hex():
    # 8 цифри без букви се приемат като десетично (така ги пази старата система)
    assert normalize_card("12345678") == "0012345678"


@pytest.mark.parametrize("raw,expected", [
    ("CB1732ЕО", "CB1732EO"),      # кирилски Е и О
    ("св 1234 ав", "CB1234AB"),     # малки кирилски + интервали
    ("CB-2652-CO", "CB2652CO"),
    (None, ""),
])
def test_registration(raw, expected):
    assert normalize_registration(raw) == expected
