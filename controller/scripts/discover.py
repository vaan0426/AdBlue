"""САМО ЧЕТЕНЕ: слуша RFID четеца (USB клавиатура) и фронтовете по входовете DI1..DI6 на Andino IO.
Не заявява изходи, не пипа релетата.   python3 discover.py [секунди]"""
import glob
import os
import select
import struct
import subprocess
import sys
import time

DUR = int(sys.argv[1]) if len(sys.argv) > 1 else 300
KEYS = {2: '1', 3: '2', 4: '3', 5: '4', 6: '5', 7: '6', 8: '7', 9: '8', 10: '9', 11: '0',
        30: 'A', 48: 'B', 46: 'C', 32: 'D', 18: 'E', 33: 'F'}
FMT = 'llHHi'
SZ = struct.calcsize(FMT)
DI = {'DI1': 13, 'DI2': 19, 'DI3': 16, 'DI4': 26, 'DI5': 20, 'DI6': 21, 'PWRFAIL': 18}
name = {v: k for k, v in DI.items()}


def now():
    return time.strftime('%H:%M:%S')


readers = glob.glob('/dev/input/by-id/*event-kbd')
fds = [os.open(p, os.O_RDONLY | os.O_NONBLOCK) for p in readers]
print(f'{now()} RFID устройства: {readers}', flush=True)
state = subprocess.run(['gpioget', '-c', 'gpiochip0', '--numeric'] + [str(v) for v in DI.values()],
                       capture_output=True, text=True).stdout.split()
print(f'{now()} начално състояние: ' + ', '.join(f'{k}={s}' for k, s in zip(DI, state)), flush=True)
mon = subprocess.Popen(['gpiomon', '-c', 'gpiochip0', '-e', 'both', '-F', '%e %o'] + [str(v) for v in DI.values()],
                       stdout=subprocess.PIPE, text=True, bufsize=1)
buf, t0, counts = '', time.time(), {}
print(f'{now()} СЛУШАМ {DUR} s – поднесете карта, натиснете STOP, вдигнете пистолета...', flush=True)
while time.time() - t0 < DUR:
    r, _, _ = select.select(fds + [mon.stdout], [], [], 1)
    for fd in fds:
        if fd not in r:
            continue
        try:
            data = os.read(fd, SZ * 64)
        except BlockingIOError:
            continue
        for i in range(0, len(data) - SZ + 1, SZ):
            _, _, typ, code, val = struct.unpack(FMT, data[i:i + SZ])
            if typ == 1 and val == 1:
                if code in (28, 96):  # Enter
                    print(f'{now()} КАРТА: {buf!r}', flush=True)
                    buf = ''
                else:
                    buf += KEYS.get(code, f'<{code}>')
    if mon.stdout in r:
        line = mon.stdout.readline().split()
        if len(line) == 2:
            off = int(line[1])
            n = counts[name[off]] = counts.get(name[off], 0) + 1
            if n <= 20 or n % 100 == 0:
                edge = 'ВКЛ/rising' if line[0] in ('1', 'rising') else 'ИЗКЛ/falling'
                print(f'{now()} ВХОД {name[off]} (BCM{off}) {edge}  [общо {n}]', flush=True)
mon.terminate()
print(f'{now()} КРАЙ. Фронтове по входове: {counts}', flush=True)
