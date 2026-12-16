#!/bin/bash
# Възстановява колонката на чиста Raspberry Pi OS Lite 64-bit (trixie), потребител adblue.
#   sudo bash controller/deploy/restore.sh [controller_ГГГГММДД.tgz]
# Без архив: инсталира програмата и системните настройки от Git; /etc/adblue/config.json се попълва на ръка.
# С архива (пази се САМО при собственика – има ключове): връща и настройките, калибрацията, картите, SSH самоличността
# и Tailscale. Подробно: docs/VAZSTANOVYAVANE.md
# Програмата НЕ се пуска сама. Помпата се включва само с валидна карта – преди старт проверете захранването ѝ.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "пуснете със sudo"; exit 1; }
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; SYS="$ROOT/system"; ARCH="${1:-}"
[ -z "$ARCH" ] || { gzip -t "$ARCH"; ARCH="$(realpath "$ARCH")"; }
id adblue >/dev/null || { echo "няма потребител adblue – създайте го в Raspberry Pi Imager"; exit 1; }
systemctl stop adblue-station 2>/dev/null || true
export DEBIAN_FRONTEND=noninteractive

echo "== 1. Пакети"
curl -fsSL https://pkgs.tailscale.com/stable/debian/trixie.noarmor.gpg -o /usr/share/keyrings/tailscale-archive-keyring.gpg
curl -fsSL https://pkgs.tailscale.com/stable/debian/trixie.tailscale-keyring.list -o /etc/apt/sources.list.d/tailscale.list
apt-get update -qq
apt-get install -y -qq --no-install-recommends curl gpiod python3-libgpiod network-manager modemmanager libqmi-utils libmbim-utils usb-modeswitch nftables tailscale

echo "== 2. Хардуер (Andino IO)"
CFG=/boot/firmware/config.txt
install -m 755 "$SYS/boot/firmware/overlays/sc16is752-spi0-ce1.dtbo" /boot/firmware/overlays/
if ! grep -q 'sc16is752-spi0-ce1' "$CFG"; then
  cp "$CFG" "$CFG.orig"
  { echo; echo "[all]"; grep -E '^(dtparam=(spi|i2c_arm)=|dtoverlay=(i2c-rtc|mcp2515-can0|sc16is752-spi0-ce1|w1-gpio))' "$SYS/boot/firmware/config.txt"; } >> "$CFG"
fi

echo "== 3. Програма"
install -d /opt/adblue/adblue_station /etc/adblue
install -d -o adblue -g adblue /var/lib/adblue
install -m 644 "$ROOT"/adblue_station/*.py /opt/adblue/adblue_station/

echo "== 4. Системни настройки"
for f in etc/systemd/system/adblue-firewall.service etc/systemd/system/adblue-station.service etc/adblue/adblue-firewall.nft \
         etc/udev/rules.d/77-adblue-mm-ignore.rules etc/NetworkManager/conf.d/90-adblue-connectivity.conf \
         etc/systemd/journald.conf.d/99-adblue.conf; do install -D -m 644 "$SYS/$f" "/$f"; done
install -D -m 600 "$SYS/etc/NetworkManager/system-connections/adblue-4g.nmconnection" /etc/NetworkManager/system-connections/adblue-4g.nmconnection
for f in adblue-net adblue-remote adblue-config; do
  install -m 755 "$SYS/usr/local/sbin/$f" /usr/local/sbin/
  visudo -cqf "$SYS/etc/sudoers.d/$f"; install -m 440 "$SYS/etc/sudoers.d/$f" /etc/sudoers.d/
done

if [ -n "$ARCH" ]; then
  echo "== 5. Данни от архива"
  T=$(mktemp -d); trap 'rm -rf "$T"' EXIT; tar -xzf "$ARCH" -C "$T"
  install -m 640 -o root -g adblue "$T/etc/adblue/config.json" /etc/adblue/config.json
  rm -f /var/lib/adblue/station.db*
  install -m 644 -o adblue -g adblue "$T/root/station.backup.db" /var/lib/adblue/station.db
  # старият и новият контролер не бива да работят едновременно с една и съща самоличност
  install -m 600 "$T"/etc/ssh/ssh_host_*_key /etc/ssh/; install -m 644 "$T"/etc/ssh/ssh_host_*_key.pub /etc/ssh/
  install -d -m 700 -o adblue -g adblue /home/adblue/.ssh
  install -m 600 -o adblue -g adblue "$T/home/adblue/.ssh/authorized_keys" /home/adblue/.ssh/
  install -D -m 644 "$SYS/etc/ssh/sshd_config.d/50-cloud-init.conf" /etc/ssh/sshd_config.d/50-cloud-init.conf  # само с ключ
  systemctl stop tailscaled; install -d -m 700 /var/lib/tailscale
  install -m 600 "$T/var/lib/tailscale/tailscaled.state" /var/lib/tailscale/; systemctl start tailscaled
elif [ ! -f /etc/adblue/config.json ]; then
  install -m 640 -o root -g adblue "$ROOT/deploy/config.example.json" /etc/adblue/config.json
  echo "ВНИМАНИЕ: попълнете server_url и device_key в /etc/adblue/config.json"
fi

systemctl daemon-reload
systemctl enable adblue-firewall adblue-station tailscaled
echo "== 6. Проверка"
cd /opt/adblue && python3 -c "
import adblue_station.__main__, adblue_station.rfid, adblue_station.modbus, gpiod
from adblue_station.config import load
c=load('/etc/adblue/config.json'); print('настройки: OK', c.device_id, '| ключ:', 'има' if c.device_key else 'ЛИПСВА')"
echo
echo "ГОТОВО. Проверете дали захранването на помпата е изключено и рестартирайте (sudo reboot) – програмата тръгва сама."
