"""Проверява VNC (RFB) сървър: версия и вид защита. Не изпраща парола, не натиска нищо.
   python3 rfb_probe.py 192.168.100.54 [порт=5900]"""
import socket
import sys

host = sys.argv[1]
port = int(sys.argv[2]) if len(sys.argv) > 2 else 5900
SEC = {0: "грешка", 1: "БЕЗ парола", 2: "VNC парола", 5: "RA2", 16: "Tight", 18: "TLS", 19: "VeNCrypt"}
s = socket.create_connection((host, port), timeout=5)
ver = s.recv(12)
print("версия на сървъра:", ver)
s.sendall(b"RFB 003.008\n" if ver.startswith(b"RFB 003.008") or ver >= b"RFB 003.007" else ver)
data = s.recv(64)
if ver < b"RFB 003.007":
    t = int.from_bytes(data[:4], "big")
    print("защита (3.3):", t, SEC.get(t, "?"))
else:
    n = data[0]
    types = list(data[1:1 + n])
    print("видове защита:", [(t, SEC.get(t, "?")) for t in types])
    if 1 in types:
        s.sendall(bytes([1]))
        res = s.recv(4)
        print("резултат без парола:", int.from_bytes(res, "big") if res else None)
        s.sendall(b"\x01")  # споделена сесия
        init = s.recv(64)
        if len(init) >= 24:
            w, h = int.from_bytes(init[0:2], "big"), int.from_bytes(init[2:4], "big")
            nl = int.from_bytes(init[20:24], "big")
            print(f"екран: {w}x{h}, име: {init[24:24 + nl]!r}")
s.close()
