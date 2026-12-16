"""Конфигурация на колонката (/etc/adblue/config.json). Номерата на пиновете са BCM.

ВНИМАНИЕ: стойностите по подразбиране за входове/релета са ПРЕДПОЛОЖЕНИЕ по документацията на Andino IO.
Потвърждават се на място с scripts/discover.py (само четене) и проверка на релетата с изключена помпа.
"""
import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class GpioCfg:
    chip: str = "/dev/gpiochip0"
    flow_pin: int = 13                 # DI1 – разходомер, ПОТВЪРДЕНО на място 14.12.2026
    flow_edge: str = "falling"         # falling | rising – брои се САМО един фронт на импулс
    flow_debounce_us: int = 2000       # 2 ms (тест със сух контакт); при 63 Hz периодът е ~16 ms – не над ~5 ms
    # MGI-40 BLUE има 2 REED канала: A -> DI1, B -> DI2 (BCM19). Канал B само сверява A (не се сумира):
    # ако се разминат -> маркировка „meter_channel_mismatch“ – така повреда като старата се хваща веднага.
    flow_check_pin: int | None = None  # 19, след като канал B е свързан на DI2
    stop_pin: int | None = 16          # DI3 – бутон STOP (NO)
    stop_active_high: bool = True
    # ПОТВЪРДЕНО на място 14.12.2026: Relay 1 (BCM5) и Relay 2 (BCM6) комутират ФАЗА и НУЛА на помпата –
    # включват се и се изключват ВИНАГИ заедно, с една команда.
    pump_pins: list = field(default_factory=lambda: [5, 6])
    pump_active_high: bool = True      # ВКЛ = HIGH (потвърдено с теста на релетата)


@dataclass
class RfidCfg:
    # ПОТВЪРДЕНО 14.12.2026: Gwiot USB-Reader (0416:5021), USB клавиатура, 10-цифрен десетичен номер
    type: str = "hid"                  # hid (USB клавиатура) | serial (RS485/RS232/USB-сериен)
    port: str = "/dev/input/by-id/*Reader*event-kbd"  # за serial: /dev/ttySC0 (RS485), /dev/ttySC1 (RS232)
    baud: int = 9600
    format: str = "auto"               # auto | decimal | hex
    repeat_ignore_s: float = 3.0       # същата карта в рамките на N s се игнорира (държане до четеца)


@dataclass
class DispenseCfg:
    # Решение 15.12.2026: нов разходомер GESPASA MGI-40 BLUE F1" (SKU 32702-CF00000):
    # 94 ±2% имп/L на канал, 2 REED канала, 4–40 L/min, ±0.8%, REED макс. 28 V / 100 mA.
    # Точната стойност се определя с калибровъчната карта и мерителен съд.
    # (Старият разходомер: 36.143 имп/L, нестабилен – 7…96 имп/L при калибрациите 2025–2026.)
    pulses_per_liter: float = 94.0
    calibration_id: str = "gespasa-mgi40blue-nominal-94"
    # Изискване на потребителя 14.12.2026: 20 s до първия импулс, 10 s след последния.
    auth_timeout_s: float = 20.0       # след карта: време потокът да започне, иначе помпата спира
    flow_end_s: float = 10.0           # без импулси толкова време -> край на зареждането
    settle_s: float = 3.0              # след спиране: доброява остатъчния поток
    # Старата система: 1 242 записа >100 L (до 572 L) през 2025–2026 – физически невъзможно за камион
    # (резервоар 40–90 L) -> фалшиви импулси от повреден разходомер/кабел. Затова лимит + проверка на дебита.
    max_liters: float = 100.0          # максимум за едно зареждане
    max_duration_s: float = 300.0      # старата система: MAXREFUEL_T = 300 s
    max_flow_lpm: float = 45.0         # помпата дава 34 L/min; повече = смущения -> спиране
    flow_check_window_s: float = 2.0


@dataclass
class CalibrationCfg:
    # Карти, които пускат режим КАЛИБРАЦИЯ (вместо зареждане): "0001000009"
    # или {"card": "0001000009", "name": "Калибровка Иван"} – името излиза на дисплея и в историята.
    cards: list = field(default_factory=list)
    step_l: float = 0.01               # бутони + / −
    big_step_l: float = 0.1            # бутони ++ / −−
    max_liters: float = 50.0           # максимум налято при калибрация
    max_change_pct: float = 15.0       # по-голяма корекция наведнъж се отказва
    adjust_timeout_s: float = 600.0    # без действие 10 мин -> отказ, без промяна


@dataclass
class HmiCfg:
    # Сензорен дисплей Kinco GL043E – дисплеят е Modbus master, контролерът е slave.
    # Решение на потребителя 14.12.2026: връзката е по RS232 (Andino RS232 = /dev/ttySC1).
    enabled: bool = True
    mode: str = "rtu"                  # rtu (RS232/RS485) | tcp (Ethernet)
    # Старата система: HPORT = SC0 -> дисплеят е свързан на RS485 на Andino (/dev/ttySC0)
    serial_port: str = "/dev/ttySC0"
    rs485: bool = True                 # посока на предаване по RS485 (RTS) – ядрото я управлява
    baud: int = 115200
    unit_id: int = 1
    host: str = "192.168.100.1"        # само за mode=tcp
    port: int = 502


@dataclass
class DutyCfg:
    # PIUSI SUZZARABLUE 3 PRO: 20 мин работа / 20 мин почивка (от табелката)
    max_on_s: float = 1200.0
    min_off_s: float = 1200.0


@dataclass
class Config:
    device_id: str = "bozhurishte-1"
    server_url: str = ""
    device_key: str = ""
    sync_interval_s: int = 600
    # Отдалечен достъп при нужда: ["sudo", "-n", "/usr/local/sbin/adblue-remote"]; празно = изключен
    remote_cmd: list = field(default_factory=list)
    # Wi-Fi и 4G от уеб → Колонки: ["sudo", "-n", "/usr/local/sbin/adblue-net"]; празно = изключено
    net_cmd: list = field(default_factory=list)
    # Връщане на настройки от централата: ["sudo", "-n", "/usr/local/sbin/adblue-config"]; празно = изключено
    config_cmd: list = field(default_factory=list)
    db_path: str = "/var/lib/adblue/station.db"
    hal: str = "gpiod"                 # gpiod | mock
    gpio: GpioCfg = field(default_factory=GpioCfg)
    rfid: RfidCfg = field(default_factory=RfidCfg)
    dispense: DispenseCfg = field(default_factory=DispenseCfg)
    duty: DutyCfg = field(default_factory=DutyCfg)
    calibration: CalibrationCfg = field(default_factory=CalibrationCfg)
    hmi: HmiCfg = field(default_factory=HmiCfg)


def _clean(d: dict) -> dict:
    return {k: v for k, v in d.items() if not k.startswith("_")}  # "_comment" ключове се игнорират


def from_dict(d: dict) -> Config:
    d = _clean(d)
    sub = {"gpio": GpioCfg, "rfid": RfidCfg, "dispense": DispenseCfg, "duty": DutyCfg, "calibration": CalibrationCfg,
           "hmi": HmiCfg}
    top = {k: v for k, v in d.items() if k not in sub}
    return Config(**top, **{k: cls(**_clean(d.get(k, {}))) for k, cls in sub.items()})


def load(path: str | Path) -> Config:
    return from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
