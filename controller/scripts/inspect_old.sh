#!/bin/sh
# САМО ЧЕТЕНЕ: разглежда старата система (монтирана ro,noload в /mnt/old).
cd /mnt/old || exit 1
echo "=== /opt/phoenixt"
sudo find opt/phoenixt -maxdepth 3 -printf '%TY-%Tm-%Td %10s  %p\n' 2>/dev/null | sort -k3 | head -100
echo
echo "=== услуги в etc/systemd/system"
sudo ls -la etc/systemd/system/ | grep -v '\.wants' | grep -v '^total'
for f in etc/systemd/system/*.service; do
  [ -f "$f" ] && { echo "--- $f"; sudo grep -E '^(Description|ExecStart|WorkingDirectory|User)' "$f"; }
done
echo
echo "=== home"
sudo find home -maxdepth 3 -printf '%TY-%Tm-%Td %10s  %p\n' | sort -k3 | head -60
echo
echo "=== бази данни / конфигурации (без системните)"
sudo find opt home srv root etc -xdev \( -iname '*.db' -o -iname '*.sqlite*' -o -iname '*.json' -o -iname '*.conf' -o -iname '*.ini' -o -iname '*.cfg' -o -iname '*.csv' -o -iname '*.xml' \) \
  -newer etc/hostname -printf '%TY-%Tm-%Td %10s  %p\n' 2>/dev/null | grep -vE 'etc/(ssl|ca-cert|pki|xdg|dbus|fonts|systemd|udev|zypp|alternatives)' | sort -k3 | head -60
echo
echo "=== crontab"
sudo cat var/spool/cron/tabs/* 2>/dev/null
