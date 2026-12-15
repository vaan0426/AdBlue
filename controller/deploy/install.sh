#!/bin/sh
# Инсталира програмата на колонката на Raspberry Pi OS. Пуска се от /home/adblue/adblue_install.
# Помпата остава ИЗКЛЮЧЕНА: програмата включва релетата само при валидна карта.
set -e
SRC="$(cd "$(dirname "$0")" && pwd)"

sudo mkdir -p /opt/adblue /etc/adblue /var/lib/adblue
sudo rm -rf /opt/adblue/adblue_station
sudo cp -r "$SRC/adblue_station" /opt/adblue/
sudo chown -R root:root /opt/adblue
sudo chmod -R u=rwX,go=rX /opt/adblue   # кодът: четене за всички, запис само за root
sudo chown adblue:adblue /var/lib/adblue

# Настройки: не презаписваме съществуващи (там може да има ключ за централата и калибрация)
if [ ! -f /etc/adblue/config.json ]; then
  CFG="$SRC/config.bozhurishte.json"     # частен файл (не е в Git); иначе примерът
  [ -f "$CFG" ] || CFG="$SRC/config.example.json"
  sudo cp "$CFG" /etc/adblue/config.json
  echo "config: инсталиран /etc/adblue/config.json от $(basename "$CFG")"
else
  echo "config: /etc/adblue/config.json вече съществува – оставен без промяна"
fi
sudo chown root:adblue /etc/adblue/config.json
sudo chmod 640 /etc/adblue/config.json

# Първоначален списък с карти (само ако базата е празна). cards_seed.json е частен (не е в Git) –
# без него картите идват от централната система при първата синхронизация.
[ -f "$SRC/cards_seed.json" ] && python3 - "$SRC/cards_seed.json" <<'PY'
import json, sys
sys.path.insert(0, "/opt/adblue")
from adblue_station.store import Store
s = Store("/var/lib/adblue/station.db")
if s.card_count() == 0:
    s.apply_cards(json.load(open(sys.argv[1], encoding="utf-8")))
    print("карти: заредени", s.card_count())
else:
    print("карти: базата вече има", s.card_count(), "– без промяна")
PY
sudo chown adblue:adblue /var/lib/adblue/station.db* 2>/dev/null || true

sudo cp "$SRC/adblue-station.service" /etc/systemd/system/
sudo systemctl daemon-reload
echo "услуга: инсталирана (adblue-station.service)"
