"""每轮采集独占一个串口管理器，只发布最新有效帧。"""

from dataclasses import dataclass, replace
import logging
import threading
import time

from port import SerialPortManager, VALUE_COUNT


log = logging.getLogger("led.live")
TIMEOUT = 30
BACKOFF = (1, 2, 4, 8, 16, 30)


@dataclass(frozen=True)
class Snapshot:
    """失效时清空数值，保留最后有效帧的单调时间，供管理页显示距今秒数。"""

    phase: str = "待机"
    values: tuple = ()
    received: float | None = None
    frames: int = 0
    deadline: float | None = None
    error: str = ""

    def at(self, now: float) -> "Snapshot":
        """即使驱动仍阻塞，显示端也不能越过本次等待的截止时间。"""
        if self.deadline is not None and now >= self.deadline:
            return replace(self, phase="数据超时", values=(), deadline=None,
                           error=f"{TIMEOUT} 秒未收到有效帧")
        return self


class Receiver:
    """一次性任务。工作线程负责打开、阻塞读和关闭，取消请求不占用 Tk。"""

    def __init__(self, port: SerialPortManager):
        """构造时不访问设备。"""
        self.port = port
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._latest = Snapshot()
        self._retry = 0
        self._reader = threading.Thread(target=self._run, name="led-live-reader")
        self._cancel = threading.Thread(target=port.cancel_read, name="led-live-cancel")

    def start(self):
        """由管理线程启动一次，已取消的任务不再启动。"""
        if self._stop.is_set() or self._reader.ident is not None:
            raise RuntimeError("请为新一轮采集创建独立任务")
        self._reader.start()

    def is_alive(self) -> bool:
        """两条线程都结束后才可重新开始或销毁窗口。"""
        return self._reader.is_alive() or self._cancel.is_alive()

    def snapshot(self, now: float | None = None) -> Snapshot:
        """锁内只取不可变引用，锁外判定有效期。"""
        with self._lock:
            latest = self._latest
        return latest.at(time.monotonic() if now is None else now)

    def stop(self):
        """先阻止发布和重连，再异步取消正在等待的读操作。"""
        with self._lock:
            if self._stop.is_set():
                return
            self._stop.set()
            current = self._latest
            if not self._reader.is_alive():
                return
            self._latest = replace(current, phase="正在停止", values=(), deadline=None)
            if current.deadline is not None:
                self._cancel.start()

    def _publish(self, phase: str, *, values=(), deadline=None, error="", **changes) -> bool:
        """停止与快照替换串行化，其他操作均不持有状态锁。"""
        with self._lock:
            if self._stop.is_set():
                return False
            self._latest = replace(self._latest, phase=phase, values=values,
                                   deadline=deadline, error=error, **changes)
            return True

    def _receive(self):
        """打开成功只进入等待态。只有通过原协议校验的帧才能重置退避。"""
        if self._stop.is_set():
            return
        if not self.port.connect():
            self._publish("串口断开", error=self.port.last_error)
            return
        if not self._publish("等待有效帧", deadline=time.monotonic() + TIMEOUT):
            return
        first = True
        while not self._stop.is_set():
            values = self.port.read_frame_blocking(timeout_seconds=TIMEOUT, stop_event=self._stop)
            if self._stop.is_set():
                return
            if values is None:
                phase = "数据超时" if self.port.is_connected else "串口断开"
                self._publish(phase, error=self.port.last_error)
                return
            received = time.monotonic()
            if len(values) != VALUE_COUNT:
                raise ValueError(f"需要 {VALUE_COUNT} 个字段，实际收到 {len(values)} 个")
            if not self._publish("正常", values=tuple(values), received=received,
                                 deadline=received + TIMEOUT, frames=self.port.frame_count):
                return
            self._retry = 0
            if first:
                log.info("%s 已收到有效帧，开始直显", self.port.port_name)
                first = False

    def _run(self):
        """掉线立即撤销数据，先释放端口再退避。异常退出也必须释放。"""
        failure = ""
        try:
            while self._publish("正在连接"):
                try:
                    self._receive()
                except OSError as exc:
                    self._publish("串口断开", error=f"串口异常：{exc}")
                    log.error("串口异常：%s", exc)
                except Exception as exc:
                    self._publish("采集故障", error=str(exc))
                    raise
                finally:
                    if not self.port.disconnect():
                        raise OSError(self.port.last_error or "释放串口失败")
                if self._stop.is_set():
                    break
                delay = BACKOFF[self._retry]
                self._retry = min(self._retry + 1, len(BACKOFF) - 1)
                log.warning("%s，%s 秒后重连", self.snapshot().phase, delay)
                if self._stop.wait(delay):
                    break
        except Exception as exc:
            failure = f"采集线程异常，{type(exc).__name__}：{exc}"
            log.exception(failure)
        finally:
            with self._lock:
                self._stop.set()
                self._latest = replace(self._latest, phase="采集故障" if failure else "已停止",
                                       values=(), deadline=None, error=failure)
            if not failure:
                log.info("采集已停止")
