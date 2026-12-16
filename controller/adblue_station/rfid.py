"""RFID четец по сериен порт. Поддържа двата най-чести формата при 125 kHz (EM4100) четци:

* ASCII ред: "0001193046\\r\\n" (10 цифри десетично) или HEX ("00123456", "0A00123456")
* Двоичен кадър RDM6300: STX + 10 HEX (2 версия + 8 номер) + 2 HEX контролна сума + ETX
"""
import logging
import threading
import time

from .normalize import normalize_card

log = logging.getLogger("rfid")
STX, ETX = 0x02, 0x03
HEXCH = set("0123456789ABCDEF")


def _hex_tail(s: str) -> str:
    return normalize_card(str(int(s[-8:], 16)))  # последните 4 байта = номерът на картата


def text_to_card(s: str, fmt: str = "auto") -> str:
    """auto: 10 цифри -> десетично (форматът на старата система); 8 или 10 HEX знака -> HEX."""
    s = s.strip().upper()
    if fmt == "decimal":
        return normalize_card(s)
    if fmt == "hex":
        return _hex_tail(s)
    if s.isdigit() and len(s) == 10:
        return normalize_card(s)
    if len(s) in (8, 10) and set(s) <= HEXCH:
        return _hex_tail(s)
    return normalize_card(s)


class FrameParser:
    def __init__(self, fmt: str = "auto"):
        self.fmt = fmt
        self.buf = bytearray()

    def feed(self, data: bytes) -> list[str]:
        self.buf += data
        out: list[str] = []
        while self.buf:
            stx = self.buf.find(bytes([STX]))
            nl = min([i for i in (self.buf.find(b"\r"), self.buf.find(b"\n")) if i >= 0], default=-1)
            if nl >= 0 and (stx < 0 or nl < stx):  # ASCII ред
                line = bytes(self.buf[:nl]).decode("ascii", "ignore")
                del self.buf[:nl + 1]
                if line.strip():
                    self._add(out, lambda: text_to_card(line, self.fmt), line)
                continue
            if stx >= 0:
                etx = self.buf.find(bytes([ETX]), stx + 1)
                if etx < 0:
                    if len(self.buf) - stx > 32:
                        del self.buf[:stx + 1]  # счупен кадър
                        continue
                    break
                frame = bytes(self.buf[stx + 1:etx]).decode("ascii", "ignore").strip().upper()
                del self.buf[:etx + 1]
                self._add(out, lambda: self._frame_card(frame), frame)
                continue
            if len(self.buf) > 64:
                self.buf.clear()
            break
        return out

    def _frame_card(self, frame: str) -> str:
        if len(frame) == 12 and set(frame) <= HEXCH:  # RDM6300 с контролна сума
            data, cs = frame[:10], int(frame[10:], 16)
            x = 0
            for i in range(0, 10, 2):
                x ^= int(data[i:i + 2], 16)
            if x != cs:
                raise ValueError(f"грешна контролна сума: {frame}")
            return _hex_tail(data)
        return text_to_card(frame, self.fmt)

    @staticmethod
    def _add(out, fn, raw):
        try:
            out.append(fn())
        except ValueError as e:
            log.warning("нечетим код от четеца %r: %s", raw, e)


class _Repeat:
    """Потиска повторно прочитане на същата карта, докато се държи до четеца."""

    def __init__(self, cfg, on_card):
        self.cfg, self.on_card = cfg, on_card
        self._last: tuple[str, float] = ("", 0.0)

    def emit(self, card: str):
        now = time.monotonic()
        if card == self._last[0] and now - self._last[1] < self.cfg.repeat_ignore_s:
            self._last = (card, now)
            return
        self._last = (card, now)
        self.on_card(card)


# Linux input: KEY_1..KEY_0 = 2..11, A-F, Enter = 28, KP Enter = 96, KP цифри
HID_KEYS = {2: "1", 3: "2", 4: "3", 5: "4", 6: "5", 7: "6", 8: "7", 9: "8", 10: "9", 11: "0",
            30: "A", 48: "B", 46: "C", 32: "D", 18: "E", 33: "F",
            79: "1", 80: "2", 81: "3", 75: "4", 76: "5", 77: "6", 71: "7", 72: "8", 73: "9", 82: "0"}
HID_ENTER = {28, 96}
EV_KEY, KEY_DOWN = 1, 1
INPUT_EVENT = "llHHi"  # struct input_event (64-битово)


class HidKeyDecoder:
    """Превръща натисканията на клавиши от USB четеца в номера на карти."""

    def __init__(self, fmt: str = "auto"):
        self.fmt, self.buf = fmt, ""

    def key(self, code: int) -> str | None:
        if code in HID_ENTER:
            text, self.buf = self.buf, ""
            if not text:
                return None
            try:
                return text_to_card(text, self.fmt)
            except ValueError as e:
                log.warning("нечетим код от четеца %r: %s", text, e)
                return None
        self.buf = (self.buf + HID_KEYS.get(code, ""))[-32:]
        return None


class HidRfid(threading.Thread):
    """USB четец, който се представя като клавиатура (напр. Gwiot USB-Reader 0416:5021).
    Устройството се заключва (EVIOCGRAB), за да не „пише“ номерата в конзолата."""

    def __init__(self, cfg, on_card):
        super().__init__(name="rfid-hid", daemon=True)
        self.cfg, self.rep = cfg, _Repeat(cfg, on_card)
        self.dec = HidKeyDecoder(cfg.format)
        self.running = True
        self.connected = False  # за дневника на събитията

    def run(self):
        import fcntl
        import glob
        import os
        import struct
        size = struct.calcsize(INPUT_EVENT)
        while self.running:
            paths = sorted(glob.glob(self.cfg.port))
            if not paths:
                self.connected = False
                log.error("RFID четец %s не е намерен – нов опит след 5 s", self.cfg.port)
                time.sleep(5)
                continue
            try:
                fd = os.open(paths[0], os.O_RDONLY)
                try:
                    fcntl.ioctl(fd, 0x40044590, 1)  # EVIOCGRAB
                except OSError:
                    log.warning("неуспешно заключване на %s (номерата ще се виждат и в конзолата)", paths[0])
                self.connected = True
                log.info("RFID четец (USB клавиатура): %s", paths[0])
                while self.running:
                    data = os.read(fd, size * 64)
                    for i in range(0, len(data) - size + 1, size):
                        _, _, typ, code, val = struct.unpack(INPUT_EVENT, data[i:i + size])
                        if typ == EV_KEY and val == KEY_DOWN:
                            card = self.dec.key(code)
                            if card:
                                self.rep.emit(card)
            except OSError as e:  # четецът е изваден
                self.connected = False
                log.error("RFID %s: %s – нов опит след 5 s", paths[0], e)
                time.sleep(5)


def make_reader(cfg, on_card):
    return HidRfid(cfg, on_card) if cfg.type == "hid" else SerialRfid(cfg, on_card)


class SerialRfid(threading.Thread):
    """Чете порта и подава всяка карта към callback (с потискане на повторения)."""

    def __init__(self, cfg, on_card):
        super().__init__(name="rfid", daemon=True)
        self.cfg, self.rep = cfg, _Repeat(cfg, on_card)
        self.parser = FrameParser(cfg.format)
        self.running = True
        self.connected = False  # за дневника на събитията

    def run(self):
        import serial  # pyserial
        while self.running:
            try:
                with serial.Serial(self.cfg.port, self.cfg.baud, timeout=0.2) as port:
                    self.connected = True
                    log.info("RFID четец на %s @ %d", self.cfg.port, self.cfg.baud)
                    while self.running:
                        data = port.read(64)
                        if data:
                            for card in self.parser.feed(data):
                                self.rep.emit(card)
            except Exception as e:  # noqa: BLE001 – порт изчезнал/зает: опитваме отново
                self.connected = False
                log.error("RFID порт %s: %s – нов опит след 5 s", self.cfg.port, e)
                time.sleep(5)
