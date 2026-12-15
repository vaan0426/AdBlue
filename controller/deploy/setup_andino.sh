#!/bin/sh
# Включва хардуера на Andino IO в Raspberry Pi OS – по конфигурацията на старата система
# (extraconfig.txt от 27.09.2022), без двойния 1-Wire overlay. Не пипа релетата.
set -e
CFG=/boot/firmware/config.txt

sudo cp -v "$HOME/sc16is752-spi0-ce1.dtbo" /boot/firmware/overlays/
sudo cp -n "$CFG" "$CFG.orig" || true

if ! grep -q 'ANDINO IO' "$CFG"; then
  sudo tee -a "$CFG" > /dev/null <<'EOF'

# ---- ANDINO IO (по старата конфигурация, 27.09.2022) ----
dtparam=spi=on
dtparam=i2c_arm=on
# Часовник DS3231 (I2C 0x68)
dtoverlay=i2c-rtc,ds3231
# CAN (MCP2515 на SPI CE0, IRQ BCM25)
dtoverlay=mcp2515-can0,oscillator=16000000,interrupt=25
# RS485 = /dev/ttySC0, RS232 = /dev/ttySC1 (SC16IS752 на SPI CE1, IRQ BCM24) – драйвер от Andino
dtoverlay=sc16is752-spi0-ce1,int_pin=24,xtal=11059200
# Температурен датчик DS18B20 (1-Wire BCM22) – само един overlay (в старата система бяха два)
dtoverlay=w1-gpio,gpiopin=22
EOF
  echo "config.txt: добавен блок ANDINO IO"
else
  echo "config.txt: блокът ANDINO IO вече е там"
fi

# Кабел: фиксираният адрес 169.254.100.100 да остава и когато няма DHCP
sudo nmcli con mod netplan-eth0 ipv4.dhcp-timeout infinity && echo "eth0: DHCP чака без край, статичният адрес остава" || true
echo "ГОТОВО – нужен е рестарт"
