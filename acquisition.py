"""命令行与图形界面共用的单次采集任务。"""

from dataclasses import dataclass, replace
import logging
import threading
import time

from port import VALUE_COUNT


log = logging.getLogger("led.session")
MAX_RECONNECTS = 5
MAX_WRITE_FAILURES = 3


@dataclass
class Status:
    """供界面读取的状态副本，时间戳和计数只属于本轮采集。"""

    phase: str = "待机"
    serial: str = "未连接"
    office: str = "未连接"
    error: str = ""
    started: float = 0
    ended: float = 0
    received: float = 0
    written: float = 0
    frames: int = 0
    crc_errors: int = 0
    writes: int = 0
    values: tuple = ()


class Acquisition:
    """生产者只覆盖最新快照，消费者与生产者共用一个条件变量。"""

    def __init__(self, port, writer, *, row_limit=VALUE_COUNT):
        """每次开始都新建任务，停止请求不会被后续初始化清除。"""
        if type(row_limit) is not int or row_limit <= 0:
            raise ValueError("写入行数上限必须是正整数")
        self.write_rows = min(row_limit, VALUE_COUNT)
        self.port = port
        self.writer = writer
        self._stop = writer.stop_event
        self._changed = threading.Condition()
        self._status = Status()

    def snapshot(self):
        """复制少量状态和不可变数据引用，不访问串口或 COM。"""
        with self._changed:
            return replace(self._status, crc_errors=self.port.crc_errors, office=self.writer.status)

    def stop(self):
        """只发停止信号并唤醒消费者，调用方无需等待 I/O。"""
        with self._changed:
            self._stop.set()
            if not self._status.ended:
                self._status.phase = "正在停止"
            self._changed.notify_all()

    def _fail(self, reason):
        """保留首个致命原因，后续清理错误仍写入日志。"""
        log.error(reason)
        with self._changed:
            if not self._status.error:
                self._status.error = reason
            self.stop()

    def _receive(self):
        """串口异常或超时后限次重连，收到有效数据才重置次数。"""
        retries = 0
        try:
            while not self._stop.is_set():
                values = None
                reason = self.port.last_error
                if self.port.is_connected:
                    try:
                        values = self.port.read_frame_blocking(stop_event=self._stop)
                        reason = self.port.last_error
                    except OSError as exc:
                        reason = f"串口读取异常：{exc}"
                if self._stop.is_set():
                    break
                if values is not None:
                    if len(values) != VALUE_COUNT:
                        raise ValueError(f"接收字段数错误，期望 {VALUE_COUNT}，实际 {len(values)}")
                    retries = 0
                    with self._changed:
                        self._status.values = tuple(values)
                        self._status.frames = self.port.frame_count
                        self._status.received = time.time()
                        self._status.serial = "已连接"
                        self._changed.notify_all()
                    continue

                reason = reason or "串口未连接或无有效帧"
                if retries >= MAX_RECONNECTS:
                    self._fail(f"串口重连 {MAX_RECONNECTS} 次仍无有效帧，{reason}")
                    break
                retries += 1
                with self._changed:
                    self._status.serial = f"重连 {retries}/{MAX_RECONNECTS}"
                log.warning("%s，正在重连串口（%d/%d）", reason, retries, MAX_RECONNECTS)
                if self.port.reconnect(self._stop):
                    with self._changed:
                        self._status.serial = "等待有效帧"
        except Exception as exc:
            self._fail(f"采集线程异常：{type(exc).__name__}：{exc}")
        finally:
            if not self._stop.is_set():
                self._fail("采集线程意外结束")

    def _write_latest(self):
        """在锁内按帧号取最新值，耗时写入和重试均在锁外完成。"""
        last_frame = failures = 0
        # 仅命令行主线程需要定期返回 Python 处理 Windows 的 Ctrl+C。
        timeout = 1.0 if threading.current_thread() is threading.main_thread() else None
        while not self._stop.is_set():
            with self._changed:
                self._changed.wait_for(
                    lambda: self._stop.is_set() or self._status.frames != last_frame,
                    timeout=timeout,
                )
                if self._stop.is_set():
                    return
                if self._status.frames == last_frame:
                    continue
                last_frame = self._status.frames
                # 命令行可缩小写入范围，接收快照仍保留整帧。
                values = self._status.values[:self.write_rows]

            if self.writer.write_data_to_column_b(values):
                failures = 0
                with self._changed:
                    self._status.written = time.time()
                    self._status.writes += 1
            elif not self._stop.is_set():
                failures += 1
                log.error("表格连续写入失败 %d/%d 次", failures, MAX_WRITE_FAILURES)
                if failures >= MAX_WRITE_FAILURES:
                    self._fail(f"表格连续写入失败 {failures} 次，{self.writer.last_error}")

    def run(self):
        """在调用线程创建、使用并释放 COM，先停读线程再关闭串口。"""
        with self._changed:
            if self._status.started:
                raise RuntimeError("采集任务不能重复启动")
            self._status.started = time.monotonic()
            self._status.phase = "正在启动"
            self._status.serial = "连接中"
        reader = threading.Thread(target=self._receive, name="led-serial")
        try:
            if self._stop.is_set():
                return
            if not self.port.connect():
                if not self._stop.is_set():
                    self._fail(self.port.last_error or "串口连接失败")
                return
            if self._stop.is_set():
                return
            with self._changed:
                self._status.serial = "已连接"
            reader.start()
            if self._stop.is_set():
                return
            if not self.writer.initialize():
                if not self._stop.is_set():
                    self._fail(self.writer.last_error or "表格初始化失败")
                return
            with self._changed:
                if self._stop.is_set():
                    return
                self._status.phase = "采集中"
            log.info("采集已启动，等待有效帧写入 B1:B%d", self.write_rows)
            self._write_latest()
        except KeyboardInterrupt:
            log.info("收到中断信号，正在停止采集")
        except Exception as exc:
            self._fail(f"写表线程异常：{type(exc).__name__}：{exc}")
        finally:
            self.stop()
            if reader.is_alive():
                self.port.cancel_read()
                reader.join()
            try:
                if not self.port.disconnect():
                    self._fail(self.port.last_error or "串口关闭失败")
            except Exception as exc:
                self._fail(f"释放串口失败：{exc}")
            try:
                if not self.writer.cleanup():
                    self._fail(self.writer.last_error or "表格清理失败")
            except Exception as exc:
                self._fail(f"释放表格资源失败：{exc}")
            with self._changed:
                self._status.serial = "已断开"
                self._status.ended = time.monotonic()
                self._status.phase = "故障" if self._status.error else "已停止"
            log.info("采集任务已结束")
