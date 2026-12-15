"""Внос на данните, изтеглени от стария портал Viamons (tools/viamons_export.py).
   python scripts/import_viamons.py <viamons_cards.json> <viamons_fills.json>
Карти: колони [Карта, Машина, Водач, Фирма, id, id, блокирана(0/1)]. Зареждания: като стария CSV експорт."""
import csv
import io
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import cardstore  # noqa: E402
from app.normalize import normalize_card  # noqa: E402
import manage  # noqa: E402

cards_path, fills_path = sys.argv[1], sys.argv[2]

# ---- карти
rows = json.loads(Path(cards_path).read_text(encoding="utf-8"))["rows"]
stats = {"created": 0, "updated": 0, "unchanged": 0}
skipped = []
with manage.engine().begin() as c:
    for r in rows:
        number, reg, driver, company, status = r[0], r[1], r[2], r[3], r[-1]
        if not number[:1].isdigit() and reg.strip().isdigit():  # разменени полета в стария портал
            number, reg = reg.strip(), number
        try:
            normalize_card(number)
        except ValueError:
            skipped.append(f"{number} ({reg})")
            continue
        company = "" if company.strip().upper() == "НЯМА" else company
        note = f"водач: {driver}" if driver.strip() else ""
        try:
            res = cardstore.upsert_card(c, card_number=number, registration=reg or "БЕЗ-МПС", company=company,
                                        active=str(status) == "0", note=note, actor="import-viamons",
                                        legacy_number=number if number != normalize_card(number) else None)
            stats[res] += 1
        except ValueError as e:
            skipped.append(f"{number} ({reg}): {e}")
print("Карти:", stats)
print(f"Пропуснати (невалиден номер в стария портал): {len(skipped)}")
for s in skipped:
    print("   ", s)

# ---- зареждания: превръщаме в CSV формата на стария експорт и ползваме готовия внос
data = json.loads(Path(fills_path).read_text(encoding="utf-8"))
tmp = Path(tempfile.gettempdir()) / "viamons_fills_import.csv"
with open(tmp, "w", encoding="utf-8", newline="") as f:
    w = csv.writer(f, delimiter=";", quoting=csv.QUOTE_ALL)
    w.writerow(data["heads"])
    w.writerows(r[:7] for r in data["rows"])


class A:  # аргументи за manage.cmd_import_legacy_csv
    paths = [str(tmp)]


manage.cmd_import_legacy_csv(A)
tmp.unlink()
