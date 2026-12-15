# Задача: проект за дисплея Kinco GL043E в Kinco DTools V4.4

Задачата е за Claude с Computer use. Работи се в **Kinco DTools V4.4.0** (вече отворена, проект
`C:\Kinco\Kinco DTools V4.4.0\project\AdBlue\AdBlue.dpj`). Дисплеят е на AdBlue колонка; той е
**Modbus master** и чете/пише в контролера (Raspberry Pi), който е **slave, адрес 1**.

**Пълната инструкция за човек (със проверка и отстраняване на проблеми): `docs\ИНСТРУКЦИЯ_ДИСПЛЕЙ.md`.**

Справки (локално):
* Ръководство: `C:\Kinco\Kinco DTools V4.4.0\doc\ENG\Kinco DTools User Manual.pdf`
  – Bitmap: стр. 227 и 363 (Lib → New Graphics → Bit Map → в редактора Draw → Load Image → Save)
  – PLC Control → Change Window: стр. 296–297
* Свързване Modbus: `C:\Kinco\Kinco DTools V4.4.0\doc\ENG\HMI and PLC connecting guide.pdf`, стр. 404–409
* Таблица на регистрите: `C:\Users\ivan.simeonov\Documents\AdBlue_Andino\docs\DISPLAY_MODBUS_MAP.md`
* Схема с позициите: `C:\Users\ivan.simeonov\Documents\AdBlue_Andino\display\LAYOUT_dtools.png`
* Фонове 480×272 (BMP): `C:\Users\ivan.simeonov\Documents\AdBlue_Andino\display\screen0_loading.bmp`,
  `screen10_idle.bmp`, `screen11_fill.bmp`, `screen12_cal.bmp`

## Вече направено
* Проект за **GL043E**, хоризонтален.
* NetPort0: IP 192.168.100.54 / 255.255.255.0 / шлюз 192.168.100.1 (само за качване на проекта).
* Екран **0** преименуван на **Loading**; на него е поставен Bitmap компонент **BG0** с графиката
  **Transpress** (фон `screen0_loading.bmp`) на цял екран.

## 1. Поправка на връзката (SysParam → System Parameters → COM0)
* В таблицата на COM0 изтрий реда „PLC / Modbus RTU Slave“ (грешен: при Kinco „Slave“ = дисплеят е slave).
* Manufacturer **Modbus**, Protocol **Modbus RTU Extend** (БЕЗ „Zero-based“) → Add → Station **1**.
* Communication Parameters: CommType **RS485** (2 проводника; ако се пита: RS485-2W), baud **115200**,
  data **8**, parity **none**, stop **1**. (При Add стойностите се връщат на 9600/even – да се зададат отново.)
* Finish. Устройството ще е PLC_0_1. В обектите Addr. Type вече трябва да има 0X / 4X.

## 2. Екран 0 – Loading (вече има фон)
* **Bar Picture** (Graph element window → „Bar Picture“; в менюто: Components → Chart):
  Read Address: PLC **PLC_0_1**, Addr. Type **4X**, Address **21**, BIN, 1 word.
  Таб Bar/Scale: минимум **0**, максимум **100**, посока отляво надясно, цвят на запълване бял.
  Позиция/размер: **X 23, Y 199, W 434, H 30** (точно в бялата рамка на фона).

## 3. Нови екрани 10, 11, 12
Screen → New Screen (или иконата за нов екран). Номер и име:
| № | Име | Фон (Lib → New Graphics → Bit Map, 480×272, Load Image, Save; после Components → Graph And Animation → Bitmap на 0,0) |
|---|---|---|
| 10 | Idle | `screen10_idle.bmp` |
| 11 | Fill | `screen11_fill.bmp` |
| 12 | Calibration | `screen12_cal.bmp` |

### Екран 10 – Idle
* Message Display / текст по стойност, адрес **4X7**, позиция X40 Y222 W400 H36, бял текст, центриран:
  0 → (празно), 1 „Непозната или блокирана карта“, 2 „Помпата почива – изчакайте“, 3 „Колонката е заета“,
  4 „Нечетима карта – опитайте пак“, 5 „Твърде голяма корекция“, 6 „Калибрирано ✓“, 7 „Калибрацията е отказана“,
  8 „Зареждането приключи“, 9 „Отпуснете STOP“, 10 „Няма поток“.

### Екран 11 – Fill (карта приета)
* **ASCII Display** (Data Display → ASCII): адрес **4X11**, дължина **16 знака** (8 думи), нормален ред на байтовете,
  шрифт голям/удебелен (~40–48), черен, позиция **X20 Y34 W440 H66**.
* **Number Display**: адрес **4X3**, 16-bit unsigned, **2 знака след запетаята** (стойност ×100),
  шрифт много голям (~56–64), позиция **X20 Y130 W270 H75**.
* **Number Display**: адрес **4X10** (секунди до спиране), 0 знака, ~20, позиция X20 Y222 W200 H36.
* **Бутон STOP**: Bit State Switch, Write Address **0X1** (PLC_0_1), режим **Momentary/моментен ON**,
  червен, надпис „STOP“, позиция **X330 Y196 W140 H68** (долу вдясно).

### Екран 12 – Calibration
* Number Display **4X4** (2 знака) – X20 Y66 W170 H46; Number Display **4X5** (2 знака) – X250 Y66 W185 H46.
* Бутони (Bit State Switch, Momentary ON, PLC_0_1):
  „−−“ **0X5** X20 Y128 W100 H52 · „−“ **0X3** X130 Y128 W100 H52 · „+“ **0X2** X250 Y128 W100 H52 ·
  „++“ **0X4** X360 Y128 W100 H52 · „ОТКАЗ“ **0X7** X20 Y200 W200 H62 · „ГОТОВО“ **0X6** X260 Y200 W200 H62 (зелен).

## 4. Автоматична смяна на екраните
Lib/Tools → **PLC Control** → Add: Control Type **Change Window**, адрес **PLC_0_1 4X19**
(дисплеят записва текущия екран в 4X20 – това е нормално). Контролерът пише: 10 Idle, 11 Fill, 12 Calibration.
Екран 0 (Loading) е началният; Kinco игнорира 0 при Change Window – това е очаквано.
SysParam → HMI атрибути: **начален екран = 0**.

## 5. Запис и компилиране
File → Save. Tools → Compile (провери Message window: Error 0). **Не качвай** в дисплея без потребителя –
качването става по Ethernet (192.168.100.54) или USB и потребителят трябва да потвърди.

## Правила
* Не изтривай екраните 1–9, 32766, 32767 (системни).
* При съмнение за позиция – отвори `LAYOUT_dtools.png`.
* Не пипай друго в системата освен DTools.
