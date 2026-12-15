"""Безопасно разпознаване на дисплея: изпраща САМО заявки за четене (версия/страница) на езиците
на DWIN (T5L и DGUS-II) и Nextion при няколко скорости и показва отговорите. Не записва нищо в дисплея.
   python3 probe_display.py [/dev/ttySC1 /dev/ttySC0]"""
import os
import sys
import termios
import time

PORTS = sys.argv[1:] or ["/dev/ttySC1", "/dev/ttySC0"]
BAUDS = [115200, 9600, 19200, 38400, 57600]
PROBES = {
    "DWIN T5L: прочети версия (VP 0x000F)": bytes.fromhex("5AA5048300 0F01".replace(" ", "")),
    "DWIN DGUS-II: прочети регистър 0x00 (версия)": bytes.fromhex("5AA5038100 01".replace(" ", "")),
    "Nextion: connect": b"connect\xff\xff\xff",
    "Nextion: get dp (текуща страница)": b"\xff\xff\xffget dp\xff\xff\xff",
}


def setup(fd, baud):
    a = termios.tcgetattr(fd)
    sp = getattr(termios, f"B{baud}")
    a[0] = a[1] = a[3] = 0
    a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
    a[4] = a[5] = sp
    a[6][termios.VMIN] = 0
    a[6][termios.VTIME] = 1
    termios.tcsetattr(fd, termios.TCSANOW, a)
    termios.tcflush(fd, termios.TCIOFLUSH)


def ask(fd, data, wait=0.4):
    termios.tcflush(fd, termios.TCIFLUSH)
    os.write(fd, data)
    t0, got = time.time(), bytearray()
    while time.time() - t0 < wait:
        c = os.read(fd, 256)
        if c:
            got += c
    return bytes(got)


found = False
for port in PORTS:
    fd = os.open(port, os.O_RDWR | os.O_NOCTTY)
    for baud in BAUDS:
        setup(fd, baud)
        for name, data in PROBES.items():
            r = ask(fd, data)
            if r:
                found = True
                txt = r.decode("ascii", "replace") if all(32 <= b < 127 or b == 0xff for b in r) else ""
                print(f"!!! {port} @ {baud}: {name} -> {r.hex(' ')}  {txt}", flush=True)
    os.close(fd)
    print(f"{port}: проверено ({', '.join(map(str, BAUDS))} бода)", flush=True)
print("ДИСПЛЕЯТ ОТГОВОРИ" if found else "Няма отговор на нито една заявка", flush=True)
