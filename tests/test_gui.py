"""窗口控件全部用替身，只测试启动、回调和跨线程交接。"""

import contextlib
from pathlib import Path
import threading
import unittest
from unittest.mock import Mock, patch

import led_gui
from led_gui import LedApp, elapsed, value_text
from led_settings import Settings
from test_port import A, B, BAD, SECOND
from test_writer import make_office


class Variable:
    """不创建 Tcl 解释器的文本变量。"""

    def __init__(self, parent, value):
        """保存初值。"""
        self.value = value

    def get(self):
        """读取表单值。"""
        return self.value

    def set(self, value):
        """模拟修改表单。"""
        self.value = value


class SerialStub:
    """先返回一整批合成帧，然后等取消读取。"""

    def __init__(self, **kwargs):
        """每轮都模拟两个有效帧和一个坏帧。"""
        self.data = A + BAD + B
        self.cancelled = threading.Event()
        self.is_open = True
        self.timeout = kwargs["timeout"]

    @property
    def in_waiting(self):
        """返回模拟的缓冲区长度。"""
        return len(self.data)

    def read(self, count):
        """首次读取之后等待收尾信号。"""
        if not self.data and not self.cancelled.wait(3):
            raise OSError("测试等待取消超时")
        raw, self.data = self.data[:count], self.data[count:]
        return raw

    def cancel_read(self):
        """唤醒阻塞中的测试线程。"""
        self.cancelled.set()

    def close(self):
        """标记端口已关闭。"""
        self.is_open = False


class WindowTests(unittest.TestCase):
    """构造完整的界面对象，但控件、系统对话框和外部资源全部隔离。"""

    def setUp(self):
        """拦截所有构造入口，测试期间不创建真实 Tk 窗口。"""
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.real_tk = stack.enter_context(patch("led_gui.tk.Tk", side_effect=AssertionError("禁止真实窗口")))
        for module, widgets in (
            (led_gui.tk, ("Frame", "Label", "Canvas", "Text")),
            (led_gui.ttk, ("Style", "Frame", "Notebook", "Scrollbar", "Button", "Combobox",
                           "Entry", "Treeview", "Separator")),
        ):
            for widget in widgets:
                stack.enter_context(patch.object(module, widget, side_effect=lambda *a, **kw: Mock()))
        stack.enter_context(patch("led_gui.tk.StringVar", Variable))
        stack.enter_context(patch("led_gui.messagebox"))
        self.device = stack.enter_context(patch("port.serial.Serial", side_effect=SerialStub))
        self.ports = stack.enter_context(patch("port.SerialPortManager.list_available_ports"))
        self.office = stack.enter_context(patch("wps_excel_writer._office_modules"))
        self.settings = Settings(file_path="C:/合成 测试.xls")
        stack.enter_context(patch("led_gui.Settings.load", return_value=self.settings))
        self.check = stack.enter_context(patch("led_settings.check_workbook"))
        self.root = Mock()
        self.root.winfo_fpixels.return_value = 120
        self.root.winfo_screenwidth.return_value = 1366
        self.root.winfo_screenheight.return_value = 768
        handler = Mock()
        handler.drain.return_value = []
        self.app = LedApp(self.root, Path("未访问"), handler)
        self.app.tabs.index.return_value = 0
        self.addCleanup(self.stop_threads)

    def stop_threads(self):
        """测试结束前收回可能仍在运行的工作线程。"""
        self.app._stop()
        for worker in (self.app.worker, self.app.scanner):
            if worker is not None:
                worker.join(3)
                self.assertFalse(worker.is_alive())

    def test_idle_and_refresh_only_on_request(self):
        """启动和空闲刷新状态不接触硬件或文件，手动枚举保留输入。"""
        self.app._poll()
        self.real_tk.assert_not_called()
        self.device.assert_not_called()
        self.ports.assert_not_called()
        self.office.assert_not_called()
        self.check.assert_not_called()
        self.assertEqual(self.app.status.phase, "待机")
        self.ports.return_value = [{"device": "COM7"}, {"device": "COM8"}]
        self.app._refresh()
        self.app._refresh()
        self.app.scanner.join(2)
        self.app._poll()
        self.ports.assert_called_once()
        self.app.port_box.configure.assert_any_call(values=["COM7", "COM8"])
        self.assertEqual(self.app.fields["port"].get(), self.settings.port)
        self.device.assert_not_called()

    def test_offline_preview_and_stale_values(self):
        """演示、错误输入、退回采集页均不会触发表格或留用旧结果。"""
        self.app.tabs.index.return_value = 1
        self.app._tab_changed(None)
        self.app._start()
        self.app.hex_input.get.return_value = led_gui.demo_hex()
        self.app._demo()
        self.assertEqual(len(self.app.last_values), 66)
        self.app.table.set.assert_any_call("0", "value", "-9.0000")
        self.app.hex_input.get.return_value = BAD.hex()
        self.app._preview()
        self.assertEqual(self.app.last_values, ())
        self.app.hex_input.get.return_value = A.hex()
        self.app._preview()
        self.app.tabs.index.return_value = 0
        self.app._tab_changed(None)
        self.assertEqual(self.app.last_values, ())
        self.assertEqual(self.app.status.frames, 0)
        self.device.assert_not_called()
        self.office.assert_not_called()
        self.check.assert_not_called()

    def test_start_stop_repeated_with_real_pipeline(self):
        """从界面按钮走完整采集逻辑，反复启停不复用上一轮状态。"""
        com = Mock()
        dispatch = Mock()
        process = Mock()
        process.EnumProcesses.return_value = []
        process.GetWindowThreadProcessId.return_value = (7, 12)
        self.office.return_value = (com, dispatch, process)
        original = led_gui.WPSExcelManager.write_data_to_column_b
        wrote = threading.Event()
        owners = []

        def write(writer, values):
            """记录真实写表路径的线程与完成信号。"""
            result = original(writer, values)
            owners.append(threading.get_ident())
            wrote.set()
            return result

        with patch.object(led_gui.WPSExcelManager, "write_data_to_column_b", write):
            for cycle in range(3):
                app, book, cells = make_office()
                dispatch.return_value = app
                wrote.clear()
                self.app._start()
                worker = self.app.worker
                self.assertEqual(self.app.last_values, ())
                self.assertEqual(self.app.status.frames, 0)
                self.app._start()
                self.assertIs(self.app.worker, worker)
                self.assertTrue(wrote.wait(2))
                self.assertEqual(owners[-1], worker.ident)
                self.assertNotEqual(owners[-1], threading.get_ident())
                self.app._poll()
                self.assertEqual(self.app.last_values, tuple(SECOND))
                self.app._stop()
                self.app._stop()
                worker.join(3)
                self.app._start()
                self.assertIs(self.app.worker, worker)
                self.app._poll()
                self.assertFalse(self.app.busy)
                self.assertEqual(self.app.status.phase, "已停止")
                self.assertEqual((self.app.status.frames, self.app.status.crc_errors), (2, 1))
                self.assertEqual(self.app.status.writes, 1)
                self.assertEqual(self.device.call_count, cycle + 1)
                self.assertEqual(cells.columns, [tuple((v,) for v in SECOND)])
                book.Save.assert_called_once()
                self.assertEqual(com.CoUninitialize.call_count, cycle + 1)

    def test_close_while_starting(self):
        """连接未完成时重复关窗，收尾结束前保持主线程可响应。"""
        waiting = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)

        def connect(**kwargs):
            """按测试时序放行连接。"""
            waiting.set()
            release.wait(3)
            return SerialStub(**kwargs)

        self.device.side_effect = connect
        self.app._start()
        self.assertTrue(waiting.wait(2))
        self.app._close()
        self.app._close()
        self.app._poll()
        self.root.destroy.assert_not_called()
        self.app._start()
        release.set()
        self.app.worker.join(3)
        self.app._poll()
        self.root.destroy.assert_called_once()
        self.device.assert_called_once()
        self.office.assert_not_called()

    def test_dead_worker_visible(self):
        """线程未写结束时间而意外终止时，界面必须报告故障。"""
        self.app.session = Mock()
        self.app.session.snapshot.return_value = led_gui.Status(phase="采集中")
        self.app.worker = Mock()
        self.app.worker.is_alive.return_value = False
        self.app._poll()
        self.assertEqual(self.app.status.phase, "故障")
        self.assertIn("意外结束", self.app.status.error)

    def test_invalid_start(self):
        """非法输入不创建后台任务。"""
        self.app.fields["baud_rate"].set("bad")
        self.app._start()
        led_gui.messagebox.showwarning.assert_called_once()
        self.assertIsNone(self.app.worker)
        self.device.assert_not_called()

    def test_display_format(self):
        """长时间运行和两类字段的显示格式。"""
        self.assertEqual(elapsed(90061.4), "25:01:01")
        self.assertEqual(value_text(-32768), "-32768")
        self.assertEqual(value_text(1.25), "1.2500")
