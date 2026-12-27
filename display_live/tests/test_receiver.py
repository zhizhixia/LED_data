"""用内存串口驱动真实阻塞读、校验、解码和重连路径。"""

from dataclasses import FrozenInstanceError
from queue import Queue
import struct
import threading
import unittest
from unittest.mock import Mock, patch

from display_live.receiver import Receiver, TIMEOUT
from port import SerialPortManager


def packet(marker):
    """只构造合成输入，校验码调用项目现有实现。"""
    payload = struct.pack(">46f20h", marker, -12.34567, *range(44),
                          -32768, -1, 0, 1, 2, 2024, 2, 29, 23, 59, 58, *range(9))
    body = bytes.fromhex("05 10 00 00 00 70 E0") + payload
    return body + SerialPortManager._crc16(body)


FIRST = packet(1)
SECOND = packet(2)
BAD = FIRST[:-1] + bytes([FIRST[-1] ^ 1])


class Wire:
    """只有读接口，显式握手使每次断言都在下一次阻塞读取时执行。"""

    def __init__(self):
        """用独立的请求和数据队列控制读操作时序。"""
        self.is_open = True
        self.timeout = 2
        self.pending = b""
        self.requests = Queue()
        self.data = Queue()
        self.cancelled = threading.Event()
        self.closed = threading.Event()

    @property
    def in_waiting(self):
        """报告已到达的剩余字节，不主动投递后续数据。"""
        return len(self.pending)

    def read(self, size):
        """模拟阻塞读取、积压和驱动异常。"""
        if not self.pending:
            self.requests.put((size, threading.get_ident()))
            block = self.data.get(timeout=4)
            if isinstance(block, Exception):
                raise block
            self.pending = block
        result, self.pending = self.pending[:size], self.pending[size:]
        return result

    def waiting(self):
        """等接收线程真正进入下一次读取，再允许测试继续。"""
        return self.requests.get(timeout=2)

    def cancel_read(self):
        """取消时故意交付迟到的整帧。"""
        self.cancelled.set()
        self.data.put(SECOND)

    def close(self):
        """记录执行关闭的线程并通知测试。"""
        self.owner = threading.get_ident()
        self.closed.set()


class ReceiverTests(unittest.TestCase):
    """所有连接均由明确的串口替身接管。"""

    def setUp(self):
        """接管时间和串口工厂，确保每例都从独立任务开始。"""
        self.now = 0.0
        clock = Mock()
        clock.monotonic.side_effect = lambda: self.now
        self.enterContext(patch("port.time", clock))
        self.enterContext(patch("display_live.receiver.time", clock))
        self.port_log = self.enterContext(patch("port.log"))
        self.live_log = self.enterContext(patch("display_live.receiver.log"))
        self.wire = Wire()
        self.opened = []
        self.factory = self.enterContext(patch("port.serial.Serial", side_effect=self.open_wire))
        self.port = SerialPortManager("COM63", 57600)
        self.job = Receiver(self.port)
        self.addCleanup(self.finish)

    def open_wire(self, **params):
        """记录打开操作的线程并返回内存串口。"""
        self.opened.append(threading.get_ident())
        return self.wire

    def finish(self):
        """先结束线程，再撤销串口替身。"""
        self.job.stop()
        for worker in (self.job._reader, self.job._cancel):
            if worker.ident is not None:
                worker.join(2)
        self.assertFalse(self.job.is_alive())

    def test_real_stream_latest_and_irregular_arrivals(self):
        """跨块帧头、坏帧、积压合帧和不等间隔均走真实解析。"""
        self.factory.assert_not_called()
        self.job.start()
        size, owner = self.wire.waiting()
        self.assertEqual((size, self.opened), (233, [owner]))
        self.assertNotEqual(owner, threading.get_ident())
        self.factory.assert_called_once_with(port="COM63", baudrate=57600, bytesize=8,
                                             stopbits=1, parity="N", timeout=2.0)
        self.assertEqual(self.job.snapshot().phase, "等待有效帧")
        self.wire.data.put(b"noise" + BAD + FIRST[:4])
        self.assertEqual(self.wire.waiting()[0], 229)
        self.assertIsNone(self.job.snapshot().received)
        self.wire.data.put(FIRST[4:120])
        self.assertEqual(self.wire.waiting()[0], 113)
        self.wire.data.put(FIRST[120:])
        self.wire.waiting()
        initial = self.job.snapshot()
        self.assertEqual((initial.received, initial.values[:2]), (0, (1.0, -12.3457)))
        self.assertEqual(initial.values[46:48], (-32768, -1))
        with self.assertRaises(FrozenInstanceError):
            initial.values = ()
        self.now = 0.13
        self.wire.data.put(BAD + FIRST + SECOND + BAD)
        self.wire.waiting()
        latest = self.job.snapshot()
        self.assertEqual((latest.frames, latest.received, latest.values[0]), (3, 0.13, 2))
        self.assertEqual((initial.frames, self.port.crc_errors), (1, 3))
        self.port_log.warning.assert_called_once()
        self.now = 7.6
        self.wire.data.put(FIRST)
        self.wire.waiting()
        self.assertEqual((self.job.snapshot().received, self.job.snapshot().frames), (7.6, 4))
        self.finish()
        self.assertEqual(self.wire.owner, owner)
        self.assertTrue(self.wire.cancelled.is_set())
        self.assertEqual((self.job.snapshot().values, self.job.snapshot().frames), ((), 4))
        self.assertEqual(self.job.snapshot().phase, "已停止")
        self.factory.assert_called_once()

    def test_deadline_and_noisy_timeout(self):
        """无数据时显示端先过期，连续噪声和错误校验都不能续期。"""
        self.job.start()
        self.wire.waiting()
        self.wire.data.put(FIRST)
        self.wire.waiting()
        self.now = TIMEOUT - 0.25
        self.wire.data.put(BAD + b"noise")
        self.wire.waiting()
        self.assertEqual(self.job.snapshot().received, 0)
        self.assertEqual(self.wire.timeout, 0.25)
        self.now = TIMEOUT
        self.assertEqual(self.job.snapshot().phase, "数据超时")
        self.assertEqual(self.job.snapshot().values, ())
        self.wire.data.put(BAD)
        self.assertTrue(self.wire.closed.wait(2))
        self.assertIn("30 秒", self.job.snapshot().error)
        self.finish()
        self.factory.assert_called_once()

    def test_disconnect_reconnect_needs_valid_frame(self):
        """读错后丢弃旧尾，成功重开也不能复活旧值。"""
        next_wire = Wire()
        self.factory.side_effect = [self.wire, next_wire]
        self.enterContext(patch("display_live.receiver.BACKOFF", (0,)))
        self.job.start()
        self.wire.waiting()
        self.wire.data.put(FIRST + SECOND[:100])
        self.wire.waiting()
        self.wire.data.put(OSError("拔出"))
        next_wire.waiting()
        self.assertTrue(self.wire.closed.is_set())
        self.assertEqual(self.job.snapshot().phase, "等待有效帧")
        self.assertFalse(self.job.snapshot().values)
        next_wire.data.put(SECOND[100:] + BAD)
        next_wire.waiting()
        self.assertEqual(self.job.snapshot().frames, 1)
        self.now = 51
        next_wire.data.put(SECOND)
        next_wire.waiting()
        restored = self.job.snapshot()
        self.assertEqual((restored.values[0], restored.received, restored.frames), (2, 51, 2))
        self.finish()
        self.assertTrue(next_wire.closed.is_set())
        self.assertEqual(self.factory.call_count, 2)

    def test_backoff_cap_reset_and_interrupt(self):
        """打不开与断开交替，只有有效帧重置退避，停止打断最长等待。"""
        times = []
        backing_off = threading.Event()
        wait = self.job._stop.wait

        def controlled_wait(delay):
            """记录重试间隔，用事件控制最后一次等待。"""
            times.append(delay)
            if len(times) < 6:
                return False
            backing_off.set()
            return wait(30)

        self.enterContext(patch.object(self.job._stop, "wait", side_effect=controlled_wait))
        self.enterContext(patch("display_live.receiver.BACKOFF", (1, 2, 3)))
        failed = OSError("占用")
        self.factory.side_effect = [failed, failed, failed, failed, self.wire, failed]
        self.job.start()
        self.wire.waiting()
        self.wire.data.put(FIRST)
        self.wire.waiting()
        self.wire.data.put(OSError("拔出"))
        self.assertTrue(self.wire.closed.wait(2))
        self.assertTrue(backing_off.wait(2))
        self.assertEqual(self.job.snapshot().phase, "串口断开")
        self.assertIn("占用", self.job.snapshot().error)
        self.assertFalse(self.job.snapshot().values)
        self.finish()
        self.assertEqual(times, [1, 2, 3, 3, 1, 2])
        self.assertEqual(self.live_log.warning.call_count, 6)
        self.assertEqual(self.factory.call_count, 6)

    def test_stop_during_open_and_duplicate_start(self):
        """打开期间停止，不阻塞调用方，不开始第一次读。"""
        entered, release = threading.Event(), threading.Event()

        def delayed_open(**params):
            """让打开操作停在可控位置，验证停止请求及时返回。"""
            entered.set()
            release.wait(2)
            return self.wire

        self.factory.side_effect = delayed_open
        self.job.start()
        self.assertTrue(entered.wait(2))
        with self.assertRaises(RuntimeError):
            self.job.start()
        self.job.stop()
        self.assertEqual(self.job.snapshot().phase, "正在停止")
        release.set()
        self.finish()
        self.assertTrue(self.wire.requests.empty())
        self.assertTrue(self.wire.closed.is_set())
        self.factory.assert_called_once()

    def test_slow_cancel_cannot_delay_invalidation(self):
        """取消读取也可能阻塞，此时显示层必须已清空且不再接收晚到帧。"""
        entered, release = threading.Event(), threading.Event()
        cancel = self.wire.cancel_read

        def slow_cancel():
            """延迟驱动取消，确保画面失效不依赖其返回。"""
            entered.set()
            release.wait(3)
            cancel()

        self.wire.cancel_read = slow_cancel
        self.job.start()
        self.wire.waiting()
        self.wire.data.put(FIRST)
        self.wire.waiting()
        self.job.stop()
        try:
            self.assertTrue(entered.wait(2))
            self.assertTrue(self.job.is_alive())
            self.assertFalse(self.job.snapshot().values)
            self.assertFalse(self.wire.cancelled.is_set())
        finally:
            release.set()
        self.finish()
        self.assertEqual(self.job.snapshot().frames, 1)
        self.factory.assert_called_once()

    def test_stop_before_start(self):
        """检查预先取消的任务不能再次启动或占用端口。"""
        self.job.stop()
        with self.assertRaises(RuntimeError):
            self.job.start()
        self.factory.assert_not_called()

    def test_release_failure_is_reported(self):
        """释放失败不能宣称已经正常停止，也不能继续开口。"""
        self.wire.close = Mock(side_effect=OSError("驱动关闭失败"))
        self.job.start()
        self.wire.waiting()
        self.wire.data.put(FIRST)
        self.wire.waiting()
        self.finish()
        status = self.job.snapshot()
        self.assertEqual(status.phase, "采集故障")
        self.assertFalse(status.values)
        self.assertIn("驱动关闭失败", status.error)
        self.live_log.exception.assert_called_once()
        self.factory.assert_called_once()