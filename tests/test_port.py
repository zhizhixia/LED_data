"""用独立编码的合成帧验证协议和串口分块读取，不访问设备。"""

import struct
import threading
import unittest
from unittest.mock import Mock, patch

from port import SerialPortManager


HEADER = bytes.fromhex("05 10 00 00 00 70 E0")


def reference_crc(data):
    """按位计算校验码，独立于生产查表实现。"""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return crc.to_bytes(2, "little")


def make_frame(marker):
    """逐字段编码，覆盖负数、四舍五入和有符号整数边界。"""
    floats = [float(marker), -12.34567] + [i / 8 for i in range(2, 46)]
    integers = [-32768, -1] + list(range(17)) + [32767]
    body = HEADER + b"".join(struct.pack(">f", v) for v in floats)
    body += b"".join(v.to_bytes(2, "big", signed=True) for v in integers)
    return body + reference_crc(body), [float(marker), -12.3457, *floats[2:], *integers]


A, FIRST = make_frame(1)
B, SECOND = make_frame(2)
BAD = A[:-1] + bytes([A[-1] ^ 1])


class FrameTests(unittest.TestCase):
    """验证对齐、解析以及历史手工入口。"""

    def setUp(self):
        """只创建解析器。"""
        self.port = SerialPortManager()

    def test_crc_layout_and_signed_fields(self):
        """核对独立校验向量、两种字节序和字段边界。"""
        self.assertEqual(self.port._crc16(b"123456789"), b"\x37\x4b")
        self.assertEqual(len(A), 233)
        self.assertEqual(self.port._crc16(A[:-2]), A[-2:])
        values = self.port._try_read_frame(A, 70)
        self.assertEqual(values, FIRST)
        self.assertIsInstance(values[45], float)
        self.assertIsInstance(values[46], int)

    def test_latest_in_batch(self):
        """同一批仅返回最后的有效帧。"""
        self.assertEqual(self.port._try_read_frame(A + B, 70), SECOND)

    def test_invalid_then_valid(self):
        """坏 CRC 和噪声不遮蔽后续好帧。"""
        self.assertEqual(self.port._try_read_frame(b"noise" + BAD + B, 70), SECOND)

    def test_split_frame(self):
        """先到半帧，后到剩余数据。"""
        self.assertIsNone(self.port._try_read_frame(A[:80], 70))
        self.assertEqual(self.port._try_read_frame(A[80:], 70), FIRST)

    def test_all_splits_and_trailing_noise(self):
        """遍历所有切分点，包括跨块帧头和末尾单个 CRC 字节。"""
        for cut in range(1, len(B)):
            with self.subTest(cut=cut):
                first = self.port._try_read_frame(A + b"junk" + B[:cut], 1)
                self.assertEqual(first, FIRST)
                self.assertEqual(self.port._try_read_frame(B[cut:], 1), SECOND)
        self.assertEqual(self.port.frame_count, 2 * (len(B) - 1))

    def test_false_header_and_incomplete_suffix(self):
        """伪头内重同步，坏尾帧不覆盖有效结果，同批只解包一次。"""
        parse = self.port._parse_hex_to_float
        with patch.object(self.port, "_parse_hex_to_float", wraps=parse) as unpack:
            with self.assertLogs("led.port", level="WARNING") as logs:
                data = HEADER + A + BAD + B + BAD + A[:30]
                self.assertEqual(self.port._try_read_frame(data, 70), SECOND)
                self.assertIsNone(self.port._try_read_frame(BAD, 70))
            unpack.assert_called_once_with(B, 70)
            self.assertEqual(self.port.frame_count, 2)
            self.assertEqual(self.port.crc_errors, 5)
            self.assertEqual(len(logs.records), 1)

    def test_bounded_buffer_and_disconnect(self):
        """大量噪声后只留可用尾部，断线前后的数据不能拼接。"""
        for chunk in [b"x" * 100000 + HEADER[:5], A[:220], b"x" * 100000 + A[:60]]:
            self.assertIsNone(self.port._try_read_frame(chunk, 70))
            self.assertLess(len(self.port._tail), 233)
        self.port.disconnect()
        self.assertIsNone(self.port._try_read_frame(A[60:], 70))
        self.assertEqual(self.port._try_read_frame(B, 70), SECOND)

    def test_manual_short_input(self):
        """短输入只解析完整浮点字段，缺失的整数补零。"""
        parse = self.port._parse_hex_to_float
        self.assertIsNone(parse(A[:6], 70))
        self.assertEqual(parse(A[:7], 1), [0] * 20)
        self.assertEqual(parse(A[:14], 1), [1.0] + [0] * 20)
        self.assertEqual(parse(A[:192], 4), FIRST[:46] + [0] * 20)
        self.assertEqual(parse(A[:194], 4), FIRST[:47] + [0] * 19)
        self.assertEqual(parse(BAD, 1), FIRST)
        self.assertEqual(parse(A[:231], 0), FIRST)


class SerialTests(unittest.TestCase):
    """用可控的内存串口验证阻塞、超时、取消和重连。"""

    def setUp(self):
        """替换串口构造函数，不接触任何设备。"""
        self.conn = Mock(is_open=True, timeout=2.0, in_waiting=0)
        factory = patch("port.serial.Serial", return_value=self.conn)
        self.factory = factory.start()
        self.addCleanup(factory.stop)
        self.port = SerialPortManager()
        self.assertTrue(self.port.connect())

    def test_one_shot_and_blocking_share_tail(self):
        """非阻塞和阻塞入口复用半帧，阻塞只等够剩余字节。"""
        self.assertIsNone(self.port.read_data())
        self.conn.read.assert_not_called()
        self.conn.in_waiting = 100
        self.conn.read.return_value = A[:100]
        self.assertIsNone(self.port.read_data())
        self.conn.in_waiting = 0
        self.conn.read.return_value = A[100:]
        self.assertEqual(self.port.read_frame_blocking(), FIRST)
        self.conn.read.assert_called_with(133)
        self.conn.write.assert_not_called()

    def test_drain_after_wait(self):
        """等到第一帧后再合并已经到达的下一帧。"""
        def read(size):
            """第一次读取期间追加一帧。"""
            self.assertEqual(size, 233)
            if not self.conn.in_waiting:
                self.conn.in_waiting = 233
                return A
            return B

        self.conn.read.side_effect = read
        self.assertEqual(self.port.read_frame_blocking(), SECOND)
        self.assertEqual(self.port.frame_count, 2)

    def test_read_is_bounded(self):
        """驱动报告巨大积压时单次申请仍有上限。"""
        self.conn.in_waiting = 10 ** 9
        self.conn.read.return_value = A + B
        self.assertEqual(self.port.read_data(), SECOND)
        self.assertLessEqual(self.conn.read.call_args.args[0], 65536)

    def test_continuous_noise_obeys_deadline(self):
        """即使不断收到噪声，也按单调时钟超时。"""
        self.conn.in_waiting = 4
        self.conn.read.return_value = b"junk"
        with patch("port.time.monotonic", side_effect=[5.0, 5.0, 5.1, 5.25]):
            with self.assertLogs("led.port", level="WARNING") as logs:
                self.assertIsNone(self.port.read_frame_blocking(timeout_seconds=0.25))
        self.assertIn("0.25", logs.output[0])
        self.assertEqual(self.conn.read.call_count, 2)

    def test_idle_wait_and_stop(self):
        """空闲不做短轮询，短预算限制阻塞时间，停止后不再读。"""
        stop = threading.Event()

        def read(size):
            """模拟停止唤醒阻塞读取。"""
            self.assertEqual(size, 233)
            self.assertLessEqual(self.conn.timeout, 0.5)
            stop.set()
            return b""

        self.conn.read.side_effect = read
        self.assertIsNone(self.port.read_frame_blocking(timeout_seconds=0.5, stop_event=stop))
        self.assertIsNone(self.port.read_frame_blocking(stop_event=stop))
        self.conn.read.assert_called_once()
        self.port.cancel_read()
        self.conn.cancel_read.assert_called_once()
        self.assertFalse(self.port.reconnect(stop))
        self.conn.close.assert_called_once()
        self.factory.assert_called_once()

    def test_early_empty_return_does_not_spin(self):
        """驱动提前返回空字节时用可中断等待补齐本次预算。"""
        self.conn.read.return_value = b""
        stop = Mock()
        stop.is_set.return_value = False
        with patch("port.time.monotonic", side_effect=[0.0, 0.0, 0.25, 1.0]):
            self.assertIsNone(self.port.read_frame_blocking(timeout_seconds=1, stop_event=stop))
        self.conn.read.assert_called_once()
        stop.wait.assert_called_once_with(0.75)

    def test_io_error_and_reopen(self):
        """失败原因可见，重开后不带入旧半帧。"""
        self.port._try_read_frame(A[:100], 70)
        self.conn.read.side_effect = OSError("设备已拔出")
        with self.assertLogs("led.port", level="ERROR") as logs:
            self.assertIsNone(self.port.read_frame_blocking())
        self.assertFalse(self.port.is_connected)
        self.assertIn("设备已拔出", logs.output[0])
        stop = Mock()
        stop.wait.return_value = False
        self.assertTrue(self.port.reconnect(stop))
        self.conn.close.assert_called_once()
        self.assertIsNone(self.port._try_read_frame(A[100:], 70))
        self.assertEqual(self.port._try_read_frame(B, 70), SECOND)
