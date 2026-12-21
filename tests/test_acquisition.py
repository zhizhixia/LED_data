"""在真实的 Python 线程之间用内存替身控制每个时序。"""

import queue
import threading
import unittest
from unittest.mock import Mock

from acquisition import Acquisition


class SessionTests(unittest.TestCase):
    """验证通知、最新值、限次重试和启停边界。"""

    def setUp(self):
        """用队列代替串口，事件和队列仅用于确定测试顺序。"""
        self.incoming = queue.Queue()
        self.written = queue.Queue()
        self.port = Mock(is_connected=True, frame_count=0, crc_errors=0, last_error="")
        self.port.connect.return_value = True
        self.port.reconnect.return_value = True
        self.port.read_frame_blocking.side_effect = self.read
        self.port.cancel_read.side_effect = lambda: self.incoming.put(None)
        self.writer = Mock(stop_event=threading.Event(), status="未连接", last_error="写入被拒绝")
        self.writer.write_data_to_column_b.side_effect = self.write
        self.writer.initialize.return_value = True
        self.session = Acquisition(self.port, self.writer)
        self.worker = threading.Thread(target=self.session.run)
        self.addCleanup(self.shutdown)

    def read(self, stop_event):
        """按指令发布有效值、无数据或抛出异常。"""
        item = self.incoming.get(timeout=3)
        if isinstance(item, Exception):
            raise item
        if item is None:
            return None
        if callable(item):
            item()
            return self.read(stop_event)
        self.port.frame_count += 1
        return [item] * 66

    def write(self, values):
        """记录写入的一整列。"""
        self.written.put(values)
        return True

    def shutdown(self):
        """即使断言失败也停止测试线程。"""
        self.session.stop()
        if self.worker.ident is not None:
            self.worker.join(3)
            self.assertFalse(self.worker.is_alive())

    def finish(self):
        """等待任务自行结束并核对资源收尾。"""
        self.worker.join(3)
        self.assertFalse(self.worker.is_alive())
        self.port.disconnect.assert_called_once()
        self.writer.cleanup.assert_called_once()
        return self.session.snapshot()

    def test_row_limit_only_applies_to_output(self):
        """命令行限制写表时保留整帧快照，不能覆盖上限以后的单元格。"""
        self.session = Acquisition(self.port, self.writer, row_limit=2)
        self.worker = threading.Thread(target=self.session.run)
        self.worker.start()
        self.incoming.put(7)
        self.assertEqual(self.written.get(timeout=2), (7, 7))
        self.session.stop()
        self.assertEqual(self.finish().values, (7,) * 66)

    def test_latest_during_slow_write(self):
        """写第一帧时到达另外 49 帧，下一次只取第 50 帧。"""
        release = threading.Event()
        drained = threading.Event()
        self.addCleanup(release.set)

        def delayed(values):
            """在第一次写表中阻塞，保证生产者能覆盖旧值。"""
            self.write(values)
            if values[0] == 1 and not release.wait(3):
                raise RuntimeError("测试等待写表超时")
            return True

        self.writer.write_data_to_column_b.side_effect = delayed
        self.worker.start()
        self.incoming.put(1)
        self.assertEqual(self.written.get(timeout=2), (1,) * 66)
        for n in range(2, 51):
            self.incoming.put(n)
        self.incoming.put(drained.set)
        self.assertTrue(drained.wait(2))
        self.port.crc_errors = 7
        snap = self.session.snapshot()
        self.assertEqual((snap.frames, snap.crc_errors, snap.values[0]), (50, 7, 50))
        self.assertTrue(snap.received)
        release.set()
        self.assertEqual(self.written.get(timeout=2), (50,) * 66)
        self.session.stop()
        status = self.finish()
        self.assertEqual(status.phase, "已停止")
        self.assertEqual(status.writes, 2)
        self.assertTrue(status.written)
        self.assertTrue(self.written.empty())

    def test_write_failures_reset_then_stop(self):
        """成功清零，两次失败、成功、三次失败后才退出。"""
        results = iter([False, False, True, False, False, False])

        def send_next(values):
            """写入开始后才释放下一帧，从而不触发合并。"""
            result = next(results)
            if values[0] < 6:
                self.incoming.put(values[0] + 1)
            return result

        self.writer.write_data_to_column_b.side_effect = send_next
        self.incoming.put(1)
        self.worker.start()
        status = self.finish()
        self.assertEqual(self.writer.write_data_to_column_b.call_count, 6)
        self.assertEqual(status.writes, 1)
        self.assertEqual(status.phase, "故障")
        self.assertIn("连续写入失败 3 次", status.error)
        self.assertIn("写入被拒绝", status.error)

    def test_reconnect_and_reset_only_on_frame(self):
        """异常与超时均重连，打开成功但仍无数据不能无限重试。"""
        for item in [OSError("移除设备"), None, 8]:
            self.incoming.put(item)
        self.worker.start()
        self.assertEqual(self.written.get(timeout=2), (8,) * 66)
        self.assertEqual(self.port.reconnect.call_count, 2)
        for _ in range(6):
            self.incoming.put(None)
        status = self.finish()
        self.assertEqual(self.port.reconnect.call_count, 7)
        self.assertIn("重连 5 次", status.error)
        self.assertEqual(status.phase, "故障")

    def test_failed_reopen_has_limit(self):
        """打开新连接失败时也遵守五次上限，保留驱动错误。"""
        def offline(stop_event):
            """模拟无法重新打开串口。"""
            self.port.is_connected = False
            self.port.last_error = "拒绝访问"
            return False

        self.port.reconnect.side_effect = offline
        self.incoming.put(OSError("串口断开"))
        self.worker.start()
        status = self.finish()
        self.assertEqual(self.port.reconnect.call_count, 5)
        self.assertEqual(self.port.read_frame_blocking.call_count, 1)
        self.assertIn("拒绝访问", status.error)

    def test_reader_error_wakes_consumer(self):
        """读线程异常不能留下一个显示正在采集的空循环。"""
        self.worker.start()
        self.incoming.put(RuntimeError("解码出错"))
        status = self.finish()
        self.assertEqual(status.phase, "故障")
        self.assertIn("解码出错", status.error)
        self.writer.write_data_to_column_b.assert_not_called()

    def test_writer_error_stops_reader(self):
        """写表线程失败唤醒阻塞的读线程并回收。"""
        self.writer.write_data_to_column_b.side_effect = RuntimeError("写入异常")
        self.incoming.put(5)
        self.worker.start()
        self.assertIn("写入异常", self.finish().error)
        self.port.cancel_read.assert_called_once()

    def test_initial_port_failure(self):
        """初次串口无法打开时不初始化 Office。"""
        self.port.connect.return_value = False
        self.port.last_error = "端口占用"
        self.worker.start()
        self.assertEqual(self.finish().error, "端口占用")
        self.writer.initialize.assert_not_called()

    def test_initial_office_failure(self):
        """工作簿初始化失败也安全结束正在读取的线程。"""
        self.writer.initialize.return_value = False
        self.writer.last_error = "找不到工作簿"
        self.worker.start()
        self.assertEqual(self.finish().error, "找不到工作簿")
        self.writer.write_data_to_column_b.assert_not_called()

    def test_stop_before_start_and_no_reuse(self):
        """启动前已关闭时不打开资源，同一任务不能重新进入。"""
        self.session.stop()
        self.worker.start()
        self.assertEqual(self.finish().phase, "已停止")
        self.port.connect.assert_not_called()
        self.writer.initialize.assert_not_called()
        with self.assertRaises(RuntimeError):
            self.session.run()

    def test_stop_during_connect(self):
        """连接尚未完成时重复停止，不再进入表格初始化。"""
        entered = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)

        def slow_connect():
            """由测试明确放行连接返回。"""
            entered.set()
            return release.wait(3)

        self.port.connect.side_effect = slow_connect
        self.worker.start()
        self.assertTrue(entered.wait(2))
        self.session.stop()
        self.session.stop()
        release.set()
        self.assertEqual(self.finish().phase, "已停止")
        self.writer.initialize.assert_not_called()

    def test_cleanup_failure_remains_visible(self):
        """保存失败不能显示普通的已停止。"""
        self.writer.cleanup.return_value = False
        self.writer.last_error = "保存错误"
        self.worker.start()
        self.incoming.put(4)
        self.written.get(timeout=2)
        self.session.stop()
        status = self.finish()
        self.assertEqual(status.phase, "故障")
        self.assertIn("保存错误", status.error)
