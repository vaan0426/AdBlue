"""Дисплей. Засега само в лога (journal); OLED/HMI се добавя след като видим какво има на колонката."""
import logging

log = logging.getLogger("display")


class LogDisplay:
    def __init__(self):
        self.lines = ("", "")

    def show(self, line1: str, line2: str = ""):
        if (line1, line2) != self.lines:
            self.lines = (line1, line2)
            log.info("[ЕКРАН] %s | %s", line1, line2)
