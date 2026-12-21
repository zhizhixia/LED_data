"""验证同线程 COM 生命周期、写入范围和所有权保护，全程使用替身。"""

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from wps_excel_writer import WPSExcelManager


class RangeStub:
    """记录每一次批量赋值，可模拟工作表写入失败。"""

    def __init__(self):
        """准备写入记录。"""
        self.columns = []
        self.error = None

    @property
    def Value(self):
        """禁止先读后改，以免触碰不相关单元格。"""
        raise AssertionError("不应读取原单元格")

    @Value.setter
    def Value(self, column):
        """捕获赋值次数和二维结构。"""
        self.columns.append(column)
        if self.error:
            raise self.error


def make_office(pid=12, visible=False, other_books=0):
    """构造记录打开、保存、关闭操作的应用和工作簿。"""
    app = Mock(Hwnd=pid, Visible=visible)
    books = app.Workbooks
    books.Count = other_books
    books.Item.return_value = SimpleNamespace(Name="其他.xls")
    book = Mock(ReadOnly=False)
    cells = RangeStub()
    book.Worksheets.return_value.Range.return_value = cells

    def open_book(*args):
        """模拟工作簿集合增加。"""
        books.Count += 1
        return book

    def close_book(**kwargs):
        """模拟工作簿集合减少。"""
        books.Count -= 1

    books.Open.side_effect = open_book
    book.Close.side_effect = close_book
    return app, book, cells


class OfficeTests(unittest.TestCase):
    """COM 模块入口在每个测试中均被替换。"""

    def setUp(self):
        """建立假 COM 和假进程归属。"""
        self.app, self.book, self.cells = make_office()
        self.com = Mock()
        self.dispatch = Mock(return_value=self.app)
        self.process = Mock()
        self.process.EnumProcesses.return_value = [2, 8]
        self.process.GetWindowThreadProcessId.side_effect = lambda hwnd: (8, hwnd)
        modules = patch("wps_excel_writer._office_modules",
                        return_value=(self.com, self.dispatch, self.process))
        modules.start()
        self.addCleanup(modules.stop)
        self.writer = WPSExcelManager("示例.xls", "data")
        self.addCleanup(self.writer.cleanup)
        self.wait = patch.object(self.writer.stop_event, "wait", return_value=False)
        self.wait.start()
        self.addCleanup(self.wait.stop)

    def test_single_assignment_and_cleanup_once(self):
        """B1:B66 一次赋值，收尾只保存一次，调用顺序固定。"""
        order = Mock()
        order.attach_mock(self.com.CoInitialize, "initialize")
        order.attach_mock(self.dispatch, "dispatch")
        order.attach_mock(self.book.Save, "save")
        order.attach_mock(self.book.Close, "close")
        order.attach_mock(self.app.Quit, "quit")
        order.attach_mock(self.com.CoUninitialize, "release")
        self.assertTrue(self.writer.initialize())
        self.app.Workbooks.Open.assert_called_once_with("示例.xls")
        self.book.Worksheets.assert_called_once_with("data")
        self.assertTrue(self.writer.write_data_to_column_b(range(66)))
        self.book.Worksheets.return_value.Range.assert_called_once_with("B1:B66")
        self.assertEqual(self.cells.columns, [tuple((i,) for i in range(66))])
        self.book.Save.assert_not_called()
        self.assertTrue(self.writer.cleanup())
        self.assertTrue(self.writer.cleanup())
        self.assertEqual(order.mock_calls, [
            call.initialize(), call.dispatch("Ket.Application"),
            call.save(), call.close(SaveChanges=False), call.quit(), call.release(),
        ])
        self.assertIsNone(self.writer.worksheet)
        self.assertIsNone(self.writer.workbook)
        self.assertIsNone(self.writer.wps_app)

    def test_short_manual_and_oversize(self):
        """手工短输入按现有行数写，拒绝越过 B66。"""
        self.assertTrue(self.writer.initialize())
        self.assertTrue(self.writer.write_data_to_column_b([4.2, -7]))
        self.assertFalse(self.writer.write_data_to_column_b(range(70)))
        self.assertFalse(self.writer.write_data_to_column_b([]))
        self.book.Worksheets.return_value.Range.assert_called_once_with("B1:B2")
        self.assertEqual(self.cells.columns, [((4.2,), (-7,))])

    def test_fallback_order_partial_cleanup_and_failure(self):
        """一个实例失败即清理，所有候选失败时调用方无需补清理。"""
        self.book.Worksheets.side_effect = OSError("没有指定工作表")
        self.dispatch.side_effect = [self.app, OSError("未安装"), OSError("失败"), OSError("无服务")]
        with self.assertLogs("led.office", level="WARNING") as logs:
            self.assertFalse(self.writer.initialize())
        self.assertIn("没有指定工作表", "\n".join(logs.output))
        self.assertEqual(self.dispatch.call_args_list, [
            call("Ket.Application"), call("ET.Application"),
            call("Excel.Application"), call("Kwps.Application"),
        ])
        self.book.Save.assert_not_called()
        self.book.Close.assert_called_once_with(SaveChanges=False)
        self.app.Quit.assert_called_once()
        self.com.CoUninitialize.assert_called_once()
        self.writer.cleanup()
        self.com.CoUninitialize.assert_called_once()

    def test_com_init_error_does_not_uninitialize(self):
        """COM 初始化自身失败不做失配的释放。"""
        self.com.CoInitialize.side_effect = OSError("初始化异常")
        self.assertFalse(self.writer.initialize())
        self.dispatch.assert_not_called()
        self.com.CoUninitialize.assert_not_called()
        self.assertIn("初始化异常", self.writer.last_error)

    def test_reconnect_uses_cooldown_and_retry_budget(self):
        """首次重连不保存旧簿，冷却中复用新连接，单次写入至多三次。"""
        app, book, cells = make_office(13)
        self.dispatch.side_effect = [self.app, app]
        self.cells.error = OSError("窗口失效")
        cells.error = OSError("单元格受保护")
        self.assertTrue(self.writer.initialize())
        with patch("wps_excel_writer.time.monotonic", return_value=1.0):
            self.assertFalse(self.writer.write_data_to_column_b(range(66)))
            self.assertEqual(len(self.cells.columns), 1)
            self.assertEqual(len(cells.columns), 2)
            self.assertFalse(self.writer._reconnect())
        self.assertEqual(self.dispatch.call_count, 2)
        self.book.Save.assert_not_called()
        self.book.Close.assert_called_once_with(SaveChanges=False)
        cells.error = None
        self.assertTrue(self.writer.write_data_to_column_b(range(66)))
        self.assertTrue(self.writer.cleanup())
        book.Save.assert_called_once()
        self.com.CoInitialize.assert_called_once()
        self.com.CoUninitialize.assert_called_once()

    def test_no_quit_for_preexisting_or_shared_app(self):
        """旧进程、可见应用、带其他簿或归属不明的应用均不退出。"""
        for pid, visible, count in [(2, False, 0), (9, True, 0), (10, False, 1), (0, False, 0)]:
            with self.subTest(pid=pid):
                app, book, cells = make_office(pid, visible, count)
                self.dispatch.return_value = app
                self.assertTrue(self.writer.initialize())
                self.assertTrue(self.writer.cleanup())
                book.Close.assert_called_once()
                app.Quit.assert_not_called()

    def test_uncertain_process_ownership(self):
        """无法获得进程清单时只关目标簿，不改现有提示设置或退出应用。"""
        self.process.EnumProcesses.side_effect = OSError("无法核实进程")
        self.app.DisplayAlerts = True
        with self.assertLogs("led.office", level="WARNING") as logs:
            self.assertTrue(self.writer.initialize())
        self.assertIn("无法核实进程", logs.output[0])
        self.assertTrue(self.app.DisplayAlerts)
        self.assertTrue(self.writer.cleanup())
        self.book.Close.assert_called_once()
        self.app.Quit.assert_not_called()

    def test_ambiguous_open_does_not_close(self):
        """打开返回但集合未增加时不将返回对象当作自有工作簿。"""
        self.app.Workbooks.Open.side_effect = None
        self.app.Workbooks.Open.return_value = self.book
        self.dispatch.side_effect = [self.app, OSError("无"), OSError("无"), OSError("无")]
        with self.assertLogs("led.office", level="WARNING") as logs:
            self.assertFalse(self.writer.initialize())
        self.assertIn("归属", logs.output[0])
        self.book.Save.assert_not_called()
        self.book.Close.assert_not_called()
        self.app.Quit.assert_not_called()
        self.com.CoUninitialize.assert_called_once()

    def test_cancel_between_attempts(self):
        """写入重试的等待可被停止打断，不再重开实例。"""
        self.app.DisplayAlerts = True
        self.assertTrue(self.writer.initialize())
        self.assertTrue(self.app.DisplayAlerts)
        self.cells.error = OSError("暂时不可写")
        self.writer.stop_event.wait.return_value = True
        self.assertFalse(self.writer.write_data_to_column_b(range(66)))
        self.assertEqual(len(self.cells.columns), 1)
        self.dispatch.assert_called_once()
        self.assertTrue(self.writer.cleanup())
        self.book.Save.assert_called_once()

    def test_initialize_guard(self):
        """未初始化不能直接触发重连，重复初始化不增加 COM 引用。"""
        self.assertFalse(self.writer.write_data_to_column_b(range(66)))
        self.dispatch.assert_not_called()
        self.assertTrue(self.writer.initialize())
        self.assertFalse(self.writer.initialize())
        self.assertTrue(self.writer.cleanup())
        self.com.CoInitialize.assert_called_once()
        self.com.CoUninitialize.assert_called_once()

    def test_new_user_workbook_prevents_quit(self):
        """采集期间用户另开工作簿也不能退出应用。"""
        self.assertTrue(self.writer.initialize())
        self.app.Workbooks.Count += 1
        self.assertTrue(self.writer.cleanup())
        self.book.Close.assert_called_once()
        self.app.Quit.assert_not_called()
        self.assertEqual(self.app.Workbooks.Count, 1)

    def test_existing_target_untouched(self):
        """同名工作簿已经打开时不写、不保存、不关闭。"""
        self.app.Workbooks.Count = 1
        self.app.Workbooks.Item.return_value.Name = "示例.XLS"
        self.assertFalse(self.writer.initialize())
        self.app.Workbooks.Open.assert_not_called()
        self.book.Save.assert_not_called()
        self.book.Close.assert_not_called()
        self.app.Quit.assert_not_called()

    def test_read_only_fallback(self):
        """只读目标不能带着错误状态继续采集。"""
        self.book.ReadOnly = True
        app, book, cells = make_office(18)
        self.dispatch.side_effect = [self.app, app]
        self.assertTrue(self.writer.initialize())
        self.book.Save.assert_not_called()
        self.book.Close.assert_called_once_with(SaveChanges=False)
        self.assertIs(self.writer.workbook, book)

    def test_failed_save_preserves_window_and_releases_com(self):
        """保存失败时保留可人工恢复的窗口。"""
        self.book.Save.side_effect = OSError("磁盘空间不足")
        self.assertTrue(self.writer.initialize())
        with self.assertLogs("led.office", level="ERROR") as logs:
            self.assertFalse(self.writer.cleanup())
        self.assertIn("磁盘空间不足", logs.output[0])
        self.book.Close.assert_not_called()
        self.app.Quit.assert_not_called()
        self.com.CoUninitialize.assert_called_once()

    def test_close_and_uninitialize_failures_are_reported(self):
        """关闭失败不阻止释放 COM，两项失败均可追溯。"""
        self.book.Close.side_effect = OSError("关闭异常")
        self.com.CoUninitialize.side_effect = OSError("释放异常")
        self.assertTrue(self.writer.initialize())
        with self.assertLogs("led.office", level="ERROR") as logs:
            self.assertFalse(self.writer.cleanup())
        self.assertIn("关闭异常", logs.output[0])
        self.assertIn("释放异常", logs.output[1])
        self.app.Quit.assert_not_called()

    def test_cleanup_runs_on_worker(self):
        """初始化、连接、写入和释放全部位于同一个后台线程。"""
        calls = []

        def record(*args, **kwargs):
            """记录当前线程。"""
            calls.append(threading.get_ident())

        self.com.CoInitialize.side_effect = record
        self.dispatch.side_effect = lambda name: (record(), self.app)[1]
        self.book.Worksheets.return_value.Range.side_effect = lambda name: (record(), self.cells)[1]
        self.book.Save.side_effect = record
        self.com.CoUninitialize.side_effect = record

        def execute():
            """模拟后台写表入口。"""
            self.writer.initialize()
            self.writer.write_data_to_column_b(range(66))
            self.writer.cleanup()

        thread = threading.Thread(target=execute)
        thread.start()
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(calls, [thread.ident] * 5)
        self.assertNotEqual(thread.ident, threading.get_ident())
