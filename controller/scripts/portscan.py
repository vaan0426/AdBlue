"""Проверка кои TCP портове са отворени на устройство в локалната мрежа (само свързване, без данни).
   python3 portscan.py 192.168.100.54"""
import socket
import sys
from concurrent.futures import ThreadPoolExecutor

host = sys.argv[1]
known = {21: "FTP", 22: "SSH", 23: "Telnet", 80: "HTTP", 443: "HTTPS", 502: "Modbus TCP", 5900: "VNC",
         8080: "HTTP-alt", 8000: "HTTP-alt", 9999: "Kinco?", 5000: "?", 20248: "?", 1883: "MQTT", 102: "S7",
         44818: "EtherNet/IP", 2000: "?", 9600: "?", 6000: "?"}
ports = sorted(set(range(1, 1025)) | set(known) | set(range(5000, 5010)) | set(range(8000, 8100)) | {9000, 9100, 9999, 10000, 20000, 30000})


def check(p):
    s = socket.socket()
    s.settimeout(0.6)
    try:
        s.connect((host, p))
        banner = b""
        try:
            s.settimeout(0.8)
            banner = s.recv(80)
        except OSError:
            pass
        return p, banner
    except OSError:
        return None
    finally:
        s.close()


with ThreadPoolExecutor(64) as ex:
    res = [r for r in ex.map(check, ports) if r]
print(f"{host}: проверени {len(ports)} порта, отворени: {len(res)}")
for p, b in res:
    print(f"  {p:>5}  {known.get(p, '')}  {b[:60]!r}" if b else f"  {p:>5}  {known.get(p, '')}")
