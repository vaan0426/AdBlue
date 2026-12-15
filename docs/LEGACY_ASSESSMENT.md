# LEGACY_ASSESSMENT – Andino IO LoRa / AdBlue (етап 1, офлайн)

**Версия:** 0.1 · 14.12.2026 · статус: частичен анализ – **legacy source и база данни НЕ са предоставени (блокер B01)**.

Анализирани входни данни:

| Източник | Път | Съдържание |
|---|---|---|
| Boot дял (FAT) | `Downloads\EFI\EFI\` | firmware на Pi, U-Boot, GRUB, `config.txt`, `extraconfig.txt`, 250 overlays |
| Спецификация | `Downloads\AI\Сонда\Andino_AdBlue_Claude\Andino_AdBlue_Claude\01–05` | техническо задание, задача, източници, inventory script, приемателни тестове |
| Снимки | `…\reference_photos\` | 2× платка, 1× табелка на помпата |

Означения: **CONF** – потвърдено от файл (цитиран), **OBS** – от снимка, **INF** – извод, **TBD** – за проверка на устройството.

---

## 1. Какво НЕ е в предоставените файлове

- Няма приложение (Python/Node/C/Node-RED), няма systemd unit, няма конфигурация на RFID/HMI, **няма база с картите**.
- Boot дялът съдържа само стандартен firmware на Raspberry Pi + bootloader. Приложението и данните са на Linux root дяла (btrfs), който Windows не чете.
- Датите на файловете (14.12.2026 14:29) са от копирането – не носят информация за версия.

## 2. Операционна система – разлика спрямо спецификацията

| Факт | Доказателство | Статус |
|---|---|---|
| ОС е **openSUSE** (Leap/Tumbleweed за RPi), **не Raspberry Pi OS** | `config.txt:4-9` („This file will get overwritten by updates… extraconfig.txt“, `kernel=u-boot.bin`), `EFI\BOOT\grub.cfg:1-4` (`btrfs_relative_path`, `/boot/grub2`) – типично за SUSE | CONF (INF за точната дистрибуция) |
| 64-bit (aarch64) | `ubootconfig.txt` → `arm_64bit=1`; `EFI\BOOT\bootaa64.efi` | CONF |
| Boot верига: Pi firmware → U-Boot → EFI → GRUB2 → kernel от btrfs | `config.txt:9`, `startup.nsh` (`bootaa64`), `grub.cfg` | CONF |
| Root FS: btrfs, UUID `f889336b-dc63-4ccd-bd93-f1e3d126da71` | `grub.cfg:2` | CONF |
| Boot дялът в работеща система е монтиран като `/boot/efi` (SUSE конвенция) | INF | TBD |

**Последици:**
1. `04_READONLY_INVENTORY.sh` търси `/boot/config.txt` и `/boot/firmware/config.txt` и използва `dpkg-query` → **на openSUSE и двете не работят**. Подготвен е коригиран скрипт: `tools/readonly_inventory_suse.sh`.
2. Пакетният мениджър е `zypper`/`rpm`. Библиотеки като `libgpiod`, `python3-RPi.GPIO`, `pigpio` идват с други имена/версии от тези в Raspberry Pi OS – да се провери какво реално ползва legacy.
3. btrfs може да има **snapshots (snapper)** – възможен източник на по-стари версии на базата/кода, ако текущата е повредена. TBD.
4. Коментарът в `config.txt:4-6` потвърждава, че ОС ъпдейт презаписва `config.txt` → **не се правят ъпдейти** преди архив (в съгласие със спецификацията §0).

## 3. Хардуерна конфигурация от boot дяла

`extraconfig.txt` (озаглавен „Andino IO from here“ – ръчна настройка по инструкциите на Andino):

| Ред | Настройка | Сверка със спецификация §2 | Файл налице? |
|---|---|---|---|
| 6 | `dtparam=spi=on` | съвпада | – |
| 9 | `dtparam=i2c_arm=on` | съвпада | – |
| 14 | `dtoverlay=i2c-rtc,ds3231` | съвпада (RTC 0x68) | `i2c-rtc.dtbo` ✔ |
| 22 | `dtoverlay=mcp2515-can0,oscillator=16000000,interrupt=25` | съвпада (CAN, CE0, BCM25) | `mcp2515-can0.dtbo` ✔ |
| 28 | `dtoverlay=pi3-miniuart-bt` | цел: modem на `/dev/ttyAMA0` | **✘ ЛИПСВА** (виж 3.1) |
| 33 | `dtoverlay=sc16is752-spi0-ce1,int_pin=24,xtal=11059200` | съвпада (RS485=`ttySC0`, RS232=`ttySC1`) | ✔ – custom Andino файл (SHA-256 различен от стандартния `sc16is752-spi0.dtbo`) |
| 37 | `dtoverlay=w1-gpio-pullup,gpiopin=22,extpullup=on` | 1-Wire BCM22 | ✔ |
| 38 | `dtoverlay=w1-gpio,gpiopin=22` | **дублиране** с ред 37 | ✔ (виж 3.2) |

### 3.1 НАХОДКА: UART на LoRa модема вероятно не е там, където се очаква

- `extraconfig.txt:28` зарежда `pi3-miniuart-bt`. Този файл **го няма** в `overlays\`. В новия firmware е преименуван на `miniuart-bt.dtbo` (наличен), а старото име работи само чрез `overlay_map.dtb` – **който също липсва** (`overlays\README:2497-2500`).
- В същото време `config.txt:45` зарежда `dtoverlay=enable-bt` (Bluetooth върху PL011).
- **INF:** Bluetooth най-вероятно държи PL011 (`/dev/ttyAMA0`), а LoRa модемът е на mini UART или не работи. Най-вероятна причина: ОС/firmware ъпдейт след първоначалната настройка.
- **TBD (runtime):** `ls -l /dev/serial*`, `dmesg | grep -i -E 'uart|tty|bluetooth'`. Да се провери **дали LoRa изобщо се използва** от legacy, преди да се „поправя“ каквото и да било.

### 3.2 НАХОДКА: два 1-Wire overlay-a на един и същ пин

`extraconfig.txt:37-38` зареждат и `w1-gpio-pullup`, и `w1-gpio` на BCM22. По документацията на Andino е **или-или**. Последствие: възможен конфликт/дублирана 1-Wire шина. Нисък риск (температурният датчик не е критичен), но **BCM22 е зает** – не се преназначава.

### 3.3 Друго

- `config.txt:69` (`[pi4]`) изисква `armstub8-rpi4.bin` – файлът липсва. При `arm_64bit=1` firmware ползва вграден stub → вероятно безвредно. TBD по `dmesg`.
- `dtoverlay=upstream`, `uboot-bcm2835-pl011`, `smbios` – SUSE специфични, не се пипат.
- Наличен е `bcm2711-rpi-4-b.dtb` → съвместимо с Pi 4B.

## 4. Наблюдения от снимките (OBS)

| Наблюдение | Значение |
|---|---|
| Надпис `Andino Lora`, `Version:01-08-00` | ревизия на платката – съвпада със спецификация §1 |
| Pi платка: `KCC: R-C-P2R-RPI4B` | **Raspberry Pi 4 Model B – потвърдено** (RAM TBD) |
| Чип `DS3231M` до K18 | RTC физически наличен |
| 3× Relpol RM12-2021-35-1005 (бобина 5 V DC; контакти AC 250 V 8 A / 277 V 10 A по корпуса) | рейтингът на корпуса на релето ≠ рейтинг на платката/клемите; спецификация B04 остава |
| 6 оптрона H11L3 | 6 цифрови входа, потвърдено. H11L3 е Schmitt-trigger оптрон → добър фронт, но скоростта зависи от входната RC верига (B03) |
| **2 сини джъмпера** на първите две входни позиции (отгоре) | INF: два входа в **пасивен/сух контакт** режим – съвместимо с два Reed канала на разходомер или с бутон. Кой DI е кой – TBD (не се гадае по снимка) |
| Сив кабел TELDOR към клемите отдясно, зона на RS485/RS232 | INF: вероятно RS485/RS232 към RFID четец или HMI. TBD |
| Модул върху K4 (горе) | вероятно LoRa модемът (RN2483) |
| microSD с червен етикет | оригиналната карта – **да не се презаписва, първо image** |
| Табелка PIUSI: F00101430, 230 V 50 Hz, 400 W, 1.95 A, 34 l/min, 1.6 bar, **20' ON / 20' OFF**, K24/SB325, 2024 | съвпада със спецификация §3.1 |

## 5. Таблица на заетите ресурси (известно до момента)

| Ресурс | Кой го ползва | Източник | Статус |
|---|---|---|---|
| BCM 2/3 (I2C) | RTC DS3231 (+ OLED?) | extraconfig:9,14 | CONF |
| BCM 7–11 (SPI0) | MCP2515 (CE0), SC16IS752 (CE1) | extraconfig:6,22,33 | CONF |
| BCM 22 | 1-Wire (два overlay-a) | extraconfig:37-38 | CONF |
| BCM 24 | IRQ на SC16IS752 | extraconfig:33 | CONF |
| BCM 25 | IRQ на MCP2515 | extraconfig:22 | CONF |
| BCM 14/15 (UART) | Bluetooth **или** LoRa – неясно | config:45 vs extraconfig:28 | **конфликт, TBD** |
| BCM 13,19,16,26,20,21 (DI1–6) | неизвестно – определя се от legacy кода | – | TBD |
| BCM 5,6,12 (Relay 1–3) | неизвестно; polarity/startup неизвестни | – | TBD |
| BCM 18 (power fail) | неизвестно | – | TBD |
| `/dev/ttySC0` (RS485), `/dev/ttySC1` (RS232) | вероятно RFID/HMI | – | TBD |

## 6. RFID карти и база данни – какво трябва, за да се мигрират без загуба

Нищо от това не е в предоставените файлове. Необходимо (по реда на важност):

1. **Пълен image на microSD** (Win32 Disk Imager → Read, след контролирано изключване) + SHA-256. Без това – никакви други действия.
2. От root дяла (чрез image-а, не на живо): базата (`*.db`, `*.sqlite`, JSON/CSV, Node-RED `flows*.json` + context), кодът на приложението, systemd units, crontab, конфигурации.
3. Формат на UID в базата (hex/dec, байтов ред, 4/7 байта, Wiegand?) – определя съвместимостта с какъвто и да е нов четец.
4. Връзка карта ↔ шофьор ↔ автомобил ↔ лимит, ако съществува.
5. Наличните `Downloads\Export_adblue-6-10.csv`, `Export_adblue-7-10.csv`, `Export_2026_12_14.xlsx` – ако идват от тази система, дават формата на записите още преди достъп до базата.

## 7. Keep / change / retire (предварително)

| Елемент | Решение | Обосновка |
|---|---|---|
| Raspberry Pi 4B + Andino IO LoRa | **keep** | потвърден хардуер; без покупка на нов контролер |
| openSUSE + U-Boot/GRUB boot верига | **keep** в етап 1 | смяна на ОС = най-високият риск за загуба на данни/драйвери; решава се след анализа на legacy |
| `extraconfig.txt` | **keep**, без промени | дефектите в 3.1/3.2 се коригират само след runtime доказателство и одобрение |
| Приложение / база | **неизвестно** | блокер B01 |

## 8. Блокери (актуализирани)

| ID | Блокер | Какво го затваря |
|---|---|---|
| B01 | Няма legacy source и база | image на microSD + извличане на root дяла |
| B01a | **НОВ:** inventory скриптът не е за openSUSE | `tools/readonly_inventory_suse.sh` (готов) |
| B06 | Serial ownership; **НОВ:** вероятен конфликт BT/LoRa на PL011 | runtime: `/dev/serial*`, `dmesg`, legacy код |
| B02–B05, B07–B10 | без промяна спрямо спецификация §7 | – |

## 9. Следващи стъпки

1. Image на SD картата (застраховка за картите).
2. Ако устройството е достъпно по SSH – изпълнение на `tools/readonly_inventory_suse.sh` (само чете) и изпращане на изхода.
3. Извличане на приложението и базата от image-а → пълен `LEGACY_ASSESSMENT.md` с файл:ред за всяка функция.
4. Едва тогава: `HARDWARE_MAPPING.md`, `MIGRATION_PLAN.md`, `RISK_REGISTER.md`, `TEST_PLAN.md` – без legacy те биха били гадаене.
