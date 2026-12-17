"""Modbus TCP сървър за сензорния дисплей Kinco GL043E (дисплеят е master, контролерът – slave).

Holding registers (4x, четене) – адрес по протокола 0-базиран; в Kinco DTools 4x адрес = протоколен + 1:
  HR0  пулс на връзката (расте всяка секунда)      HR1  състояние: 0 готов, 1 вземете пистолета, 2 налива,
  HR2  литри в текущото зареждане ×100                  3 спира, 4 калибрация (+/−)
  HR3  калибрация: отчетено ×100                  HR4  калибрация: реално ×100
  HR5  почивка на помпата, оставащи минути         HR6  код на съобщение (виж MSG)
  HR7  последно зареждане, литри ×100              HR8  импулса/литър ×100
  HR9  секунди до спиране при липса на поток
  HR10..HR17  рег. номер на МПС, ASCII, 2 знака в регистър (МЛАДШИ байт първи – така чете Kinco), 16 знака

Coils (0x, бутони; дисплеят записва 1, контролерът ги връща на 0 след изпълнение):
  C0 STOP   C1 +0.01   C2 −0.01   C3 +0.1   C4 −0.1   C5 ГОТОВО   C6 ОТКАЗ
Алтернативно: запис в HR100 на код 1..7 (същият ред като бутоните).
"""
import logging
import socketserver
import struct
import threading
import time

log = logging.getLogger("modbus")

BUTTONS = ["stop", "plus", "minus", "plus_big", "minus_big", "ok", "cancel"]
# Номера на екраните в проекта на Kinco (HR18 = кой екран да покаже дисплеят)
SCREEN_LOADING, SCREEN_IDLE, SCREEN_FILL, SCREEN_CAL = 0, 10, 11, 12
LOADING_S = 4.0  # продължителност на прогрес бара след първата връзка с дисплея
STATE_CODE = {"idle": 0, "authorized": 1, "dispensing": 2, "stopping": 3, "cal_adjust": 4}
MSG = {None: 0, "unknown_card": 1, "pump_rest": 2, "busy": 3, "unreadable": 4, "cal_too_big": 5,
       "cal_saved": 6, "cal_cancelled": 7, "fill_done": 8, "release_stop": 9, "no_flow": 10}
N_REGS = 128
CMD_REG = 100
REPEAT_GAP_S = 0.4  # повторно ВКЛ без ИЗКЛ по-рано от това = повторение на дисплея, не ново натискане


# Дисплеят има само латински букви за променлив текст (DTools вгражда в шрифта само знаците от надписите).
# normalize_registration() е заменила кирилските А, В, Е, К... с латински двойници, затова дума като „БEЗMПC“
# е смесена: първо връщаме двойниците към кирилица, после транслитерираме цялата дума.
_LAT_TO_CYR = str.maketrans("ABEKMHOPCTYX", "АВЕКМНОРСТУХ")
_TRANSLIT = str.maketrans({
    "А": "A", "Б": "B", "В": "V", "Г": "G", "Д": "D", "Е": "E", "Ж": "ZH", "З": "Z", "И": "I", "Й": "Y",
    "К": "K", "Л": "L", "М": "M", "Н": "N", "О": "O", "П": "P", "Р": "R", "С": "S", "Т": "T", "У": "U",
    "Ф": "F", "Х": "H", "Ц": "TS", "Ч": "CH", "Ш": "SH", "Щ": "SHT", "Ъ": "A", "Ь": "Y", "Ю": "YU", "Я": "YA"})


def display_text(text: str) -> str:
    """Текст само за екрана (полето е 10 знака); в базата и справките регистрацията не се променя."""
    text = text.upper()
    if text == "CALIBRATION":   # 11 знака – не се побира
        return "KALIBROVKA"
    if any("А" <= ch <= "Я" for ch in text):
        return text.translate(_LAT_TO_CYR).translate(_TRANSLIT)
    return text                 # обикновен номер – без промяна


def ascii_regs(text: str, n: int) -> list[int]:
    b = text.encode("ascii", "replace")[: n * 2].ljust(n * 2, b" ")
    # Kinco показва младшия байт пръв (проверено на място 16.12.2026: CB1234AB излизаше като BC2143BA)
    return [b[i + 1] << 8 | b[i] for i in range(0, n * 2, 2)]


def u16(x: float) -> int:
    return max(0, min(65535, int(round(x))))


def screen_for(state: str, progress: int) -> int:
    if progress < 100:
        return SCREEN_LOADING
    if state == "cal_adjust":
        return SCREEN_CAL
    if state in ("authorized", "dispensing", "stopping"):
        return SCREEN_FILL
    return SCREEN_IDLE


def build_registers(h: dict, heartbeat: int, progress: int = 100) -> list[int]:
    r = [0] * N_REGS
    r[18] = screen_for(h["state"], progress)   # 4x19: кой екран (PLC Control → Change Window)
    # 4x20 (HR19): Kinco записва тук обратно текущия екран (адрес+1) – не го ползваме за нищо друго
    r[20] = max(0, min(100, progress))         # 4x21: прогрес бар при стартиране 0..100
    r[0] = heartbeat & 0xFFFF
    r[1] = STATE_CODE.get(h["state"], 9)
    r[2] = u16(h["liters"] * 100)
    r[3] = u16(h["cal_measured"] * 100)
    r[4] = u16(h["cal_target"] * 100)
    r[5] = u16(h.get("pump_rest_min", 0))
    r[6] = MSG.get(h.get("msg"), 0)
    r[7] = u16(h.get("last_liters", 0) * 100)
    r[8] = u16(h["pulses_per_liter"] * 100)
    r[9] = u16(h.get("flow_timeout_s", 0))
    r[10:18] = ascii_regs(display_text(h.get("registration", "")), 8)
    # обратни броячи на помпата (минути и секунди поотделно – Kinco показва ММ:СС с два обекта Number)
    rest, work = int(h.get("pump_rest_s", 0)), int(h.get("pump_work_left_s", 0))
    r[21], r[22] = u16(rest // 60), u16(rest % 60)   # 4x22 / 4x23: почивка – оставащи мин / сек
    r[23], r[24] = u16(work // 60), u16(work % 60)   # 4x24 / 4x25: работа до почивка – мин / сек
    return r


class ModbusServer:
    def __init__(self, host: str, port: int, hmi_fn, on_button, unit_id: int | None = None):
        self.hmi_fn, self.on_button, self.unit_id = hmi_fn, on_button, unit_id
        self.coils = [0] * 16
        self._t0 = time.monotonic()
        srv = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                log.info("дисплеят се свърза от %s", self.client_address[0])
                sock = self.request
                sock.settimeout(30)
                mode = None  # "tcp" (MBAP) или "rtu" (RTU Over TCP) – определя се от първия кадър
                try:
                    while True:
                        head = _recv(sock, 8)
                        if head is None:
                            return
                        if mode is None:
                            mode = "rtu" if srv.looks_like_rtu(sock, head) else "tcp"
                            log.info("дисплеят говори Modbus %s", "RTU Over TCP" if mode == "rtu" else "TCP")
                        if mode == "tcp":
                            tid, _, length = struct.unpack(">HHH", head[:6])
                            more = _recv(sock, 6 + length - 8)
                            if more is None:
                                return
                            unit, pdu = head[6], head[7:] + more
                            resp = srv.handle_pdu(pdu)
                            sock.sendall(struct.pack(">HHHB", tid, 0, len(resp) + 1, unit) + resp)
                        else:
                            frame = srv.read_rtu_frame(sock, head)
                            if frame is None:
                                return
                            unit, pdu = frame[0], frame[1:-2]
                            resp = bytes([unit]) + srv.handle_pdu(pdu)
                            sock.sendall(resp + struct.pack("<H", crc16(resp)))
                except (OSError, struct.error):
                    pass
                finally:
                    log.info("дисплеят прекъсна връзката (%s)", self.client_address[0])

        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.server = Server((host, port), Handler)

    def start(self):
        threading.Thread(target=self.server.serve_forever, name="modbus", daemon=True).start()
        log.info("Modbus TCP сървър на %s:%d", *self.server.server_address)

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    # ---------------------------------------------------------------- протокол
    @staticmethod
    def looks_like_rtu(sock, head: bytes) -> bool:
        """Първите 8 байта: RTU заявка за четене/единичен запис е точно 8 байта с валиден CRC накрая.
        За MBAP кадър това съвпадение е практически невъзможно (1 към 65536)."""
        return head[1] in (1, 2, 3, 4, 5, 6) and crc16(head[:6]) == struct.unpack("<H", head[6:8])[0] \
            or head[1] in (15, 16) and head[0] != 0 and head[2:4] != b"\x00\x00"

    @staticmethod
    def read_rtu_frame(sock, head: bytes) -> bytes | None:
        """RTU кадър, започнал с 8-те вече прочетени байта; проверява CRC."""
        fc = head[1]
        if fc in (1, 2, 3, 4, 5, 6):          # unit fc addr(2) qty/val(2) + CRC(2) = 8
            need = 8
        elif fc in (15, 16):                  # unit fc addr(2) qty(2) nbytes данни CRC(2)
            need = 7 + head[6] + 2
        else:
            return None
        tail = _recv(sock, need - len(head))
        if tail is None:
            return None
        frame = head + tail
        if crc16(frame[:-2]) != struct.unpack("<H", frame[-2:])[0]:
            log.warning("RTU over TCP: грешна контролна сума")
            return None
        return frame

    def _press(self, idx: int):
        if 0 <= idx < len(BUTTONS):
            self.on_button(BUTTONS[idx])

    def _coil_write(self, idx: int, on: bool, now: float | None = None):
        """Бутон от дисплея (Kinco „Reset“: ВКЛ при натискане, ИЗКЛ при отпускане).
        Броим само прехода изключен -> включен, защото дисплеят понякога повтаря ВКЛ 2–3 пъти за 0,1 s.
        Ако изключването се изгуби, ново ВКЛ след REPEAT_GAP_S се брои като ново натискане.
        STOP се приема винаги – безопасност преди всичко."""
        now = time.monotonic() if now is None else now
        last = getattr(self, "_last_on", None)
        if last is None:
            last = self._last_on = [float("-inf")] * len(self.coils)
        if not on:
            self.coils[idx] = 0
            return
        fresh = self.coils[idx] == 0 or now - last[idx] > REPEAT_GAP_S
        self.coils[idx] = 1
        last[idx] = now
        if fresh or idx == 0:
            self._press(idx)
        else:
            log.debug("повторено ВКЛ на бутон %d – пренебрегнато", idx)

    last_req: float | None = None  # monotonic на последната заявка от дисплея (за дневника)

    def handle_pdu(self, pdu: bytes) -> bytes:
        self.last_req = time.monotonic()
        fc = pdu[0]
        try:
            if fc in (3, 4):  # четене на регистри
                addr, qty = struct.unpack(">HH", pdu[1:5])
                if qty < 1 or qty > 125 or addr + qty > N_REGS:
                    return bytes([fc | 0x80, 2])
                now = time.monotonic()
                if getattr(self, "_first_req", None) is None:
                    self._first_req = now  # първа заявка от дисплея -> започва прогрес бара
                progress = int(min(100, (now - self._first_req) / LOADING_S * 100))
                regs = build_registers(self.hmi_fn(), int(now - self._t0), progress)[addr:addr + qty]
                return bytes([fc, qty * 2]) + struct.pack(f">{qty}H", *regs)
            if fc == 1:  # четене на бутони (винаги 0 след изпълнение)
                addr, qty = struct.unpack(">HH", pdu[1:5])
                if qty < 1 or addr + qty > len(self.coils):
                    return bytes([fc | 0x80, 2])
                bits = self.coils[addr:addr + qty]
                out = bytearray((qty + 7) // 8)
                for i, b in enumerate(bits):
                    out[i // 8] |= (b & 1) << (i % 8)
                return bytes([fc, len(out)]) + bytes(out)
            if fc == 5:  # натискане на бутон
                addr, val = struct.unpack(">HH", pdu[1:5])
                if addr >= len(self.coils):
                    return bytes([fc | 0x80, 2])
                if val in (0xFF00, 0x0000):
                    self._coil_write(addr, val == 0xFF00)
                return pdu[:5]
            if fc == 15:
                addr, qty, nbytes = struct.unpack(">HHB", pdu[1:6])
                if qty < 1 or addr + qty > len(self.coils):
                    return bytes([fc | 0x80, 2])
                data = pdu[6:6 + nbytes]
                for i in range(qty):
                    self._coil_write(addr + i, bool(data[i // 8] >> (i % 8) & 1))
                return bytes([fc]) + pdu[1:5]
            if fc == 6:  # команда чрез регистър HR100
                addr, val = struct.unpack(">HH", pdu[1:5])
                if addr == CMD_REG and val:
                    self._press(val - 1)
                return pdu[:5]
            if fc == 16:
                addr, qty, nbytes = struct.unpack(">HHB", pdu[1:6])
                vals = struct.unpack(f">{qty}H", pdu[6:6 + nbytes])
                if addr <= CMD_REG < addr + qty and vals[CMD_REG - addr]:
                    self._press(vals[CMD_REG - addr] - 1)
                return bytes([fc]) + pdu[1:5]
        except (struct.error, IndexError):
            return bytes([fc | 0x80, 3])
        return bytes([fc | 0x80, 1])  # неподдържана функция


class RtuFramer:
    """Разделя поток от байтове (RS232) на Modbus RTU заявки; при грешен CRC се пресинхронизира."""

    def __init__(self):
        self.buf = bytearray()

    def feed(self, data: bytes) -> list[bytes]:
        self.buf += data
        out = []
        while len(self.buf) >= 8:
            fc = self.buf[1]
            if fc in (1, 2, 3, 4, 5, 6):
                n = 8
            elif fc in (15, 16):
                n = 9 + self.buf[6]
            else:
                del self.buf[0]
                continue
            if len(self.buf) < n:
                break
            frame = bytes(self.buf[:n])
            if crc16(frame[:-2]) == struct.unpack("<H", frame[-2:])[0]:
                out.append(frame)
                del self.buf[:n]
            else:
                del self.buf[0]  # шум/непълен кадър – търсим следващото начало
        if len(self.buf) > 512:
            self.buf.clear()
        return out


class ModbusRtuSerial:
    """Modbus RTU slave по сериен порт (RS232 на Andino = /dev/ttySC1), 8N1."""

    def __init__(self, port: str, baud: int, unit_id: int, hmi_fn, on_button, rs485: bool = False):
        self.port, self.baud, self.unit_id, self.rs485 = port, baud, unit_id, rs485
        self.core = ModbusServer.__new__(ModbusServer)  # само логиката на протокола, без TCP
        self.core.hmi_fn, self.core.on_button, self.core.unit_id = hmi_fn, on_button, unit_id
        self.core.coils = [0] * 16
        self.core._t0 = time.monotonic()
        self.framer = RtuFramer()
        self.running = True

    def respond(self, frame: bytes) -> bytes | None:
        unit = frame[0]
        if unit not in (self.unit_id, 0):
            return None  # заявка към друго устройство на линията
        resp = bytes([unit]) + self.core.handle_pdu(frame[1:-2])
        if unit == 0:
            return None  # broadcast – без отговор
        return resp + struct.pack("<H", crc16(resp))

    def start(self):
        threading.Thread(target=self._run, name="modbus-rtu", daemon=True).start()

    def _run(self):
        import os
        import termios
        while self.running:
            try:
                fd = os.open(self.port, os.O_RDWR | os.O_NOCTTY)
                a = termios.tcgetattr(fd)
                sp = getattr(termios, f"B{self.baud}")
                a[0] = a[1] = a[3] = 0
                a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
                a[4] = a[5] = sp
                a[6][termios.VMIN] = 0
                a[6][termios.VTIME] = 1
                termios.tcsetattr(fd, termios.TCSANOW, a)
                termios.tcflush(fd, termios.TCIOFLUSH)
                if self.rs485:
                    import fcntl
                    # struct serial_rs485: flags = ENABLED(1) | RTS_ON_SEND(2), закъснения 0
                    fcntl.ioctl(fd, 0x542F, struct.pack("8I", 1 | 2, 0, 0, 0, 0, 0, 0, 0))  # TIOCSRS485
                log.info("Modbus RTU на %s @ %d 8N1, адрес %d%s", self.port, self.baud, self.unit_id,
                         " (RS485)" if self.rs485 else "")
                while self.running:
                    data = os.read(fd, 256)
                    for frame in self.framer.feed(data):
                        resp = self.respond(frame)
                        if resp:
                            os.write(fd, resp)
            except OSError as e:
                log.error("Modbus RTU %s: %s – нов опит след 5 s", self.port, e)
                time.sleep(5)


def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def _recv(sock, n: int) -> bytes | None:
    if n <= 0:
        return b""
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return buf
