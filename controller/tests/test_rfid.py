import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from adblue_station.rfid import FrameParser, HidKeyDecoder, text_to_card  # noqa: E402

# KEY_0..KEY_9 в Linux input
KEYCODE = {"1": 2, "2": 3, "3": 4, "4": 5, "5": 6, "6": 7, "7": 8, "8": 9, "9": 10, "0": 11}


def typed(dec, text):
    out = [dec.key(KEYCODE[ch]) for ch in text]
    return [c for c in out if c] + [c for c in [dec.key(28)] if c]


def test_hid_reader_card_from_site():
    """Карта, прочетена на място на 14.12.2026 с Gwiot USB-Reader."""
    assert typed(HidKeyDecoder(), "0001000003") == ["0001000003"]


def test_hid_two_cards_and_empty_enter():
    d = HidKeyDecoder()
    assert d.key(28) is None
    assert typed(d, "0001193046") == ["0001193046"]
    assert typed(d, "0001000002") == ["0001000002"]


def rdm6300(card_id: int, version: int = 0x0A) -> bytes:
    data = f"{version:02X}{card_id:08X}"
    cs = 0
    for i in range(0, 10, 2):
        cs ^= int(data[i:i + 2], 16)
    return b"\x02" + f"{data}{cs:02X}".encode() + b"\x03"


def test_decimal_line():
    assert FrameParser().feed(b"0001193046\r\n") == ["0001193046"]


def test_split_across_reads():
    p = FrameParser()
    assert p.feed(b"00011") == []
    assert p.feed(b"93046\r\n0001000002\n") == ["0001193046", "0001000002"]


def test_rdm6300_frame():
    assert FrameParser().feed(rdm6300(1193046)) == ["0001193046"]


def test_rdm6300_bad_checksum_ignored():
    f = bytearray(rdm6300(1193046))
    f[-2] = ord("0") if f[-2] != ord("0") else ord("1")
    assert FrameParser().feed(bytes(f)) == []


def test_garbage_does_not_block():
    p = FrameParser()
    assert p.feed(b"\x00\xff" * 50) == []
    assert p.feed(b"0001193046\n") == ["0001193046"]


def test_hex_formats():
    assert text_to_card("00123456") == "0001193046"      # 8 HEX
    assert text_to_card("0A00123456") == "0001193046"    # 10 HEX с версия
    assert text_to_card("00123456", "decimal") == "0000123456"
