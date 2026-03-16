"""
DualSync Logger Module
Provides thread-safe logging with timestamps, severity levels,
and a callback mechanism so the UI can display log entries in real time.
"""

import threading
import datetime
from enum import Enum
from typing import Callable, List, Optional


class LogLevel(Enum):
    DEBUG = "DEBUG"
    INFO  = "INFO"
    WARN  = "WARN"
    ERROR = "ERROR"
    ACTION = "ACTION"   # user-visible sync actions


class LogEntry:
    def __init__(self, level: LogLevel, message: str):
        self.timestamp = datetime.datetime.now()
        self.level = level
        self.message = message

    def formatted(self) -> str:
        ts = self.timestamp.strftime("%H:%M:%S")
        return f"[{ts}] [{self.level.value:6s}] {self.message}"


class Logger:
    """
    Thread-safe logger that stores entries in memory and fires
    a UI callback whenever a new entry is appended.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._entries: List[LogEntry] = []
        self._callback: Optional[Callable[[LogEntry], None]] = None

    def set_callback(self, cb: Callable[[LogEntry], None]):
        """Register a function called on every new log entry (runs in logging thread)."""
        self._callback = cb

    def _log(self, level: LogLevel, message: str):
        entry = LogEntry(level, message)
        with self._lock:
            self._entries.append(entry)
        if self._callback:
            try:
                self._callback(entry)
            except Exception:
                pass  # never let logging crash the app

    def debug(self, msg: str):   self._log(LogLevel.DEBUG,  msg)
    def info(self, msg: str):    self._log(LogLevel.INFO,   msg)
    def warn(self, msg: str):    self._log(LogLevel.WARN,   msg)
    def error(self, msg: str):   self._log(LogLevel.ERROR,  msg)
    def action(self, msg: str):  self._log(LogLevel.ACTION, msg)

    def all_entries(self) -> List[LogEntry]:
        with self._lock:
            return list(self._entries)

    def clear(self):
        with self._lock:
            self._entries.clear()


# Module-level singleton
logger = Logger()
