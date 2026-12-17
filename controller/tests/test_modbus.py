"""Modbus TCP сървърът – както ще го ползва дисплеят Kinco (истински TCP сокет)."""
import queue
import socket
import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from adblue_station.modbus import ModbusServer  # noqa: E402

HMI = {"state": "dispensing", "liters": 41.27, "cal_measured": 0.0, "cal_target": 0.0, "pulses_per_liter": 94.0,
       "registration": "CB7171CO", "msg": "fill_done", "last_liters": 12.5, "pump_rest_min": 0, "flow_timeout_s": 27}


@pytest.fixture()
def mb():
    q = queue.Queue()
    srv = ModbusServer("127.0.0.1", 0, lambda: HMI, q.put)
    srv.start()
    s = socket.create_connection(srv.server.server_address, timeout=3)
    tid = [0]

    def call(pdu: bytes) -> bytes:
        tid[0] += 1
        s.sendall(struct.pack(">HHHB", tid[0], 0, len(pdu) + 1, 1) + pdu)
        hdr = s.recv(7)
        t, _, ln, _ = struct.unpack(">HHHB", hdr)
        assert t == tid[0]
        return s.recv(ln - 1)

    yield call, q
    s.close()
    srv.close()


def test_read_registers(mb):
    call, _ = mb
    r = call(struct.pack(">BHH", 3, 0, 18))
    assert r[0] == 3 and r[1] == 36
    regs = struct.unpack(">18H", r[2:])
    assert regs[1] == 2            # налива
    assert regs[2] == 4127         # 41.27 L
    assert regs[6] == 8            # fill_done
    assert regs[7] == 1250 and regs[8] == 9400 and regs[9] == 27
    reg = b"".join(struct.pack("<H", x) for x in regs[10:18]).decode().strip()
    assert reg == "CB7171CO"


def _shown(registration: str) -> str:
    from adblue_station import modbus as m
    regs = m.build_registers({**HMI, "registration": registration}, 0)[10:18]
    return b"".join(struct.pack("<H", x) for x in regs).decode("ascii").rstrip()


@pytest.mark.parametrize("reg,shown", [
    ("CB7171CO", "CB7171CO"),       # обикновен номер – без промяна
    ("БEЗMПC", "BEZMPS"),           # смесена кирилица/латиница, както е в базата
    ("KAЛИБPOBKA", "KALIBROVKA"),
    ("KAЛHOB", "KALNOV"),
    ("TECTЧ5", "TESTCH5"),
    ("CALIBRATION", "KALIBROVKA"),
    ("", ""),
])
def test_registration_on_display(reg, shown):
    assert _shown(reg) == shown


def test_all_seed_cards_readable_on_display():
    import json
    seed = json.loads((Path(__file__).resolve().parents[1] / "deploy" / "cards_seed.json").read_text("utf-8-sig"))
    cards = seed if isinstance(seed, list) else next(v for v in seed.values() if isinstance(v, list))
    assert len(cards) == 1018
    for c in cards:
        reg, s = c["registration"], _shown(c["registration"])
        # екранът не добавя „?“; една карта е записана буквално като „?????“ в данните от стария портал
        assert s.count("?") == reg.count("?") and 0 < len(s) <= 10, (reg, s)
        if reg.isascii():
            assert s == reg


def test_loading_progress_then_screen_switch():
    from adblue_station import modbus as m
    r = m.build_registers({**HMI, "state": "idle"}, 0, 30)
    assert r[18] == m.SCREEN_LOADING and r[20] == 30
    assert m.build_registers({**HMI, "state": "idle"}, 0, 100)[18] == m.SCREEN_IDLE
    assert m.build_registers({**HMI, "state": "dispensing"}, 0, 100)[18] == m.SCREEN_FILL
    assert m.build_registers({**HMI, "state": "authorized"}, 0, 100)[18] == m.SCREEN_FILL
    assert m.build_registers({**HMI, "state": "cal_adjust"}, 0, 100)[18] == m.SCREEN_CAL


def test_buttons_as_coils(mb):
    call, q = mb
    assert call(struct.pack(">BHH", 5, 0, 0xFF00)) == struct.pack(">BHH", 5, 0, 0xFF00)  # STOP
    call(struct.pack(">BHH", 5, 1, 0xFF00))   # +
    call(struct.pack(">BHH", 5, 5, 0xFF00))   # ГОТОВО
    call(struct.pack(">BHH", 5, 6, 0x0000))   # отпускане – нищо
    assert [q.get_nowait() for _ in range(q.qsize())] == ["stop", "plus", "ok"]


def _core():
    from adblue_station.modbus import ModbusRtuSerial
    q = queue.Queue()
    return ModbusRtuSerial("/dev/null", 115200, 1, lambda: HMI, q.put).core, q


def _drain(q):
    return [q.get_nowait() for _ in range(q.qsize())]


def test_repeated_on_counts_once():
    """Дисплеят праща ВКЛ 2–3 пъти за 0,1 s – брои се едно натискане."""
    core, q = _core()
    for t in (0.0, 0.03, 0.08):
        core._coil_write(1, True, t)            # „+“
    core._coil_write(1, False, 0.2)
    core._coil_write(1, True, 0.5)              # истинско второ натискане
    core._coil_write(1, False, 0.6)
    assert _drain(q) == ["plus", "plus"]


def test_lost_release_does_not_block_button():
    core, q = _core()
    core._coil_write(2, True, 0.0)              # „−“, изключването се губи
    core._coil_write(2, True, 1.0)              # след 1 s – ново натискане
    assert _drain(q) == ["minus", "minus"]


def test_stop_always_accepted():
    core, q = _core()
    for t in (0.0, 0.02, 0.05):
        core._coil_write(0, True, t)
    assert _drain(q) == ["stop", "stop", "stop"]


def test_fc15_uses_same_edge_logic():
    core, q = _core()
    on = struct.pack(">BHHBB", 15, 5, 1, 1, 1)  # ГОТОВО ВКЛ
    off = struct.pack(">BHHBB", 15, 5, 1, 1, 0)
    core.handle_pdu(on); core.handle_pdu(on); core.handle_pdu(off); core.handle_pdu(on)
    assert _drain(q) == ["ok", "ok"]
    assert core.handle_pdu(struct.pack(">BHHBB", 15, 20, 1, 1, 1))[:2] == bytes([15 | 0x80, 2])


def test_button_via_command_register(mb):
    call, q = mb
    call(struct.pack(">BHH", 6, 100, 7))      # 7 = ОТКАЗ
    assert q.get_nowait() == "cancel"


def test_rtu_over_tcp_is_understood(mb_raw):
    """Kinco „Modbus RTU Over TCP Slave“: кадър RTU с CRC по TCP, без MBAP заглавие."""
    from adblue_station.modbus import crc16
    s, q = mb_raw
    req = struct.pack(">BBHH", 1, 3, 0, 3)
    s.sendall(req + struct.pack("<H", crc16(req)))
    resp = s.recv(64)
    assert resp[:3] == bytes([1, 3, 6]) and crc16(resp[:-2]) == struct.unpack("<H", resp[-2:])[0]
    assert struct.unpack(">3H", resp[3:9])[1:] == (2, 4127)
    req = struct.pack(">BBHH", 1, 5, 0, 0xFF00)       # STOP
    s.sendall(req + struct.pack("<H", crc16(req)))
    assert s.recv(64)[:6] == req and q.get(timeout=1) == "stop"


@pytest.fixture()
def mb_raw():
    q = queue.Queue()
    srv = ModbusServer("127.0.0.1", 0, lambda: HMI, q.put)
    srv.start()
    s = socket.create_connection(srv.server.server_address, timeout=3)
    yield s, q
    s.close()
    srv.close()


def test_rs232_rtu_framing_and_response():
    """RS232: поток на части, шум, грешен CRC – и правилни отговори."""
    from adblue_station.modbus import ModbusRtuSerial, crc16
    q = queue.Queue()
    rtu = ModbusRtuSerial("/dev/null", 115200, 1, lambda: HMI, q.put)

    def frame(*parts):
        b = b"".join(parts)
        return b + struct.pack("<H", crc16(b))

    read = frame(struct.pack(">BBHH", 1, 3, 2, 1))            # прочети 4x3 (литри)
    stop = frame(struct.pack(">BBHH", 1, 5, 0, 0xFF00))       # STOP
    other = frame(struct.pack(">BBHH", 2, 3, 0, 1))           # към друго устройство
    bad = bytearray(read); bad[4] ^= 0xFF                      # повреден CRC
    stream = b"\x00\x7f" + bytes(bad) + read[:5]               # шум + лош кадър + половин кадър
    frames = rtu.framer.feed(stream) + rtu.framer.feed(read[5:] + stop + other)
    resps = [rtu.respond(f) for f in frames]
    assert resps[0][:3] == bytes([1, 3, 2]) and struct.unpack(">H", resps[0][3:5])[0] == 4127
    assert crc16(resps[0][:-2]) == struct.unpack("<H", resps[0][-2:])[0]
    assert resps[1] == stop and q.get_nowait() == "stop"
    assert resps[2] is None                                    # не е за нас – мълчим


def test_bad_address_is_exception(mb):
    call, _ = mb
    assert call(struct.pack(">BHH", 3, 120, 20))[:2] == bytes([0x83, 2])
    assert call(struct.pack(">BHH", 43, 0, 0))[:2] == bytes([43 | 0x80, 1])


def test_kinco_byte_order():
    from adblue_station.modbus import ascii_regs
    # дисплеят показва първо младшия байт на всеки регистър
    assert ascii_regs("CB1234AB", 4) == [0x4243, 0x3231, 0x3433, 0x4241]


def test_pump_countdown_registers():
    from adblue_station import modbus as m
    r = m.build_registers({**HMI, "pump_rest_s": 95, "pump_work_left_s": 1199}, 0)
    assert r[21:25] == [1, 35, 19, 59]   # почивка 01:35, работа 19:59
    assert m.build_registers(HMI, 0)[21:25] == [0, 0, 0, 0]
