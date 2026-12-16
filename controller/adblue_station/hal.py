"""Хардуерен слой. GpiodHal – истинският (Linux GPIO character device, libgpiod v2). MockHal – за тестове/симулация.

Безопасност: изходът на помпата се заявява с начална стойност ИЗКЛЮЧЕНО още в момента на заявката,
така че от момента, в който програмата поеме пина, помпата е изключена. Състоянието ПРЕДИ стартиране
на програмата се определя от хардуера и се проверява от електротехник.
"""
import logging
import threading
from datetime import timedelta

log = logging.getLogger("hal")


class MockHal:
    def __init__(self):
        self.pump_on = False
        self.pump_log: list[bool] = []
        self.stop_pressed = False
        self._main = self._check = self._lost = 0
        self._lock = threading.Lock()

    def set_pump(self, on: bool) -> None:
        self.pump_on = bool(on)
        self.pump_log.append(self.pump_on)

    def read_stop(self) -> bool:
        return self.stop_pressed

    def relays(self) -> list[bool]:
        return [self.pump_on, self.pump_on]

    def flow_level(self) -> bool:
        return True

    def inject(self, pulses: int, check: int | None = None, lost: int = 0) -> None:
        with self._lock:
            self._main += pulses
            self._check += pulses if check is None else check
            self._lost += lost

    def take_pulses(self) -> tuple[int, int, int]:
        with self._lock:
            r = (self._main, self._check, self._lost)
            self._main = self._check = self._lost = 0
            return r

    def close(self) -> None:
        self.set_pump(False)


class GpiodHal:
    def __init__(self, g):
        import gpiod
        from gpiod.line import Direction, Edge, Value

        self._Value = Value
        self.g = g
        self._lock = threading.Lock()
        self._counts = {"main": 0, "check": 0, "lost": 0}
        self._last_seq: dict[int, int] = {}

        # 1) Помпа – изходи (фаза + нула), ИЗКЛЮЧЕНИ от момента на заявката
        self.pump_pins = [int(p) for p in g.pump_pins]
        self.out = gpiod.request_lines(g.chip, consumer="adblue-pump", config={
            tuple(self.pump_pins): gpiod.LineSettings(direction=Direction.OUTPUT, active_low=not g.pump_active_high,
                                                      output_value=Value.INACTIVE)})

        # 2) Разходомер – събития по фронт с времева марка от ядрото
        edge = Edge.FALLING if g.flow_edge == "falling" else Edge.RISING
        deb = timedelta(microseconds=g.flow_debounce_us)
        flow_cfg = {g.flow_pin: gpiod.LineSettings(direction=Direction.INPUT, edge_detection=edge, debounce_period=deb)}
        if g.flow_check_pin is not None:
            flow_cfg[g.flow_check_pin] = gpiod.LineSettings(direction=Direction.INPUT, edge_detection=edge,
                                                            debounce_period=deb)
        self.flow = gpiod.request_lines(g.chip, consumer="adblue-flow", config=flow_cfg)

        # 3) STOP бутон
        self.stop = None
        if g.stop_pin is not None:
            self.stop = gpiod.request_lines(g.chip, consumer="adblue-stop", config={
                g.stop_pin: gpiod.LineSettings(direction=Direction.INPUT, active_low=not g.stop_active_high)})

        self._running = True
        self._thread = threading.Thread(target=self._pulse_loop, name="pulses", daemon=True)
        self._thread.start()

    def _pulse_loop(self):
        while self._running:
            try:
                if not self.flow.wait_edge_events(timedelta(milliseconds=200)):
                    continue
                events = self.flow.read_edge_events()
            except Exception:  # noqa: BLE001
                log.exception("грешка при четене на импулси")
                with self._lock:
                    self._counts["lost"] += 1  # непознато качество -> станцията прекратява
                continue
            with self._lock:
                for ev in events:
                    key = "main" if ev.line_offset == self.g.flow_pin else "check"
                    self._counts[key] += 1
                    last = self._last_seq.get(ev.line_offset)
                    if last is not None and ev.line_seqno > last + 1:  # ядрото е изпуснало събития
                        self._counts["lost"] += ev.line_seqno - last - 1
                    self._last_seq[ev.line_offset] = ev.line_seqno

    def take_pulses(self) -> tuple[int, int, int]:
        with self._lock:
            r = (self._counts["main"], self._counts["check"], self._counts["lost"])
            self._counts.update(main=0, check=0, lost=0)
            return r

    def set_pump(self, on: bool) -> None:
        v = self._Value.ACTIVE if on else self._Value.INACTIVE
        self.out.set_values({p: v for p in self.pump_pins})  # двете релета с една команда

    def relays(self) -> list[bool]:
        """Реалното ниво на изходите към релетата (не последната команда). Самите контакти нямат обратна връзка."""
        return [v == self._Value.ACTIVE for v in self.out.get_values(self.pump_pins)]

    def flow_level(self) -> bool:
        """Входът на разходомера: True = отворен контакт (покой), False = затворен."""
        return self.flow.get_value(self.g.flow_pin) == self._Value.ACTIVE

    def read_stop(self) -> bool:
        return self.stop is not None and self.stop.get_value(self.g.stop_pin) == self._Value.ACTIVE

    def close(self) -> None:
        try:
            self.set_pump(False)
        finally:
            self._running = False
            for r in (self.out, self.flow, self.stop):
                if r is not None:
                    r.release()
