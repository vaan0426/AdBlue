"""САМО СЛУША сериен порт (нищо не изпраща) при няколко скорости и показва получените байтове.
   python3 sniff_serial.py /dev/ttySC1 [секунди_на_скорост=8]"""
import os
import sys
import termios
import time

port = sys.argv[1] if len(sys.argv) > 1 else "/dev/ttySC1"
per = float(sys.argv[2]) if len(sys.argv) > 2 else 8
BAUDS = [9600, 115200, 19200, 38400, 57600, 4800]


def setup(fd, baud):
    a = termios.tcgetattr(fd)
    speed = getattr(termios, f"B{baud}")
    a[0] = 0                      # iflag
    a[1] = 0                      # oflag
    a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
    a[3] = 0                      # raw
    a[4] = a[5] = speed
    a[6][termios.VMIN] = 0
    a[6][termios.VTIME] = 2
    termios.tcsetattr(fd, termios.TCSANOW, a)
    termios.tcflush(fd, termios.TCIFLUSH)


def guess(data: bytes) -> str:
    if b"\x5a\xa5" in data:
        return "  <-- рамки 5A A5: DWIN DGUS!"
    if b"\xff\xff\xff" in data:
        return "  <-- окончание FF FF FF: Nextion!"
    if data and sum(32 <= b < 127 or b in (10, 13) for b in data) / len(data) > 0.9:
        return "  <-- текст (ASCII)"
    return ""


fd = os.open(port, os.O_RDONLY | os.O_NOCTTY)
print(f"Слушам {port}, {per:.0f} s на скорост: {BAUDS}", flush=True)
for b in BAUDS:
    setup(fd, b)
    t0, got = time.time(), bytearray()
    while time.time() - t0 < per:
        chunk = os.read(fd, 256)
        if chunk:
            got += chunk
    shown = got[:96].hex(" ")
    print(f"{b:>6} бода: {len(got):4} байта  {shown}{' ...' if len(got) > 96 else ''}{guess(bytes(got))}", flush=True)
os.close(fd)
