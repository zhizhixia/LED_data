"""有界的界面日志和用户目录滚动日志。"""

from collections import deque
import logging
from logging.handlers import RotatingFileHandler
import sys
import time


LOG_LINES = 400


class ChineseFormatter(logging.Formatter):
    """每条日志占一行，界面与磁盘共用中文级别。"""

    def format(self, record):
        """保留原始错误信息，限制单条长度。"""
        level = "错误" if record.levelno >= logging.ERROR else (
            "警告" if record.levelno >= logging.WARNING else "信息"
        )
        message = " ".join(record.getMessage().splitlines())
        if len(message) > 1500:
            message = message[:1499] + "…"
        return f"{self.formatTime(record, self.datefmt)}  {level}  {message}"


class GuiLog(RotatingFileHandler):
    """线程只提交文本，Tk 主线程按批取出；磁盘写失败时仍提供界面日志。"""

    def __init__(self, path):
        """最多保留当前文件和两个备份，每个约 1 MiB。"""
        super().__init__(path, maxBytes=1024 * 1024,
                         backupCount=2, encoding="utf-8", delay=True)
        self.setFormatter(ChineseFormatter(datefmt="%Y-%m-%d %H:%M:%S"))
        self._pending = deque(maxlen=LOG_LINES)
        self._disk_ok = True
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._disable_disk(exc)

    def _disable_disk(self, exc):
        """避免同一磁盘故障反复刷屏。"""
        self._disk_ok = False
        self._pending.append((logging.ERROR, f"{time.strftime('%H:%M:%S')}  错误  "
                              f"无法写入日志，本次仅在窗口显示：{exc}"))

    def emit(self, record):
        """保留分级文本，窗口中省去日期。"""
        self._pending.append((record.levelno, self.format(record)[11:]))
        if self._disk_ok:
            super().emit(record)

    def handleError(self, record):
        """把滚动文件处理器捕获的异常报告到界面，避免递归记录。"""
        self._disable_disk(sys.exc_info()[1])

    def drain(self):
        """取走待显示的日志，释放锁后主线程再更新控件。"""
        self.acquire()
        try:
            records = list(self._pending)
            self._pending.clear()
            return records
        finally:
            self.release()
