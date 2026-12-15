#!/usr/bin/env bash
# Read-only inventory за Andino IO / openSUSE (aarch64).
# САМО ЧЕТЕ: не конфигурира GPIO, не спира/пуска услуги, не сканира I2C,
# не пипа релета, не пише файлове извън stdout.
# Употреба:  sudo bash readonly_inventory_suse.sh > inventory.txt 2>&1
# Прегледайте изхода за пароли/ключове преди да го споделите.
set -u
section() { printf '\n=== %s ===\n' "$1"; }

section 'OS и хардуер'
uname -srmo; cat /etc/os-release 2>/dev/null || true
[ -r /proc/device-tree/model ] && { tr -d '\000' </proc/device-tree/model; echo; }
free -h; lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINTS 2>/dev/null || lsblk
uptime

section 'Boot конфигурация (SUSE: /boot/efi)'
for f in /boot/efi/config.txt /boot/efi/extraconfig.txt /boot/config.txt /boot/firmware/config.txt; do
  [ -r "$f" ] && { echo "--- $f"; grep -E '^[[:space:]]*(dtparam|dtoverlay|enable_uart|gpio|include|arm_64bit)' "$f"; }
done

section 'Устройства'
ls -l /dev/gpiochip* /dev/ttySC* /dev/ttyAMA* /dev/ttyS* /dev/ttyUSB* /dev/ttyACM* /dev/serial* /dev/i2c* /dev/spidev* /dev/rtc* /dev/hidraw* 2>/dev/null
ls -l /dev/serial/by-id/ 2>/dev/null
command -v gpioinfo >/dev/null && gpioinfo 2>/dev/null
section 'Кой държи серийните портове и GPIO'
command -v fuser >/dev/null && fuser -v /dev/ttySC* /dev/ttyAMA* /dev/ttyS0 /dev/ttyUSB* /dev/gpiochip* /dev/gpiomem 2>&1
ls /sys/class/gpio/ 2>/dev/null   # стар sysfs интерфейс - кои пинове са export-нати
lsusb 2>/dev/null

section 'Kernel'
lsmod | grep -E 'gpio|spi|i2c|sc16|mcp251|w1|rtc|bluetooth|hci' || true
dmesg 2>/dev/null | grep -iE 'sc16is7|mcp251|ttyAMA|ttyS0|uart|pl011|bluetooth|hci_uart|rtc|w1|overlay' | tail -n 60

section 'Услуги'
systemctl list-units --type=service --state=running --no-pager --no-legend
echo '--- custom unit файлове (/etc/systemd/system):'
ls -la /etc/systemd/system/ 2>/dev/null
for u in /etc/systemd/system/*.service; do [ -f "$u" ] && { echo "--- $u"; grep -E '^(ExecStart|WorkingDirectory|User|Environment)' "$u"; }; done
echo '--- cron:'
ls -la /etc/cron.d/ 2>/dev/null; crontab -l 2>/dev/null; for h in /home/*; do crontab -l -u "$(basename "$h")" 2>/dev/null; done
cat /etc/rc.local 2>/dev/null
echo '--- docker:'; command -v docker >/dev/null && docker ps -a 2>/dev/null

section 'Процеси (приложението)'
ps -eo pid,user,etime,cmd --sort=start_time | grep -vE '\[|sshd|systemd|dbus|agetty|ps -eo|grep' | tail -n 40

section 'Къде е приложението'
ls -la /opt /srv /home/* /root /usr/local/bin 2>/dev/null
ls -la /home/*/.node-red /root/.node-red 2>/dev/null

section 'Бази данни и данни (само имена и размери)'
find / -xdev \( -path /proc -o -path /sys -o -path /usr/share -o -path /usr/lib -o -path /usr/lib64 -o -path /.snapshots \) -prune -o \
  -type f \( -iname '*.db' -o -iname '*.sqlite*' -o -iname '*.db3' -o -iname 'flows*.json' -o -iname '*card*' -o -iname '*rfid*' -o -iname '*adblue*' -o -iname '*.csv' \) \
  -printf '%TY-%Tm-%Td %TH:%TM  %10s  %p\n' 2>/dev/null | sort | tail -n 80
echo '--- изходен код извън системните папки:'
find / -xdev \( -path /proc -o -path /sys -o -path /usr -o -path /.snapshots -o -path '*/node_modules' -o -path '*/site-packages' \) -prune -o \
  -type f \( -name '*.py' -o -name '*.js' -o -name '*.c' -o -name '*.cpp' -o -name '*.sh' -o -name 'package.json' -o -name 'requirements*.txt' \) \
  -printf '%TY-%Tm-%Td  %p\n' 2>/dev/null | sort | tail -n 80

section 'btrfs snapshots (стари версии)'
command -v snapper >/dev/null && snapper list 2>/dev/null | tail -n 20

section 'Версии на софтуера'
python3 --version 2>/dev/null; node --version 2>/dev/null; sqlite3 --version 2>/dev/null
rpm -qa 2>/dev/null | grep -Ei 'gpio|serial|modbus|node|andin|sqlite|python3-(rpi|smbus|serial)|lora|can-utils' | sort

section 'Часовник и диск'
timedatectl 2>/dev/null; hwclock -r 2>/dev/null
df -h / /boot/efi 2>/dev/null

printf '\nКрай. Нищо не е променено. Прегледайте за пароли/ключове преди споделяне.\n'
