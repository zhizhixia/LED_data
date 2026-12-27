"""Tk 主线程合并快照、更新预览并按需输出到当前活动桌面。"""

from collections import deque
import ctypes
from datetime import datetime
import logging
import sys
import threading
import time
import tkinter as tk

from display_preview.model import GROUPS
from display_preview.render import LAYOUT, DisplayRenderer
from display_preview.settings import Settings
from display_preview.widgets import AMBER, MUTED, RED, TEAL, Picture, PreviewRoot
from led_log import ChineseFormatter, LOG_LINES
from port import SerialPortManager

from .panel import Panel
from .receiver import Receiver, Snapshot
from .settings import LiveSettings, SerialSettings, settings_path
from .view import age_seconds, frame_for


POLL_MS = 50
log = logging.getLogger("led.live")


class PortScan(threading.Thread):
    """一次只查系统列表。线程不持有窗口，主线程等它结束后再取结果。"""

    def __init__(self):
        """慢驱动不应拖住关窗或进程退出。"""
        super().__init__(name="led-live-ports", daemon=True)
        self.ports = ()
        self.error = ""

    def run(self):
        """仅保留表单可用的 COM 名称，不尝试打开端口。"""
        try:
            devices = SerialPortManager().list_available_ports()
            names = {SerialSettings.port_name(item.get("device"))
                     for item in devices if isinstance(item, dict)}
            self.ports = tuple(sorted(names - {""}, key=lambda name: int(name[3:])))
        except Exception as exc:
            self.error = f"{type(exc).__name__}：{exc}"


class History(logging.Handler):
    """串口和界面共用有界的本次运行记录，后台线程不操作 Tk。"""

    def __init__(self):
        """设置中文时间格式并限制待显示记录条数。"""
        super().__init__()
        self.setFormatter(ChineseFormatter(datefmt="%H:%M:%S"))
        self.pending = deque(maxlen=LOG_LINES)

    def emit(self, record):
        """仅将格式化文本送入队列，不从接收线程调用 Tk。"""
        self.pending.append(self.format(record))

    def drain(self):
        """一次取走当前记录，锁外再交给窗口。"""
        self.acquire()
        try:
            messages = list(self.pending)
            self.pending.clear()
            return messages
        finally:
            self.release()


class LiveApp:
    """启动待机，管理与输出共享一个渲染器和最新状态。"""

    def __init__(self, root, path):
        """载入独立设置并建立待机画面，等待用户开始采集。"""
        self.root = root
        self.path = path
        self.job = self.active = None
        self.scanner = None
        self.scan_current = self.stopping = False
        self.detected = ()
        self.state = Snapshot()
        self.closing = False
        self.timer = self.output = None
        self.region = GROUPS[0].name
        self.settings = Settings.defaults(self.screen())
        self.saved = None
        self.frame = {}
        self.renderer = self._shown = self._frame_key = None
        root.title("LED_data Live  ·  集控室实采直显")
        self.panel = Panel(root, self)
        for var in (self.panel.port, self.panel.baud, *self.panel.fields.values(),
                    self.panel.grid, self.panel.topmost):
            var.trace_add("write", self._changed)
        self.panel.tabs[self.region].configure(style="Primary.TButton")
        self.history = History()
        self.logger = logging.getLogger("led")
        self.previous_level = self.logger.level
        self.logger.setLevel(logging.INFO)
        self.logger.addHandler(self.history)
        root.bind("<F11>", self.toggle_output)
        root.bind("<Escape>", self.return_to_manager)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.reload()
        self._poll()

    def screen(self):
        """只使用当前活动桌面，不改变 Windows 投影模式。"""
        return self.root.winfo_screenwidth(), self.root.winfo_screenheight()

    def _error(self, message):
        """短提示就地显示，运行记录保留原始错误。"""
        self.panel.notice(message, True)
        log.error(message)

    def _controls(self):
        """扫描仅禁用刷新，收尾期间连同启停和参数一起锁住。"""
        self.panel.lock(self.job is not None, self.stopping, self.scanner is not None)

    def _port_hint(self):
        """检测结果与手填或预设项分开说明，不把枚举当作连接测试。"""
        ui = self.panel
        if not self.detected:
            ui.serial_hint("下拉为预设。点“刷新串口”查看本机端口，也可手填。")
            return
        port = SerialSettings.port_name(ui.port.get())
        if len(self.detected) <= 3:
            message = f"检测到 {'、'.join(self.detected)}。"
        else:
            message = f"检测到 {len(self.detected)} 个串口。"
        missing = bool(port and port not in self.detected)
        if missing:
            message += f"未检测到 {port}，请核对接线或改选。"
        elif port:
            message += "请核对波特率后开始采集。"
        else:
            message += "请选择或手填串口。"
        ui.serial_hint(message, missing)

    def refresh_ports(self):
        """只响应明确的刷新请求，上一项枚举完成前不再启动。"""
        if self.job is not None or self.scanner is not None or self.closing:
            return
        try:
            self.scanner = PortScan()
            self.scanner.start()
        except (OSError, RuntimeError) as exc:
            self.scanner = None
            log.error("无法启动串口检测：%s", exc)
            self.panel.serial_hint("无法刷新，请手填串口或重试。", True)
            return
        self.scan_current = True
        self._controls()
        self.panel.serial_hint("正在检测本机串口，仍可手填并开始采集。")

    def _poll_ports(self):
        """迟到的结果只解除忙状态，不能改写之后的表单或采集提示。"""
        scan = self.scanner
        # 已展开的列表仍用旧索引，等用户选完或收起后再处理。
        if scan is None or scan.is_alive() or self.panel.port_box.instate(["pressed"]):
            return
        self.scanner = None
        self._controls()
        if scan.error:
            log.error("刷新串口失败，%s", scan.error)
        if not self.scan_current or self.closing or self.job is not None:
            return
        self.detected = scan.ports
        self._port_options()
        if scan.error:
            self.panel.serial_hint("刷新失败，当前列表为预设。请手填或查看运行记录。", True)
        elif not scan.ports:
            self.panel.serial_hint("未检测到串口，当前列表为预设。请检查接线后刷新。", True)
        else:
            self._port_hint()

    def _port_options(self):
        """保留已有的合法输入，包含配置文件中的自定义串口。"""
        port = SerialSettings.port_name(self.panel.port.get())
        self.panel.port_options(self.detected, port, self.saved.serial.port if self.saved else "")

    def _changed(self, name=None, *_):
        """按表单与已应用、已保存的实际差异标记，改回原值时撤销提示。"""
        ui = self.panel
        if name is not None:
            ui.notice("")
            if name in (str(ui.port), str(ui.baud)):
                self.scan_current = False
                if self.job is None:
                    self._port_hint()

        def matches(cfg):
            """同时比较校准数字和两个开关，编辑中不弹出校验错误。"""
            return (all(var.get().strip() == str(getattr(cfg, key)) for key, var in ui.fields.items())
                    and ui.grid.get() == cfg.grid and ui.topmost.get() == cfg.topmost)

        saved = self.saved
        dirty = (saved is None or ui.port.get().strip().upper() != saved.serial.port
                 or ui.baud.get().strip() != str(saved.serial.baud_rate) or not matches(saved.display))
        marks = [] if matches(self.settings) else ["校准待应用"]
        if dirty:
            marks.append("未保存")
        ui.changes.configure(text=" · ".join(marks))

    def _serial(self):
        """运行期间以启动时的不可变参数为准。"""
        if self.active is not None:
            return self.active
        ui = self.panel
        self.scan_current = False
        self._port_hint()
        try:
            return SerialSettings.parse(ui.port.get(), ui.baud.get(), form=True)
        except ValueError as exc:
            field = ui.baud_box if SerialSettings.port_name(ui.port.get()) else ui.port_box
            ui.serial_hint(str(exc), True, field)
            ui.notice("请先更正串口参数。", True)
            log.error("串口参数有误：%s", exc)
            return None

    def _show_serial(self, serial):
        """把已核对的串口和波特率填回表单。"""
        self.panel.port.set(serial.port)
        self.panel.baud.set(serial.baud_rate)
        self._port_options()
        self.panel.baud_options(serial.baud_rate, self.saved.serial.baud_rate if self.saved
                                else serial.baud_rate)

    def start(self):
        """只允许显式开始，上一轮完全退出后才能新建。"""
        if self.job is not None or self.closing:
            return
        serial = self._serial()
        if serial is None:
            return
        try:
            job = Receiver(SerialPortManager(port_name=serial.port, baud_rate=serial.baud_rate))
            job.start()
        except (ValueError, OSError, RuntimeError) as exc:
            self.panel.serial_hint("无法开始采集，请查看运行记录后重试。", True)
            self._error(f"无法开始采集。{exc}")
            return
        self.job, self.active = job, serial
        self._show_serial(serial)
        self._controls()
        self.panel.serial_hint("已锁定本轮参数。要换串口或波特率，请先停止采集。")
        self._frame_key = None
        self._refresh()

    def stop(self):
        """立即撤销两处显示，不在 Tk 回调中等待线程。"""
        if self.job is not None and not self.stopping:
            self.stopping = True
            self._controls()
            self.panel.serial_hint("正在停止，请等待串口释放。")
            try:
                self.job.stop()
            except (RuntimeError, OSError) as exc:
                log.error("请求停止时发生异常：%s", exc)
                self.panel.serial_hint("停止遇到异常，仍在等待串口释放。请查看运行记录。", True)
            self._refresh()

    def _poll(self):
        """短间隔只取最新状态，不按定时器生成任何指标。"""
        self.timer = None
        self._poll_ports()
        self._refresh()
        self.panel.append(self.history.drain())
        if self.closing and self.job is None:
            self._destroy()
            return
        self.timer = self.root.after(POLL_MS, self._poll)

    def _refresh(self):
        """每帧、设备秒跳变或本机秒变化时重新核算，画面相同则不重绘。"""
        now = time.monotonic()
        if self.job is not None:
            ended = not self.job.is_alive()
            self.state = self.job.snapshot(now)
            if ended:
                self.active = self.job = None
                self.stopping = False
                self._controls()
                self._port_hint()
                self._frame_key = None
        state = self.state
        local = datetime.now()
        age = age_seconds(state, now)
        key = (state, age, local.replace(microsecond=0))
        if key != self._frame_key:
            self.frame = frame_for(state, now, local)
            self._freshness(state, age)
            self._frame_key = key
        return self._paint()

    def _freshness(self, state, age):
        """开口成功仍用等待色，正常色只给有效且未过期的快照。"""
        phase = state.phase
        if self.stopping:
            phase = "正在停止"
        elif self.job is not None and phase == "待机":
            phase = "正在连接"
        if state.values:
            color = TEAL
        elif phase in ("数据超时", "串口断开", "采集故障"):
            color = RED
        elif phase in ("正在连接", "等待有效帧", "正在停止"):
            color = AMBER
        else:
            color = MUTED
        text = {
            "待机": "待机  ·  核对参数后开始采集",
            "等待有效帧": "串口已打开  ·  等待有效帧",
            "正常": "采集正常",
            "串口断开": "串口断开  ·  自动重连，请检查接线或占用",
            "数据超时": "数据超时  ·  自动重连，请核对波特率",
            "采集故障": "采集故障  ·  请查看运行记录",
            "已停止": "已停止  ·  可修改参数或重新开始",
        }.get(phase, phase)
        if age is not None:
            text += f"   ·   距上次有效帧 {age} 秒"
        label = self.panel.cadence
        if label.cget("text") != text:
            label.configure(text=text, fg=color)

    def select_region(self, name):
        """切换裁切区域不影响采集或设备时钟。"""
        self.panel.tabs[self.region].configure(style="TButton")
        self.region = name
        self.panel.tabs[name].configure(style="Primary.TButton")
        self._refresh()

    def _paint(self):
        """只更新当前可见目标，去重时同时考虑画面、窗口、分区和尺寸。"""
        if self.renderer is None:
            return False
        strip, detail = self.panel.strip, self.panel.detail
        if self.output is None:
            target = (self.region, strip.winfo_width(), strip.winfo_height(),
                      detail.winfo_width(), detail.winfo_height())
            if target[1] <= 1 or target[3] <= 1:
                return True
        else:
            target = (self.output, self.settings.width, self.settings.height)
        key = (self.renderer, target, self.frame)
        if self._shown == key:
            return True
        try:
            image = self.renderer.render(self.frame)
            if self.output is None:
                strip.show(image)
                detail.show(image.crop(LAYOUT.regions[self.region]))
            else:
                self.output.show(image, (self.settings.width, self.settings.height))
        except (OSError, MemoryError, tk.TclError) as exc:
            for picture in (strip, detail):
                picture.itemconfigure(picture.item, image="")
            self._shown = self.renderer = None
            if self.output is not None:
                self._restore()
            self._error(f"绘制失败，请核对字体或缩小尺寸后重新应用。{exc}")
            return False
        self._shown = key
        return True

    def apply(self, event=None):
        """校验屏幕边界，只有字号或网格变化才重建静态层。"""
        ui = self.panel
        data = {name: var.get() for name, var in ui.fields.items()}
        data.update(grid=ui.grid.get(), topmost=ui.topmost.get())
        try:
            cfg = Settings.parse(data, self.screen(), form=True)
            if (self.renderer is None or cfg.grid != self.renderer.grid
                    or cfg.scale != self.renderer.scale):
                self.renderer = DisplayRenderer(cfg.scale, cfg.grid)
        except ValueError as exc:
            self._error(str(exc))
            return False
        except (OSError, MemoryError) as exc:
            log.error("无法应用校准：%s", exc)
            ui.notice("无法应用校准，请检查字体和尺寸，详见运行记录。", True)
            return False
        self.settings = cfg
        for name, var in ui.fields.items():
            if data[name] != str(getattr(cfg, name)):
                var.set(getattr(cfg, name))
        self._changed()
        if not self._refresh():
            return False
        ui.notice(f"校准已应用  ·  {cfg.width} × {cfg.height} px，左偏移 {cfg.x}，上偏移 {cfg.y}")
        return True

    def fit(self, fill=False):
        """等比居中和铺满桌面只更新输出矩形。"""
        screen = self.screen()
        cfg = Settings(*screen, 0, 0) if fill else Settings.defaults(screen)
        for key in ("width", "height", "x", "y"):
            self.panel.fields[key].set(getattr(cfg, key))
        self.apply()

    def _populate(self, saved, message, error=False):
        """重载和恢复默认都不能改变正在使用的串口。"""
        self._show_serial(self.active or saved.serial)
        for name, var in self.panel.fields.items():
            var.set(getattr(saved.display, name))
        self.panel.grid.set(saved.display.grid)
        self.panel.topmost.set(saved.display.topmost)
        if self.active:
            message += " 本轮串口不变。"
        if self.apply():
            self.panel.notice(message, error)

    def reset(self):
        """恢复本次使用的默认值，不写文件。"""
        self._populate(LiveSettings.defaults(self.screen()), "已恢复默认值。")

    def reload(self):
        """读取错误回退到默认值，保留磁盘原件。"""
        try:
            saved = LiveSettings.load(self.path, self.screen())
        except (OSError, ValueError, RecursionError) as exc:
            self.saved = None
            log.warning("读取设置失败：%s", exc)
            self._populate(LiveSettings.defaults(self.screen()), "读取失败，已用默认值。请查看记录。", True)
        else:
            self.saved = saved
            self._populate(saved, "应用校准仅本次有效，保存设置后下次沿用。")

    def save(self):
        """只有主动保存才替换本地文件。"""
        serial = self._serial()
        if serial is None or not self.apply():
            return
        saved = LiveSettings(serial, self.settings)
        try:
            saved.save(self.path, self.screen())
        except (ValueError, OSError) as exc:
            log.error("保存设置失败：%s", exc)
            self.panel.notice("保存失败，请检查写入权限并查看运行记录。", True)
            return
        self.saved = saved
        self._show_serial(serial)
        self.panel.notice("已保存串口和校准设置。")

    def toggle_output(self, event=None):
        """手动开启无边框窗口，先交付当前帧再切换焦点。"""
        if self.output is not None:
            return self.return_to_manager()
        if self.closing or not self.apply():
            return "break"
        cfg = self.settings
        window = None
        try:
            window = tk.Toplevel(self.root, bg="black", cursor="none")
            window.withdraw()
            window.overrideredirect(True)
            window.geometry(f"{cfg.width}x{cfg.height}+{cfg.x}+{cfg.y}")
            window.attributes("-topmost", cfg.topmost)
            for key in ("<Escape>", "<F11>", "<Double-Button-1>"):
                window.bind(key, self.return_to_manager)
            window.protocol("WM_DELETE_WINDOW", self.return_to_manager)
            self.output = Picture(window)
            self.output.pack(fill="both", expand=True)
            if self._refresh():
                self.root.withdraw()
                window.deiconify()
                window.lift()
                window.update_idletasks()
                window.focus_force()
        except (tk.TclError, MemoryError) as exc:
            if window is not None:
                window.destroy()
            self.output = None
            self.root.deiconify()
            self._error(f"无法开启输出。{exc}")
        return "break"

    def _restore(self):
        """先同步隐藏预览再显示管理窗口，避免短暂露出输出前的旧数据。"""
        window = self.output.master
        self.output = None
        window.destroy()
        if self.renderer is not None:
            self._refresh()
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def return_to_manager(self, event=None):
        """返回时重新取最新状态，禁止回放进入输出前的图像。"""
        if self.output is not None:
            self._restore()
        return "break"

    def close(self):
        """先停采并等待异步释放，期间继续处理 Tk 消息。"""
        if self.closing:
            return
        self.closing = True
        self.stop()
        if self.job is None:
            self._destroy()

    def _destroy(self):
        """撤销定时器和本窗口的日志处理器，释放 Tk 资源。"""
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None
        self.logger.removeHandler(self.history)
        self.logger.setLevel(self.previous_level)
        self.history.close()
        self.root.destroy()


def run() -> int:
    """仅为本进程启用 DPI 感知，启动不连接设备、不开启输出。"""
    dpi_ok = True
    if sys.platform == "win32":
        user32 = ctypes.windll.user32
        dpi_ok = user32.IsProcessDPIAware() or user32.SetProcessDPIAware()
    root = PreviewRoot()
    root.withdraw()
    app = LiveApp(root, settings_path())
    if not dpi_ok:
        app._error("未能启用 DPI 感知，请检查输出尺寸。")
    root.deiconify()
    root.mainloop()
    return 0
