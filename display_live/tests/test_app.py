"""管理页只创建隐藏控件，输出窗和串口均显式替换。"""

from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
import gc
import logging
import threading
from tkinter import ttk
from tkinter.font import Font
import unittest
from unittest.mock import Mock, patch

from display_live.app import LiveApp
from display_live.panel import Panel
from display_live.receiver import Snapshot
from display_live.settings import LiveSettings, SerialSettings
from display_preview.model import METRICS, format_frame
from display_preview.render import LAYOUT, DisplayRenderer
from display_preview.settings import Settings
from display_preview.widgets import AMBER, RED, TEAL, PreviewRoot
from led_log import LOG_LINES
from test_receiver import Wire, FIRST, SECOND
from test_view import valid_state


class ManagementTests(unittest.TestCase):
    """管理窗口不显示、不请求焦点，配置不落盘。"""

    def setUp(self):
        """仅用隐藏管理页和受控替身，禁止接触桌面和串口。"""
        # 上一例的 Tk 回调可能形成引用环，必须在主线程回收。
        gc.collect()
        self.wire = Wire()
        self.open_port = self.enterContext(patch("port.serial.Serial", return_value=self.wire))
        self.scan = self.enterContext(patch("port.SerialPortManager.list_available_ports",
                                            side_effect=AssertionError("不得枚举")))
        self.window = Mock()
        self.create_window = self.enterContext(patch("display_live.app.tk.Toplevel",
                                                     return_value=self.window))
        self.picture = Mock(master=self.window)
        self.enterContext(patch("display_live.app.Picture", return_value=self.picture))
        self.root = PreviewRoot()
        self.root.withdraw()
        self.addCleanup(self.destroy_partial)
        for name in ("deiconify", "lift", "focus_force"):
            self.enterContext(patch.object(self.root, name))
        for name, value in (("winfo_screenwidth", 1366), ("winfo_screenheight", 768),
                            ("winfo_fpixels", 144)):
            self.enterContext(patch.object(self.root, name, return_value=value))
        self.clock = self.enterContext(patch("display_live.app.time"))
        self.clock.monotonic.return_value = 10.5
        wall = self.enterContext(patch("display_live.app.datetime"))
        self.local = datetime(2012, 8, 2, 12)
        wall.now.return_value = self.local
        self.load = self.enterContext(patch.object(LiveSettings, "load",
                                                   return_value=LiveSettings.defaults((1366, 768))))
        self.app = LiveApp(self.root, None)
        self.ui = self.app.panel
        self.root.update_idletasks()
        self.app._refresh()

    @classmethod
    def tearDownClass(cls):
        """后续串口线程启动前释放已销毁的 Tk 对象。"""
        gc.collect()

    def destroy_partial(self):
        """初始化失败时也清理隐藏窗口。"""
        if not hasattr(self, "app"):
            self.root.destroy()

    def tearDown(self):
        """无论测试断言是否成功，先结束替身线程，再撤销补丁。"""
        job = self.app.job
        if job is not None:
            job.stop()
            if isinstance(job, Mock):
                job.is_alive.return_value = False
            else:
                for worker in (job._reader, job._cancel):
                    if worker.ident is not None:
                        worker.join(2)
                self.assertFalse(job.is_alive())
        if not self.app.closing:
            self.app.close()
        if self.app.timer is not None:
            self.root.after_cancel(self.app.timer)
            self.app._poll()
        self.scan.assert_not_called()

    def test_idle_calibration_and_equal_tabs(self):
        """检查待机、等宽选区和校准边界，不打开实际输出。"""
        self.assertEqual(self.root.state(), "withdrawn")
        self.assertIsNone(self.app.output)
        self.assertIsNone(self.app.job)
        self.assertEqual(self.app.frame["I5"], "--")
        self.assertEqual(self.app.settings, Settings.defaults((1366, 768)))
        self.assertLessEqual(self.ui.page.winfo_reqwidth(), 1366)
        self.assertLessEqual(self.ui.page.winfo_reqheight(), self.ui.theme.available)
        sizes = {(b.winfo_width(), b.winfo_height()) for b in self.ui.tabs.values()}
        self.assertEqual(len(sizes), 1)
        self.assertGreater(next(iter(sizes))[0], 50)
        self.assertEqual(list(self.ui.tabs), list(LAYOUT.regions))
        for name in self.ui.tabs:
            self.app.select_region(name)
            self.assertEqual(self.app.region, name)
        self.assertGreater(self.ui.detail.photo.height(), 20)
        self.ui.fields["width"].set("99999")
        self.app.toggle_output()
        self.create_window.assert_not_called()
        self.assertIn("宽度", self.ui.status.cget("text"))
        self.ui.fields["scale"].set("90")
        self.ui.grid.set(True)
        self.app.fit(fill=True)
        self.assertEqual(self.app.settings, Settings(1366, 768, 0, 0, scale=90, grid=True))
        self.app.reset()
        self.ui.port.set("COM0")
        self.app.start()
        self.assertIn("串口", self.ui.status.cget("text"))
        self.open_port.assert_not_called()

    def test_serial_to_preview_and_buttons(self):
        """真实后台接收与画面连通，起停与重载没有第二个写入者。"""
        self.ui.port.set(" com41 ")
        self.ui.baud.set("9600")
        self.app.start()
        self.wire.waiting()
        self.app.start()
        self.open_port.assert_called_once()
        self.assertEqual(self.open_port.call_args.kwargs["port"], "COM41")
        self.app._refresh()
        self.assertEqual(self.ui.cadence.cget("fg"), AMBER)
        self.assertEqual(self.app.frame["I5"], "--")
        self.assertTrue(all(entry.instate(["disabled"]) for entry in self.ui.entries))
        self.app.reload()
        self.app.reset()
        self.assertEqual((self.ui.port.get(), self.ui.baud.get()), ("COM41", "9600"))
        with patch.object(LiveSettings, "save", autospec=True) as save:
            self.app.save()
            self.assertEqual(save.call_args.args[0].serial, SerialSettings("COM41", 9600))
        self.wire.data.put(FIRST)
        self.wire.waiting()
        self.app._refresh()
        self.assertEqual(self.app.frame["I5"], "1.0MW")
        self.wire.data.put(SECOND)
        self.wire.waiting()
        self.app._refresh()
        self.assertEqual(self.app.frame["I5"], "2.0MW")
        first = self.app.job
        self.app.stop()
        self.assertEqual(self.app.frame["I5"], "--")
        self.assertTrue(self.wire.closed.wait(2))
        first._reader.join(2)
        first._cancel.join(2)
        self.app._refresh()
        self.assertIsNone(self.app.job)
        self.assertTrue(self.ui.start.instate(["!disabled"]))
        self.wire = Wire()
        self.open_port.return_value = self.wire
        self.ui.port.set("COM42")
        self.app.start()
        self.wire.waiting()
        self.app._refresh()
        self.assertIsNot(self.app.job, first)
        self.assertEqual(self.open_port.call_args.kwargs["port"], "COM42")
        self.assertIsNone(self.app.state.received)
        self.assertEqual(self.app.frame["I5"], "--")
        self.assertFalse(self.root.winfo_ismapped())

    def test_editable_choices_and_explicit_save(self):
        """预设可选可改，手填值和校准只在显式保存后成为新基准。"""
        ui = self.ui
        self.assertIn("预设", ui.hint["text"])
        self.assertIn("暂无记录", ui.history.get("1.0", "end"))
        for box, value in zip(ui.entries, ("COM6", "115200")):
            self.assertIsInstance(box, ttk.Combobox)
            self.assertTrue(box.instate(["!disabled", "!readonly"]))
            self.assertFalse(box["postcommand"])
            self.assertTrue(box.bind("<MouseWheel>"))
            box.event_generate("<MouseWheel>", delta=-120)
            self.assertEqual(box.get(), value)
        self.assertEqual(ui.port_box["values"], tuple(f"COM{i}" for i in range(1, 17)))
        for box in ui.entries:
            self.assertGreaterEqual(int(box["height"]), len(box["values"]))
        self.assertIn("9600", ui.baud_box["values"])
        ui.port_box.current(1)
        ui.baud.set("0")
        ui.start.invoke()
        self.assertIn("波特率", ui.hint["text"])
        self.assertTrue(ui.baud_box.selection_present())
        with patch.object(LiveSettings, "save", autospec=True) as save:
            ui.port.set(" com65535 ")
            ui.baud.set("1234567")
            ui.fields["scale"].set("090")
            self.assertIn("待应用", ui.changes["text"])
            self.assertTrue(self.app.apply())
            self.assertEqual(ui.changes["text"], "未保存")
            save.assert_not_called()
            self.app.save()
            save.assert_called_once()
            saved = save.call_args.args[0]
        self.assertEqual(saved.serial, SerialSettings("COM65535", 1234567))
        self.assertEqual(saved.display.scale, 90)
        self.assertFalse(ui.changes["text"])
        self.app.reset()
        self.assertEqual((ui.port.get(), ui.baud.get()), ("COM6", "115200"))
        self.assertIn("未保存", ui.changes["text"])
        self.load.return_value = saved
        self.app.reload()
        for box, value in zip(ui.entries, ("COM65535", "1234567")):
            self.assertEqual(box.get(), value)
            self.assertIn(value, box["values"])
        self.assertFalse(ui.changes["text"])
        self.open_port.assert_not_called()

    @contextmanager
    def held_scan(self, result):
        """用事件卡住模拟枚举，区间内主线程必须可操作，结束后走真实轮询。"""
        entered, release = threading.Event(), threading.Event()

        def enumerate_ports():
            """只传递测试数据和同步事件，禁止访问窗口。"""
            entered.set()
            release.wait(3)
            if isinstance(result, Exception):
                raise result
            return result

        with patch("port.SerialPortManager.list_available_ports", side_effect=enumerate_ports) as scan:
            self.ui.refresh.invoke()
            worker = self.app.scanner
            try:
                self.assertTrue(entered.wait(2))
                self.assertTrue(worker.is_alive() and worker.daemon)
                self.assertTrue(self.ui.refresh.instate(["disabled"]))
                self.assertTrue(self.ui.start.instate(["!disabled"]))
                self.app.refresh_ports()
                yield worker
            finally:
                release.set()
                worker.join(2)
            self.assertFalse(worker.is_alive())
            scan.assert_called_once_with()
        if not self.app.closing:
            self.root.after_cancel(self.app.timer)
            self.app._poll()

    def test_only_explicit_scan_filters_and_keeps_input(self):
        """只列出去重排序的本机端口，空列表和异常时回退预设且不自动连接。"""
        ui = self.ui
        ui.port.set(" com44 ")
        self.enterContext(patch.object(LiveSettings, "save", side_effect=AssertionError("不得保存")))
        devices = [{"device": name} for name in ("COM120", "com10", " COM2 ", "com2",
                                                 "COM0", "LPT1", "COM65536", None)]
        with self.held_scan(devices + [{}, None]):
            self.assertIn("刷新", ui.refresh["text"])
        ports = ui.port_box["values"]
        self.assertEqual(ports, ("COM2", "COM10", "COM120"))
        self.assertEqual(len(ports), len(set(ports)))
        self.assertIn("未检测到 COM44", ui.hint["text"])
        self.assertEqual(ui.port.get(), " com44 ")
        ui.port_box.current(0)
        self.assertNotIn("未检测到", ui.hint["text"])
        for result, tip in (([], "未检测到串口"), (OSError("驱动异常"), "刷新失败")):
            with self.held_scan(result):
                self.assertTrue(ui.port_box.instate(["!disabled"]))
            self.assertIn(tip, ui.hint["text"])
            self.assertIn("预设", ui.hint["text"])
            self.assertIn("COM1", ui.port_box["values"])
            self.assertEqual(ui.port.get(), "COM2")
            self.assertTrue(ui.refresh.instate(["!disabled"]))
            self.assertNotIn("COM120", ui.port_box["values"])
        self.assertIn("驱动异常", ui.history.get("1.0", "end"))
        self.open_port.assert_not_called()

    def test_scan_cannot_override_edits_reload_or_close(self):
        """改回同一端口、重载相同参数也废弃本轮结果，关窗无须等驱动。"""
        ui = self.ui
        for action in (lambda: ui.port_box.current(5), self.app.reload, self.app.reset):
            ui.port.set("COM9")
            with self.held_scan([{"device": "COM91"}]):
                action()
                hint = ui.hint["text"]
            self.assertEqual(ui.port.get(), "COM6")
            self.assertEqual(ui.hint["text"], hint)
            self.assertNotIn("COM91", ui.port_box["values"])
        # 用控件状态模拟列表展开，不在桌面弹出下拉窗口。
        with self.held_scan([{"device": "COM92"}]):
            ui.port_box.state(["pressed"])
        self.assertNotIn("COM92", ui.port_box["values"])
        ui.port_box.current(1)
        ui.port_box.state(["!pressed"])
        self.app._poll_ports()
        self.assertEqual(ui.port.get(), "COM2")
        self.assertNotIn("COM92", ui.port_box["values"])
        with self.held_scan([]) as worker:
            self.app.close()
            self.assertIsNone(self.app.timer)
            self.assertTrue(worker.is_alive())
        self.open_port.assert_not_called()

    def test_slow_scan_start_and_stop_lock(self):
        """慢枚举不拦开始，停止快照已到但取消线程未退出时仍禁止重开。"""
        ui = self.ui
        with patch("display_live.app.Receiver") as factory:
            job = factory.return_value
            job.is_alive.return_value = True
            job.snapshot.return_value = Snapshot("等待有效帧")
            with self.held_scan([{"device": "COM91"}]):
                ui.start.invoke()
                job.start.assert_called_once()
                self.assertTrue(ui.stop.instate(["!disabled"]))
                ui.stop.invoke()
                job.snapshot.return_value = Snapshot("已停止")
            self.assertIn("正在停止", ui.cadence["text"])
            self.assertNotIn("COM91", ui.port_box["values"])
            for widget in (*ui.entries, ui.refresh, ui.start, ui.stop):
                self.assertTrue(widget.instate(["disabled"]))
            self.app.start()
            self.app.refresh_ports()
            factory.assert_called_once()
            job.is_alive.return_value = False
            self.app._refresh()
            for widget in (*ui.entries, ui.refresh, ui.start):
                self.assertTrue(widget.instate(["!disabled"]))
            self.assertIn("已停止", ui.cadence["text"])

    def test_compact_panel(self):
        """隐藏状态下按小屏和高 DPI 排版，关键提示有足够宽度，选项卡等宽。"""
        self.root.winfo_screenwidth.return_value = 1024
        for dpi in (96, 144, 192):
            self.root.winfo_fpixels.return_value = dpi
            ui = Panel(self.root, self.app)
            self.root.update_idletasks()
            self.assertLessEqual(ui.page.winfo_reqwidth(), 1024 - ui.theme.px(32))
            self.assertLessEqual(ui.page.winfo_reqheight(), ui.theme.available)
            self.assertEqual(len({b.winfo_width() for b in ui.tabs.values()}), 1)
            font = Font(root=self.root, font=ui.changes["font"])
            self.assertLessEqual(font.measure("校准待应用 · 未保存"), ui.changes.winfo_width())
        self.assertFalse(self.root.winfo_ismapped())

    def fake_job(self):
        """按指定的单调时间交付状态，保留真实格式化和绘制路径。"""
        job = Mock()
        job.is_alive.return_value = True
        self.current = valid_state((2024, 2, 29, 23, 59, 59))
        job.snapshot.side_effect = lambda now: self.current.at(now)
        job.stop.side_effect = lambda: setattr(self, "current", Snapshot("正在停止"))
        self.app.job = job
        self.app.active = SerialSettings()
        self.app._refresh()
        return job

    def test_visible_target_invalidation_recovery_and_deduplication(self):
        """逐格核对正常画面，管理页和输出分别验证超时、断线与恢复。"""
        job = self.fake_job()
        original = self.current
        expected = format_frame(original.values, self.local)
        self.assertEqual(self.app.frame, expected)
        self.assertEqual(self.ui.cadence.cget("fg"), TEAL)
        reference = DisplayRenderer()
        for output in (False, True):
            if output:
                self.app.toggle_output()
                self.assertIs(self.app.output, self.picture)
                self.window.geometry.assert_called_once_with("1366x57+0+355")
                self.window.attributes.assert_called_once_with("-topmost", True)
                self.assertEqual(self.picture.show.call_args.args[1], (1366, 57))
                self.assertEqual(self.picture.show.call_args.args[0].tobytes(),
                                 reference.render(expected).tobytes())
            target = self.picture if output else self.ui.strip
            with patch.object(target, "show", wraps=target.show) as show:
                self.clock.monotonic.return_value = 10.7
                self.current = replace(original, received=10.7, frames=2, deadline=40.7)
                self.app._refresh()
                show.assert_not_called()
                self.clock.monotonic.return_value = 11.8
                self.app._refresh()
                self.assertEqual(self.app.frame["B9"], "00时00分00秒")
                self.assertIn("1 秒", self.ui.cadence.cget("text"))
                self.clock.monotonic.return_value = 40.7
                self.app._refresh()
                self.assertEqual(self.ui.cadence.cget("fg"), RED)
                self.assertEqual(self.app.frame["B5"], "数据超时")
                self.assertEqual({self.app.frame[k] for k in METRICS}, {"--"})
                self.assertEqual(show.call_args.args[0].tobytes(),
                                 reference.render(self.app.frame).tobytes())
                self.current = Snapshot("串口断开", received=10.7)
                self.app._refresh()
                self.assertIn("断开", self.ui.cadence.cget("text"))
                self.assertEqual(self.app.frame["I5"], "--")
                self.current = Snapshot("等待有效帧", received=10.7)
                self.app._refresh()
                self.assertEqual(self.ui.cadence.cget("fg"), AMBER)
                self.assertEqual(self.app.frame["I5"], "--")
                self.clock.monotonic.return_value = 10.5
                self.current = original
                self.app._refresh()
                self.assertEqual(self.app.frame, expected)
                self.assertEqual(show.call_count, 5)
        self.app.stop()
        self.assertEqual(self.app.frame["I5"], "--")
        self.assertEqual(self.picture.show.call_args.args[0].tobytes(),
                         reference.render(self.app.frame).tobytes())
        self.app.return_to_manager()
        job.stop.assert_called_once()

    def test_return_bindings_and_close(self):
        """验证三种返回方式不停止采集，关闭时才等待收尾。"""
        job = self.fake_job()
        for key in ("<Escape>", "<F11>", "<Double-Button-1>"):
            self.app.toggle_output()
            callbacks = dict(call.args for call in self.window.bind.call_args_list)
            callbacks[key]()
            self.assertIsNone(self.app.output)
            self.assertFalse(self.root.winfo_ismapped())
        job.stop.assert_not_called()
        self.app.close()
        self.assertEqual(self.app.frame["B5"], "正在停止")
        self.assertIsNotNone(self.app.timer)
        self.app.start()
        self.open_port.assert_not_called()

    def test_render_failure_withdraws_old_output(self):
        """输出内存不足时关闭旧画面，清空预览，重新应用后恢复。"""
        job = self.fake_job()
        self.app.toggle_output()
        self.picture.show.side_effect = MemoryError("图像分配失败")
        self.current = Snapshot("串口断开", received=10.5)
        self.assertFalse(self.app._refresh())
        self.window.destroy.assert_called_once()
        self.assertIsNone(self.app.output)
        self.assertIn("图像分配失败", self.ui.status.cget("text"))
        for view in (self.ui.strip, self.ui.detail):
            self.assertEqual(view.itemcget(view.item, "image"), "")
        self.assertTrue(self.app.apply())
        self.assertEqual(self.app.frame["I5"], "--")
        job.stop.assert_not_called()

    def test_bounded_history(self):
        """验证待显示队列和历史控件都限制行数。"""
        for i in range(LOG_LINES + 10):
            logging.getLogger("led.port").warning("串口异常 %d", i)
        messages = self.app.history.drain()
        self.assertEqual(len(messages), LOG_LINES)
        self.ui.append(messages)
        self.ui.append(["最近一次"])
        text = self.ui.history.get("1.0", "end").strip().splitlines()
        self.assertEqual(len(text), LOG_LINES)
        self.assertEqual(text[-1], "最近一次")
