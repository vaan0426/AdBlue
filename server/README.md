# AdBlue Централа

Централна система за колонките AdBlue: карти → МПС → фирма, зареждания, справки, външно API.

## Части

| Път | За кого | Удостоверяване |
|---|---|---|
| `/` | хора (браузър): Зареждания, Справки, Карти, Колонки | потребител + парола (роли `admin` / `viewer`) |
| `/api/device/v1/sync` | колонката, на всеки 10 мин през SIM | `Authorization: Bearer <ключ на колонката>` |
| `/api/v1/...` | външни системи (само четене) | `X-API-Key: <ключ>` |
| `/api/docs` | документация на външното API и протокола на колонката | – |

## Синхронизация с колонката (`POST /api/device/v1/sync`)

Една заявка на всеки `next_sync_s` секунди (600):

```json
{ "cards_rev": 361, "sw_version": "2.0.0",
  "transactions": [{ "id": "uuid", "card": "0001193046", "started_at": "2026-12-14T10:00:00+02:00",
                     "ended_at": "...", "liters": 41.27, "pulses": 3879, "pulses_per_liter": 94.0,
                     "stop_reason": "nozzle", "flags": [], "status": "completed" }],
  "status": { "signal_dbm": -73 } }
```

Отговор: `accepted` (ID-та, които колонката може да маркира като изпратени), `rejected` (с причина – не се пращат повторно),
`cards` – `full=true` → замени целия списък; иначе добави/обнови `upsert`, изтрий `remove`; запомни `rev`.

* Идемпотентно: същото `id` второ път = прието, без дубликат (прекъсната SIM връзка).
* Картите не се трият, а се спират – така спирането стига до колонката.
* Отговорът е gzip – пълният списък от 361 карти е няколко KB.

## Външно API

* `GET /api/v1/transactions?since_seq=N&limit=1000` → `{items, next_seq, has_more}`. Пазете `next_seq` и го подавайте следващия път.
  `seq` е по реда на **получаване**, затова закъснели зареждания (колонката е била без връзка) също пристигат. Записите се показват 30 s след получаване.
  Допълнителни филтри: `date_from`, `date_to` (българско време), `company`, `registration`.
* `GET /api/v1/cards?active=true&company=...`
* `GET /api/v1/reports/{by-vehicle|by-company|by-day|anomalies}?date_from=&date_to=&company=`

## Карти

Каноничен номер: 10-цифрено десетично число на 32-битовия UID (както старата система, напр. `0001193046`).
Приемат се и HEX (`0x00123456`) и стари записи със слепен рег. номер (`CB3501TO0001234567`).
Регистрационните номера се нормализират: кирилица → латиница, без интервали/тирета.

## Локално

```powershell
python -m venv .venv; .\.venv\Scripts\pip install -r requirements.txt pytest httpx
.\.venv\Scripts\python -m pytest -q tests
$env:DATABASE_URL="sqlite:///./local_dev.db"; $env:COOKIE_SECURE="0"
.\.venv\Scripts\python manage.py create-user ivan --role admin
.\.venv\Scripts\python manage.py import-registry ..\data\cards_registry.json
.\.venv\Scripts\python manage.py import-legacy-csv Export_adblue-6-10.csv Export_adblue-7-10.csv
.\.venv\Scripts\python -m uvicorn app.asgi:app --port 8800
```

## Облак (Render)

`render.yaml` създава уеб услуга + PostgreSQL във Франкфурт. След първото пускане, в Shell на услугата:
`python manage.py create-user ...`, `create-device ...`, `create-api-client ...`, `import-registry ...`, `import-legacy-csv ...`.

## Още не е направено

* Миграции на схемата (Alembic) – засега `create_all`; нужни при първа промяна на таблиците в продукция.
* Софтуерът на колонката (клиент на този протокол) – следващ етап.
* Резервни копия на базата – от плана на Render + периодичен експорт.
