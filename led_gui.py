"""集控室 LED 原生中文界面，所有 Tk 调用均在主线程执行。"""

from dataclasses import asdict
import logging
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from acquisition import Acquisition, Status
from config import SERIAL_CONFIG
from led_log import GuiLog, LOG_LINES
from led_settings import PARITIES, Settings, user_directory
from port import FLOAT_COUNT, VALUE_COUNT, SerialPortManager, demo_hex, parse_preview_hex
from wps_excel_writer import WPSExcelManager


log = logging.getLogger("led.gui")
BG = "#EDF3F4"
CARD = "#FFFFFF"
INK = "#142F37"
MUTED = "#48636D"
DARK = "#103641"
TEAL = "#007668"
LINE = "#D5E2E4"
RED = "#AF3029"
AMBER = "#924D0D"
FONT = "Microsoft YaHei UI"
DASH = "—"


def elapsed(seconds):
    """显示累计时长，运行超过一天不回绕。"""
    minutes, seconds = divmod(max(0, int(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def clock_text(timestamp):
    """将最近事件时间转换为本地时分秒。"""
    return time.strftime("%H:%M:%S", time.localtime(timestamp)) if timestamp else DASH


def value_text(value):
    """浮点显示四位小数，大数用科学计数法，整数保留符号。"""
    if isinstance(value, int):
        return str(value)
    return f"{value:.4f}" if abs(value) < 1e8 else f"{value:.7g}"


class LedApp:
    """将最新任务状态映射到控件，预览数据与采集任务相互独立。"""

    def __init__(self, root, directory, handler):
        """只读取设置和建立界面，启动时不访问串口、表格或 COM。"""
        self.root = root
        self.handler = handler
        self.settings_path = directory / "settings.json"
        self.session = self.worker = self.scanner = None
        self.closing = self.stopping = False
        self.status = Status()
        self.last_values = ()
        self.controls = []
        self.metrics = []
        self.pages = {}
        self.scale = root.winfo_fpixels("1i") / 96
        self._window()
        self._styles()
        self._header()
        self._body(Settings.load(self.settings_path))
        self._render(self.status)
        self._controls()
        root.report_callback_exception = self._callback_error
        root.protocol("WM_DELETE_WINDOW", self._close)
        root.bind("<Configure>", self._resize, add="+")
        root.bind_all("<MouseWheel>", self._wheel, add="+")
        log.info("已待机。可先切换到“离线 HEX”体验一键演示。")
        root.after(100, self._poll)

    def px(self, size):
        """按 Tk 当前像素密度换算间距。"""
        return max(1, round(size * self.scale))

    def _window(self):
        """给任务栏和标题栏留空间，允许用户调整窗口大小。"""
        root, p = self.root, self.px
        root.title("集控室 LED 数据采集")
        root.configure(bg=BG)
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        w, h = min(p(1140), sw - p(32)), min(p(760), sh - p(104))
        root.geometry(f"{w}x{h}+{(sw-w)//2}+{max(0, (sh-h)//3)}")
        root.minsize(min(p(820), w), min(p(475), h))
        root.rowconfigure(2, weight=1)
        root.columnconfigure(0, weight=1)
        root.option_add("*TCombobox*Listbox.font", "{Microsoft YaHei UI} 10")

    def _resize(self, event):
        """小屏优先留出数据表空间，大窗口增加可见日志行。"""
        if event.widget is self.root:
            height = event.height / self.scale
            lines = 2 if height < 525 else 4 if height < 710 else 6
            if self.log_box.cget("height") != lines:
                self.log_box.configure(height=lines)

    def _styles(self):
        """统一原生控件的字体、焦点和高对比配色。"""
        p = self.px
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", font=(FONT, 10), background=CARD, foreground=INK)
        for name, bg, fg, active in [
            ("TButton", "#E3EFEE", "#15574F", "#CDE6E2"),
            ("Primary.TButton", TEAL, "white", "#005E54"),
            ("Stop.TButton", "#FCE4DE", "#8C2B20", "#F8C8BC"),
        ]:
            style.configure(name, background=bg, foreground=fg, font=(FONT, 10, "bold"),
                            padding=(p(12), p(6)), borderwidth=0, width=0, focuscolor=fg)
            style.map(name, background=[("disabled", "#D9E4E6"), ("active", active)],
                      foreground=[("disabled", "#60747B")])
        for name in ("TEntry", "TCombobox"):
            style.configure(name, fieldbackground=CARD, bordercolor="#ABC2C6",
                            lightcolor=CARD, darkcolor=CARD, padding=p(5), arrowsize=p(14))
            style.map(name, fieldbackground=[("disabled", "#EDF2F3"), ("readonly", CARD)],
                      bordercolor=[("focus", TEAL)], foreground=[("disabled", "#526971")])
        style.configure("TNotebook", background=BG, borderwidth=0, tabmargins=0)
        style.configure("TNotebook.Tab", width=9, anchor="center", padding=(p(15), p(8)),
                        font=(FONT, 10, "bold"))
        # 清除 clam 主题对选中页签的内边距覆盖，切换时只改变配色。
        style.map("TNotebook.Tab", padding=[], background=[("selected", CARD), ("!selected", "#DAE7E9")],
                  foreground=[("disabled", MUTED), ("selected", TEAL), ("!selected", INK)])
        style.configure("Treeview", rowheight=p(30), fieldbackground=CARD, borderwidth=0)
        style.configure("Treeview.Heading", font=(FONT, 9, "bold"), background="#E7F1F2",
                        foreground=MUTED, relief="flat", padding=(p(4), p(6)))
        style.map("Treeview", background=[("selected", TEAL)], foreground=[("selected", "white")])
        style.configure("TScrollbar", arrowsize=p(14), background="#C6D7DB", troughcolor="#F0F5F6")

    def _header(self):
        """构建常驻启停栏和五个采集指标。"""
        p = self.px
        bar = tk.Frame(self.root, bg=DARK, padx=p(20), pady=p(13))
        bar.grid(row=0, column=0, sticky="ew")
        bar.columnconfigure(2, weight=1)
        tk.Label(bar, text="LED", bg="#95E6D4", fg=DARK, font=("Segoe UI", 11, "bold"),
                 padx=p(7), pady=p(2)).grid(row=0, column=0)
        tk.Label(bar, text="集控室数据采集", bg=DARK, fg=CARD, font=(FONT, 15, "bold")).grid(
            row=0, column=1, padx=p(10))
        self.badge = tk.Label(bar, font=(FONT, 10, "bold"), padx=p(10), pady=p(4))
        self.badge.grid(row=0, column=2, sticky="w")
        self.start_button = ttk.Button(bar, text="开始采集", style="Primary.TButton", command=self._start)
        self.start_button.grid(row=0, column=3, padx=(p(8), p(10)))
        self.stop_button = ttk.Button(bar, text="停止", style="Stop.TButton", command=self._stop)
        self.stop_button.grid(row=0, column=4)
        strip = tk.Frame(self.root, bg=CARD, pady=p(9), highlightthickness=1, highlightbackground=LINE)
        strip.grid(row=1, column=0, sticky="ew", padx=p(16), pady=p(12))
        for i, name in enumerate(("运行时长", "有效帧数", "坏 CRC 数", "最近收帧", "最近写入")):
            strip.columnconfigure(i, weight=1, uniform="metrics")
            cell = tk.Frame(strip, bg=CARD)
            cell.grid(row=0, column=i, sticky="ew", padx=p(14))
            tk.Label(cell, text=name, bg=CARD, fg=MUTED, font=(FONT, 9)).pack(anchor="w")
            label = tk.Label(cell, bg=CARD, fg=TEAL if i == 1 else INK, font=("Segoe UI", 14, "bold"))
            label.pack(anchor="w")
            self.metrics.append(label)

    def _body(self, settings):
        """左侧设置和离线页，右侧数据及日志均可独立滚动。"""
        p = self.px
        body = tk.Frame(self.root, bg=BG)
        body.grid(row=2, column=0, sticky="nsew", padx=p(16), pady=(0, p(14)))
        body.columnconfigure(0, minsize=min(p(390), int(self.root.winfo_screenwidth() * 0.42)))
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)
        self.tabs = ttk.Notebook(body)
        self.tabs.grid(row=0, column=0, rowspan=2, sticky="nsew", padx=(0, p(14)))
        self._settings_page(self._page("采集设置"), settings)
        self._preview_page(self._page("离线 HEX"))
        self._data_panel(body)
        self._log_panel(body)
        self.tabs.bind("<<NotebookTabChanged>>", self._tab_changed)

    def _page(self, name):
        """表单高度不足时自动启用纵向滚动。"""
        page = ttk.Frame(self.tabs)
        self.tabs.add(page, text=name)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(0, weight=1)
        canvas = tk.Canvas(page, bg=CARD, highlightthickness=0, width=1, height=1)
        scroll = ttk.Scrollbar(page, orient="vertical", command=canvas.yview)
        canvas.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        canvas.configure(yscrollcommand=scroll.set)
        inner = tk.Frame(canvas, bg=CARD, padx=self.px(16), pady=self.px(12))
        item = canvas.create_window(0, 0, anchor="nw", window=inner)
        self.pages[canvas] = inner

        def resize(event):
            """内容保持与可视区等宽，滚动条只在需要时出现。"""
            width = canvas.winfo_width()
            canvas.itemconfigure(item, width=width)
            canvas.configure(scrollregion=canvas.bbox("all"))
            if inner.winfo_reqheight() > canvas.winfo_height():
                scroll.grid()
            else:
                scroll.grid_remove()
                canvas.yview_moveto(0)

        canvas.bind("<Configure>", resize)
        inner.bind("<Configure>", resize)
        return inner

    def _wheel(self, event):
        """仅在表单上转动滚轮，文本框与数据表使用自身滚动。"""
        widget = event.widget
        if isinstance(widget, tk.Text):
            return
        while widget is not None:
            if widget in self.pages:
                if self.pages[widget].winfo_reqheight() > widget.winfo_height():
                    widget.yview_scroll(-1 if event.delta > 0 else 1, "units")
                return
            widget = getattr(widget, "master", None)

    def _settings_page(self, frame, settings):
        """建立串口和工作簿表单，端口与波特率可直接输入。"""
        p = self.px
        frame.columnconfigure((0, 1), weight=1, uniform="fields")
        self.fields = {k: tk.StringVar(frame, value=str(v)) for k, v in asdict(settings).items()}
        self.fields["stop_bits"].set(f"{settings.stop_bits:g}")
        self.fields["parity"].set(f"{settings.parity}  {PARITIES[settings.parity]}")
        tk.Label(frame, text="串口参数", font=(FONT, 12, "bold"), fg=INK, bg=CARD).grid(
            row=0, column=0, sticky="w")
        self.refresh = ttk.Button(frame, text="刷新串口", command=self._refresh)
        self.refresh.grid(row=0, column=1, sticky="e")
        self.controls.append((self.refresh, "normal"))

        def field(key, title, row, col, choices=None, readonly=False):
            """创建等宽字段并记录运行结束后应恢复的编辑状态。"""
            cell = tk.Frame(frame, bg=CARD)
            cell.grid(row=row, column=col, sticky="ew", pady=(p(9), 0),
                      padx=(0, p(6)) if col == 0 else (p(6), 0))
            tk.Label(cell, text=title, font=(FONT, 9), bg=CARD, fg=MUTED).pack(anchor="w")
            args = dict(textvariable=self.fields[key], width=5, font=(FONT, 10))
            state = "readonly" if readonly else "normal"
            if choices is not None:
                entry = ttk.Combobox(cell, **args, state=state, values=choices)
                entry.bind("<MouseWheel>", self._combo_wheel)
            else:
                entry = ttk.Entry(cell, **args)
            entry.pack(fill="x", pady=(p(3), 0))
            self.controls.append((entry, state))
            return entry

        self.port_box = field("port", "串口", 1, 0, [settings.port])
        field("baud_rate", "波特率", 1, 1, (1200, 2400, 4800, 9600, 19200, 38400, 57600,
                                        115200, 230400, 460800, 921600))
        field("data_bits", "数据位", 2, 0, (5, 6, 7, 8), True)
        field("stop_bits", "停止位", 2, 1, ("1", "1.5", "2"), True)
        field("parity", "校验位", 3, 0, [f"{k}  {v}" for k, v in PARITIES.items()], True)
        field("timeout", "读超时（秒）", 3, 1)
        ttk.Separator(frame).grid(row=4, column=0, columnspan=2, sticky="ew", pady=p(14))
        tk.Label(frame, text="目标工作簿", font=(FONT, 12, "bold"), bg=CARD, fg=INK).grid(
            row=5, column=0, columnspan=2, sticky="w")
        path_row = tk.Frame(frame, bg=CARD)
        path_row.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(p(7), 0))
        path_row.columnconfigure(0, weight=1)
        self.path_box = ttk.Entry(path_row, width=5, font=(FONT, 10), textvariable=self.fields["file_path"])
        self.path_box.grid(row=0, column=0, sticky="ew", padx=(0, p(6)))
        self.path_box.xview_moveto(1)
        browse = ttk.Button(path_row, text="浏览 .xls", command=self._browse)
        browse.grid(row=0, column=1)
        field("sheet_name", "工作表名称", 7, 0)
        save = ttk.Button(frame, text="保存设置", command=self._save)
        save.grid(row=7, column=1, sticky="sew", padx=(p(6), 0))
        self.controls.extend([(self.path_box, "normal"), (browse, "normal"), (save, "normal")])
        note = tk.Label(frame, text="只写 B1:B66，正常停止时保存工作簿。", font=(FONT, 9),
                        wraplength=p(280), justify="left", fg=MUTED, bg=CARD)
        note.grid(row=8, column=0, columnspan=2, pady=(p(12), 0), sticky="w")
        frame.bind("<Configure>", lambda e: note.configure(wraplength=max(p(120), e.width - p(40))), add="+")

    def _combo_wheel(self, event):
        """在下拉框上滚动表单时不改变串口参数。"""
        self._wheel(event)
        return "break"

    def _preview_page(self, frame):
        """显示与真实写表完全分离的单帧校验工具。"""
        p = self.px
        frame.columnconfigure(0, weight=1)
        notice = tk.Label(frame, text="离线预览  ·  不连接串口，不写表", font=(FONT, 10, "bold"),
                          bg="#FFF2D9", fg=AMBER, padx=p(10), pady=p(9), anchor="w",
                          wraplength=p(260), justify="left")
        notice.grid(row=0, column=0, sticky="ew")
        tk.Label(frame, text="粘贴一帧 HEX（233 字节）", font=(FONT, 10), fg=INK, bg=CARD).grid(
            row=1, column=0, sticky="w", pady=(p(15), p(6)))
        self.hex_input = self._text_box(frame, 2, height=8, mono=True)
        buttons = tk.Frame(frame, bg=CARD)
        buttons.grid(row=3, column=0, sticky="ew", pady=p(12))
        buttons.columnconfigure((0, 1), weight=1, uniform="preview")
        ttk.Button(buttons, text="一键演示", command=self._demo).grid(
            row=0, column=0, sticky="ew", padx=(0, p(5)))
        ttk.Button(buttons, text="校验并预览", style="Primary.TButton", command=self._preview).grid(
            row=0, column=1, sticky="ew", padx=(p(5), 0))
        self.preview_result = tk.Label(frame, font=(FONT, 10), bg=CARD, fg=MUTED, anchor="w",
                                       justify="left", wraplength=p(275))
        self.preview_result.grid(row=4, column=0, sticky="ew")
        self.hex_input.bind("<<Modified>>", self._hex_changed)
        # HEX 不需要手工缩进；让键盘用户能直接到达下方按钮，粘贴仍接受制表符。
        self.hex_input.bind("<Tab>", "focus [tk_focusNext %W]; break")
        self.hex_input.bind("<Shift-Tab>", "focus [tk_focusPrev %W]; break")

        def wrap(event):
            """根据左栏实际宽度显示提示和校验原因。"""
            width = max(p(120), event.width - p(56))
            notice.configure(wraplength=width)
            self.preview_result.configure(wraplength=width)

        frame.bind("<Configure>", wrap, add="+")

    def _text_box(self, parent, row, height, mono=False):
        """为 HEX 和分级日志提供带滚动条的文本区。"""
        frame = tk.Frame(parent, bg=CARD)
        frame.grid(row=row, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(frame, orient="vertical")
        scroll.pack(side="right", fill="y")
        box = tk.Text(frame, width=1, height=height, wrap="char", relief="flat", fg=INK,
                      bg="#F5F9FA", highlightthickness=1, highlightbackground=LINE,
                      highlightcolor=TEAL, padx=self.px(8), pady=self.px(6),
                      font=("Consolas", 10) if mono else (FONT, 9), yscrollcommand=scroll.set)
        scroll.configure(command=box.yview)
        box.pack(side="left", expand=True, fill="both")
        return box

    def _data_panel(self, parent):
        """固定 66 个行号和字节范围，仅有新快照时刷新值。"""
        p = self.px
        panel = tk.Frame(parent, bg=CARD, padx=p(14), pady=p(10))
        panel.grid(row=0, column=1, sticky="nsew")
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(1, weight=1)
        top = tk.Frame(panel, bg=CARD)
        top.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, p(8)))
        self.data_title = tk.Label(top, font=(FONT, 12, "bold"), bg=CARD, fg=INK)
        self.data_title.pack(side="left")
        self.link_state = tk.Label(top, font=(FONT, 9), bg=CARD, fg=MUTED, justify="right", anchor="e")
        self.link_state.pack(side="right", fill="x", expand=True, anchor="e")
        top.bind("<Configure>", lambda e: self.link_state.configure(
            wraplength=max(p(100), e.width - self.data_title.winfo_reqwidth() - p(10))))
        self.table = ttk.Treeview(panel, show="headings", selectmode="browse",
                                  columns=("row", "type", "offset", "value"), height=1)
        for key, title, width in (("row", "对应行", 65), ("type", "数据类型", 90),
                                  ("offset", "字节偏移", 90), ("value", "数值", 125)):
            anchor = "e" if key == "value" else "center"
            self.table.heading(key, text=title, anchor=anchor)
            self.table.column(key, width=p(width), minwidth=p(width), anchor=anchor)
        self.table.tag_configure("stripe", background="#F3F8F8")
        for index in range(VALUE_COUNT):
            if index < FLOAT_COUNT:
                start = SERIAL_CONFIG["data_offset"] + index * 4
                kind, end = "Float32", start + 3
            else:
                start = SERIAL_CONFIG["data_offset_int16"] + (index - FLOAT_COUNT) * 2
                kind, end = "INT16", start + 1
            self.table.insert("", "end", iid=str(index), tags=("stripe",) if index % 2 else (),
                              values=(f"B{index + 1}", kind, f"{start}–{end}", DASH))
        self.table.grid(row=1, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(panel, command=self.table.yview, orient="vertical")
        vertical.grid(row=1, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(panel, command=self.table.xview, orient="horizontal")

        def scroll_x(first, last):
            """窄窗口保留完整列宽，需要时提供横向滚动。"""
            horizontal.set(first, last)
            if float(first) > 0 or float(last) < 1:
                horizontal.grid(row=2, column=0, sticky="ew")
            else:
                horizontal.grid_remove()

        self.table.configure(yscrollcommand=vertical.set, xscrollcommand=scroll_x)

    def _log_panel(self, parent):
        """按级别着色，翻看旧日志时不强制跳到底部。"""
        p = self.px
        panel = tk.Frame(parent, bg=CARD, padx=p(14), pady=p(10))
        panel.grid(row=1, column=1, sticky="ew", pady=(p(12), 0))
        panel.columnconfigure(0, weight=1)
        title = tk.Frame(panel, bg=CARD)
        title.grid(row=0, column=0, sticky="ew", pady=(0, p(6)))
        tk.Label(title, text="运行日志", font=(FONT, 11, "bold"), bg=CARD, fg=INK).pack(side="left")
        self.log_hint = tk.Label(title, font=(FONT, 9), bg=CARD, fg=MUTED)
        self.log_hint.pack(side="right")
        self.log_box = self._text_box(panel, 1, height=4)
        self.log_box.tag_configure("error", foreground=RED)
        self.log_box.tag_configure("warning", foreground=AMBER)
        self.log_box.configure(state="disabled")

    @property
    def offline(self):
        """判断当前页是否为离线预览。"""
        return self.tabs.index("current") == 1

    @property
    def busy(self):
        """线程收尾全部完成后才允许开始下一轮。"""
        return self.closing or self.worker is not None or self.scanner is not None

    def _controls(self):
        """统一控制启停、参数编辑和离线入口的互斥状态。"""
        for widget, state in self.controls:
            widget.configure(state="disabled" if self.busy else state)
        self.refresh.configure(text="刷新中…" if self.scanner else "刷新串口")
        self.tabs.tab(1, state="disabled" if self.worker or self.scanner else "normal")
        self.start_button.configure(state="disabled" if self.busy or self.offline else "normal")
        can_stop = self.worker is not None and not self.stopping and not self.closing
        self.stop_button.configure(state="normal" if can_stop else "disabled")

    def _browse(self):
        """只允许浏览现有工作簿，不在浏览时打开 Office。"""
        if self.busy:
            return
        path = filedialog.askopenfilename(parent=self.root, title="选择现有的 .xls 工作簿",
                                          filetypes=[("Excel 97-2003 工作簿", "*.xls")])
        if path:
            self.fields["file_path"].set(path)
            self.path_box.xview_moveto(1)

    def _refresh(self):
        """只响应手动刷新，枚举结果由主线程取走。"""
        if self.busy or self.offline:
            return
        self.port_names = None

        def scan():
            """枚举端口时不访问任何 Tk 变量或控件。"""
            try:
                ports = SerialPortManager().list_available_ports()
                self.port_names = [item["device"] for item in ports]
            except Exception as exc:
                log.error("刷新串口失败，请检查设备或手填端口：%s", exc)

        self.scanner = threading.Thread(target=scan, name="led-ports")
        self._controls()
        try:
            self.scanner.start()
        except RuntimeError as exc:
            self.scanner = None
            self._controls()
            log.error("无法启动串口枚举线程：%s", exc)

    def _settings(self):
        """只在用户保存或开始时校验表单与目标路径。"""
        fields = {name: var.get() for name, var in self.fields.items()}
        fields["parity"] = fields["parity"].split(" ", 1)[0]
        try:
            return Settings.parse(fields)
        except ValueError as exc:
            log.warning("参数有误：%s", exc)
            messagebox.showwarning("请核对设置", str(exc), parent=self.root)
            return None

    def _save(self):
        """保存用户设置，失败时保留当前输入。"""
        if self.busy or self.offline:
            return
        settings = self._settings()
        if settings is None:
            return
        try:
            settings.save(self.settings_path)
            log.info("设置已保存到 %s", self.settings_path)
        except (OSError, ValueError) as exc:
            log.error("保存设置失败：%s", exc)
            messagebox.showerror("保存设置失败", str(exc), parent=self.root)

    def _start(self):
        """为本次采集建立全新的连接、快照和停止信号。"""
        if self.busy or self.offline:
            return
        settings = self._settings()
        if settings is None or self.busy or self.offline:
            return
        port = SerialPortManager(settings.port, settings.baud_rate, settings.data_bits,
                                 settings.stop_bits, settings.parity, settings.timeout)
        writer = WPSExcelManager(settings.file_path, settings.sheet_name)
        self.session = Acquisition(port, writer)
        self.worker = threading.Thread(target=self.session.run, name="led-writer")
        self.stopping = False
        self.status = Status(phase="正在启动", serial="连接中")
        self._render(self.status)
        self.table.yview_moveto(0)
        self._controls()
        log.info("开始新一轮采集，%s → %s，工作表“%s”", settings.port, settings.file_path, settings.sheet_name)
        try:
            self.worker.start()
        except RuntimeError as exc:
            self.worker = self.session = None
            self.status = Status(phase="故障", error=f"无法启动写表线程：{exc}")
            log.error(self.status.error)
            self._render(self.status)
            self._controls()

    def _stop(self):
        """仅请求停止，窗口继续响应直到后台保存和释放完成。"""
        if self.worker is not None and not self.stopping:
            self.stopping = True
            self.session.stop()
            self._controls()
            self._render(self.session.snapshot())
            log.info("正在停止，请等待串口和工作簿收尾")

    def _close(self):
        """避免重复关闭，后台未结束前不销毁 Tk。"""
        if not self.closing:
            self.closing = True
            self._stop()
            self._controls()

    def _tab_changed(self, event):
        """切换数据来源时不把预览值带入采集。"""
        if self.closing:
            return
        self._controls()
        if self.offline:
            self._render(Status(phase="离线预览"))
            self._reset_preview()
        else:
            self._render(self.status)

    def _reset_preview(self):
        """清空旧预览，防止把已编辑的输入与旧结果对应。"""
        self._values(())
        self.preview_result.configure(text="只校验一帧的长度、帧头和 CRC。", fg=MUTED)

    def _hex_changed(self, event):
        """输入发生变化时撤销上次校验结果。"""
        if self.hex_input.edit_modified():
            self.hex_input.edit_modified(False)
            if self.offline:
                self._reset_preview()

    def _demo(self):
        """一键填入并校验合成帧。"""
        if not self.offline or self.busy:
            return
        self.hex_input.delete("1.0", "end")
        self.hex_input.insert("1.0", demo_hex())
        self._preview()

    def _preview(self):
        """严格校验，结果仅更新控件，不创建采集任务。"""
        if not self.offline or self.busy:
            return
        self.hex_input.edit_modified(False)
        try:
            values = parse_preview_hex(self.hex_input.get("1.0", "1.0 + 4097 chars"))
        except ValueError as exc:
            self._values(())
            self.preview_result.configure(text=str(exc), fg=RED)
            log.warning("离线校验失败：%s", exc)
            return
        self._values(values)
        self.table.yview_moveto(0)
        self.preview_result.configure(text=f"校验通过，共 {len(values)} 项。仅供预览，未写入表格。", fg=TEAL)
        log.info("离线帧校验通过，已预览 %d 项，未写入表格", len(values))

    def _values(self, values):
        """保持行号、滚动位置和选中行，仅更新发生变化的数值。"""
        if values == self.last_values:
            return
        for index in range(VALUE_COUNT):
            if values and self.last_values and values[index] == self.last_values[index]:
                continue
            self.table.set(str(index), "value", value_text(values[index]) if values else DASH)
        self.last_values = values

    def _render(self, status):
        """显示当前模式、实时连接状态和同一份快照中的指标。"""
        offline = self.offline
        retrying = ("重连" in status.serial or "重连" in status.office or status.office == "写入失败")
        if offline:
            bg, fg = "#FFF0CC", AMBER
        elif status.error:
            bg, fg = "#FFE2DE", RED
        elif retrying:
            bg, fg = "#FFF0CC", AMBER
        elif status.phase == "采集中":
            bg, fg = "#B5F0DE", "#065948"
        else:
            bg, fg = "#D8E8EF", DARK
        phase = "正在重试" if retrying and status.phase == "采集中" else status.phase
        self.badge.configure(text=f"●  {phase}", fg=fg, bg=bg)
        duration = (status.ended or time.monotonic()) - status.started if status.started else 0
        self.rendered_second = int(duration)
        numbers = (elapsed(duration), str(status.frames), str(status.crc_errors),
                   clock_text(status.received), clock_text(status.written))
        for label, text in zip(self.metrics, numbers):
            label.configure(text=DASH if offline else text)
        self.metrics[2].configure(fg=RED if status.crc_errors else INK)
        self.data_title.configure(text="离线预览" if offline else f"采集数据  ·  {VALUE_COUNT} 项")
        links = f"串口  {status.serial}    表格  {status.office}"
        self.link_state.configure(text="未连接设备  ·  不写表" if offline else links,
                                  fg=AMBER if offline or retrying else MUTED)
        hint = "请查看错误详情" if status.error else f"已写入 {status.writes} 次"
        self.log_hint.configure(text="离线模式" if offline else hint, fg=RED if status.error else MUTED)
        self._values(status.values)

    def _append_logs(self):
        """分批显示新日志，保留最近的固定行数。"""
        records = self.handler.drain()
        if not records:
            return
        box = self.log_box
        follow = box.yview()[1] >= 0.999
        box.configure(state="normal")
        for level, text in records:
            tag = "error" if level >= logging.ERROR else "warning" if level >= logging.WARNING else "info"
            box.insert("end", text + "\n", tag)
        excess = int(box.index("end-1c").split(".")[0]) - 1 - LOG_LINES
        if excess > 0:
            box.delete("1.0", f"{excess + 1}.0")
        if follow:
            box.see("end")
        box.configure(state="disabled")

    def _sync_workers(self):
        """先确认线程是否结束，再读取最终状态，避免展示滞后快照。"""
        if self.scanner is not None and not self.scanner.is_alive():
            self.scanner = None
            if self.port_names is not None:
                self.port_box.configure(values=self.port_names)
                if self.port_names:
                    log.info("可用串口：%s，请在下拉框选择", "、".join(self.port_names))
                else:
                    log.warning("未发现串口，可检查设备或手动输入端口名")
            self._controls()
        if self.worker is None:
            return
        done = not self.worker.is_alive()
        current = self.session.snapshot()
        if (not done and current == self.status
                and int(time.monotonic() - current.started) == self.rendered_second):
            return
        self.status = current
        if done:
            if not self.status.ended:
                self.status.phase = "故障"
                self.status.error = "后台任务意外结束，请检查日志和工作簿"
                self.status.ended = time.monotonic()
                log.error(self.status.error)
            self.worker = self.session = None
            self.stopping = False
            self._controls()
            if self.closing and self.status.error:
                messagebox.showerror("采集收尾时出现错误", self.status.error, parent=self.root)
        self._render(self.status)

    def _poll(self):
        """主线程定时取一次状态，不积压帧通知或逐帧操作控件。"""
        try:
            self._sync_workers()
            self._append_logs()
        finally:
            if self.closing and self.worker is None and self.scanner is None:
                self.root.destroy()
            else:
                self.root.after(200 if self.busy else 500, self._poll)

    def _callback_error(self, kind, exc, traceback):
        """记录事件回调异常，避免无控制台启动时故障不可见。"""
        text = f"界面处理失败：{kind.__name__}：{exc}"
        log.error(text)
        messagebox.showerror("界面错误", text, parent=self.root)


def main():
    """启动窗口并在退出后关闭日志文件。"""
    directory = user_directory()
    handler = GuiLog(directory / "LED_data.log")
    logger = logging.getLogger("led")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    logger.addHandler(handler)
    try:
        root = tk.Tk()
        LedApp(root, directory, handler)
        root.mainloop()
    finally:
        logger.removeHandler(handler)
        handler.close()


if __name__ == "__main__":
    main()
