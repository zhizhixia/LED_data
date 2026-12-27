"""管理页控件与布局，图像控件、主题和滚动区域沿用预览版。"""

import tkinter as tk
from tkinter import ttk

from display_preview.render import LAYOUT
from display_preview.settings import FIELDS
from display_preview.widgets import AMBER, CARD, DARK, INK, MUTED, RED, TEAL, Picture, Theme, WorkArea
from led_log import LOG_LINES

PORTS = tuple(f"COM{i}" for i in range(1, 17))
BAUD_RATES = (1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600)


class Panel:
    """把管理操作交给主线程控制器，输出窗口只使用 Picture。"""

    def __init__(self, root, actions):
        """按当前桌面大小布置采集、预览和校准控件。"""
        self.theme = Theme(root)
        self._styles(root)
        self.actions = actions
        self.page = WorkArea(root).page
        self.page.columnconfigure(0, weight=1)
        self.page.rowconfigure(1, weight=1)
        self.port = tk.StringVar(root)
        self.baud = tk.StringVar(root)
        self.fields = {name: tk.StringVar(root) for name in FIELDS}
        self.grid = tk.BooleanVar(root)
        self.topmost = tk.BooleanVar(root)
        self._header()
        self._preview()
        self._calibration()
        self._footer()
        root.update_idletasks()
        p = self.theme.px
        sw, sh = actions.screen()
        width = max(1, min(sw - p(32), max(p(1120), self.page.winfo_reqwidth())))
        height = min(self.theme.available, max(p(690), self.page.winfo_reqheight()))
        root.geometry(f"{width}x{height}+{max(0, (sw-width)//2)}+{max(0, (sh-height)//4)}")
        root.minsize(min(width, p(740)), min(height, p(440)))

    def _styles(self, root):
        """深色栏突出可用的主操作，锁定时仍能读清本轮参数。"""
        style = ttk.Style(root)
        style.configure("Start.TButton", background="#81E7CE", foreground=DARK)
        style.configure("Stop.TButton", background="#FFE9E6", foreground=RED)
        for name, hover in (("Start.TButton", "#A2F2DF"), ("Stop.TButton", "#FFD5CF"),
                            ("Refresh.TButton", "#CDE6E2")):
            style.map(name, background=[("disabled", "#30525C"), ("active", hover)],
                      foreground=[("disabled", "#C0D3D7")])
        style.configure("TCombobox", arrowsize=self.theme.px(16), arrowcolor=DARK)
        style.map("TCombobox", fieldbackground=[("disabled", "#DFEBEC")],
                  foreground=[("disabled", DARK)])
        style.configure("Apply.TButton", background="#C9ECE5", foreground="#075B50")
        style.configure("Save.TButton", foreground=TEAL)

    def _label(self, parent, text, size=14, bold=False, color=INK, **options):
        """让各区域的文本沿用所在面板背景和统一字体。"""
        return tk.Label(parent, text=text, bg=parent["bg"], fg=color, bd=0,
                        font=self.theme.font(size, bold), padx=0, pady=0, **options)

    @staticmethod
    def _button(parent, text, command, style="TButton"):
        """按文字和主题间距确定按钮大小。"""
        return ttk.Button(parent, text=text, command=command, width=0, style=style)

    def _header(self):
        """预设与手填共用输入框，只有刷新按钮触发系统枚举。"""
        p = self.theme.px
        bar = tk.Frame(self.page, bg=DARK, padx=p(16), pady=p(10))
        bar.grid(row=0, column=0, sticky="ew")
        self._label(bar, "LED", 19, True, "#95E6D4").pack(side="left")
        self._label(bar, "集控室实采直显", 18, True, CARD).pack(side="left", padx=(p(8), p(24)))
        controls = tk.Frame(bar, bg=DARK)
        controls.pack(side="left", expand=True, fill="x")
        line = tk.Frame(controls, bg=DARK)
        line.pack(fill="x")

        def combo(title, variable, width, choices):
            """保留原生方向键、回车和下拉列表滚动，阻止收起时误滚。"""
            self._label(line, title, bold=True, color=CARD).pack(side="left", padx=(0, p(7)))
            # 为手填值和上次保存值各留一行，避免选中项把前面的预设挤出首屏。
            box = ttk.Combobox(line, width=width, textvariable=variable, height=len(choices) + 2,
                               font=self.theme.font(15), state="normal")
            box.bind("<MouseWheel>", lambda event: "break")
            box.pack(side="left")
            return box

        self.port_box = combo("串口", self.port, 10, PORTS)
        self.refresh = self._button(line, "刷新串口", self.actions.refresh_ports, "Refresh.TButton")
        self.refresh.bind("<Double-Button-1>", lambda event: "break")
        self.refresh.pack(side="left", padx=(p(6), p(20)))
        self.baud_box = combo("波特率", self.baud, 11, BAUD_RATES)
        self.entries = (self.port_box, self.baud_box)
        self._label(line, "8N1", color="#BFDBDF").pack(side="left", padx=p(10))
        self.start = self._button(line, "开始采集", self.actions.start, "Start.TButton")
        self.stop = self._button(line, "停止采集", self.actions.stop, "Stop.TButton")
        self.stop.pack(side="right")
        self.start.pack(side="right", padx=p(8))
        self.hint = self._label(controls, "", 13, width=1, anchor="w")
        self.hint.pack(fill="x", pady=(p(5), 0))
        self.lock(False)

    def port_options(self, detected, port, saved):
        """检测到串口时只列本机结果，否则提供预设，始终保留输入框原值。"""
        ports = detected or tuple(dict.fromkeys(filter(None, (*PORTS, port, saved))))
        self.port_box.configure(values=ports)

    def baud_options(self, baud, saved):
        """保留非标准速率，包括恢复默认前已保存的速率。"""
        rates = set(BAUD_RATES) | {baud, saved}
        self.baud_box.configure(values=tuple(map(str, sorted(rates))))

    def serial_hint(self, message, error=False, field=None):
        """在对应参数旁提示，校验失败时选中错误输入，便于直接重填。"""
        self.hint.configure(text=message, fg="#FFB8AD" if error else "#C2E3E3")
        if field is not None:
            field.focus_set()
            field.selection_range(0, "end")

    def lock(self, running, stopping=False, scanning=False):
        """停止收尾也不允许编辑或启动下一轮。"""
        for widget in (*self.entries, self.start):
            widget.configure(state="disabled" if running else "normal")
        self.stop.configure(state="normal" if running and not stopping else "disabled")
        self.refresh.configure(state="disabled" if running or scanning else "normal",
                               text="正在刷新" if scanning else "刷新串口")

    def _card(self, row):
        """创建与其他区域对齐的白底面板。"""
        p = self.theme.px
        pane = tk.Frame(self.page, bg=CARD, padx=p(14), pady=p(9))
        pane.grid(row=row, column=0, sticky="nsew", padx=p(14), pady=(p(8), 0))
        return pane

    def _preview(self):
        """固定整屏预览在上，剩余高度全部留给分区。"""
        p = self.theme.px
        pane = self._card(1)
        heading = tk.Frame(pane, bg=CARD)
        heading.pack(fill="x", pady=(0, p(8)))
        self._label(heading, "整屏预览", 16, True).pack(side="left")
        self._label(heading, "6144 × 256    /    24∶1", color=MUTED).pack(side="left", padx=p(16))
        self.cadence = self._label(heading, "待机", 15, True, MUTED, width=1, anchor="e")
        self.cadence.pack(side="right", fill="x", expand=True)
        self.strip = Picture(pane, p(54))
        self.strip.pack(fill="x")
        row = tk.Frame(pane, bg=CARD)
        row.pack(fill="x", pady=p(10))
        self._label(row, "分区放大", 16, True).pack(side="left")
        tabs = tk.Frame(row, bg=CARD)
        tabs.pack(side="left", fill="x", expand=True, padx=(p(12), 0))
        self.tabs = {name: self._button(tabs, name, lambda key=name: self.actions.select_region(key))
                     for name in LAYOUT.regions}
        tabs.configure(height=max(button.winfo_reqheight() for button in self.tabs.values()))
        tabs.bind("<Configure>", self._align)
        self.detail = Picture(pane, p(124))
        self.detail.pack(fill="both", expand=True)

    def _align(self, event):
        """整除余量分配到两侧，五个按钮的像素宽度严格相等。"""
        gap = self.theme.px(6)
        count = len(self.tabs)
        width, rest = divmod(max(count, event.width - gap * (count - 1)), count)
        for i, button in enumerate(self.tabs.values()):
            button.place(x=rest // 2 + i * (width + gap), y=0, width=width, height=event.height)

    def _calibration(self):
        """沿用原校准字段和同一套默认值、边界。"""
        p = self.theme.px
        app = self.actions
        pane = self._card(2)
        heading = tk.Frame(pane, bg=CARD)
        heading.pack(fill="x")
        self._label(heading, "输出校准", 16, True).pack(side="left")
        width, height = app.screen()
        self._label(heading, f"当前桌面 {width} × {height} px", color=MUTED).pack(
            side="left", padx=p(16))
        self._button(heading, "等比居中", app.fit).pack(side="left", padx=(0, p(6)))
        self._button(heading, "铺满桌面", lambda: app.fit(fill=True)).pack(side="left")
        ttk.Checkbutton(heading, text="窗口置顶", variable=self.topmost).pack(side="right")
        ttk.Checkbutton(heading, text="校准网格与边框", variable=self.grid, command=app.apply).pack(
            side="right", padx=p(16))
        line = tk.Frame(pane, bg=CARD)
        line.pack(fill="x", pady=p(9))
        for name, title in FIELDS.items():
            self._label(line, title).pack(side="left")
            entry = ttk.Entry(line, textvariable=self.fields[name], width=6,
                              justify="right", font=self.theme.font())
            entry.pack(side="left", fill="x", expand=True, padx=p(6))
            entry.bind("<Return>", app.apply)
            self._label(line, "%" if name == "scale" else "px", 13, color=MUTED).pack(
                side="left", padx=(0, p(14)))
        self._button(line, "应用校准", app.apply, "Apply.TButton").pack(side="right")
        actions = tk.Frame(pane, bg=CARD)
        actions.pack(fill="x")
        self.status = self._label(actions, "", width=1, anchor="w")
        self.status.pack(side="left", fill="x", expand=True)
        self._button(actions, "恢复默认", app.reset).pack(side="left", padx=p(8))
        self._button(actions, "重载设置", app.reload).pack(side="left")
        self.changes = self._label(actions, "", 13, True, AMBER, width=15, anchor="e")
        self.changes.pack(side="left", padx=p(10))
        self._button(actions, "保存设置", app.save, "Save.TButton").pack(side="right")

    def _footer(self):
        """两行可回看的会话记录，不占用 LED 画面。"""
        p = self.theme.px
        bar = self._card(3)
        bar.grid_configure(pady=p(8))
        self._button(bar, "开启输出   F11", self.actions.toggle_output, "Output.TButton").pack(
            side="right", padx=(p(16), 0))
        self._label(bar, "Esc / F11 / 双击返回", color=MUTED).pack(side="right", padx=(p(12), 0))
        self._label(bar, "运行记录", 14, True).pack(side="left", padx=(0, p(12)))
        self.history = tk.Text(bar, height=2, width=1, font=self.theme.font(13),
                               bg=CARD, fg=MUTED, relief="flat", wrap="char")
        self.history.insert("end", "暂无记录")
        self.history.configure(state="disabled")
        self.empty_history = True
        scroll = ttk.Scrollbar(bar, command=self.history.yview)
        self.history.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.history.pack(side="left", fill="both", expand=True)

    def notice(self, message, error=False):
        """校准与配置的反馈不覆盖采集新鲜度。"""
        self.status.configure(text=message, fg=RED if error else MUTED)

    def append(self, messages):
        """控件自身也限长，避免长时间运行积压历史文本。"""
        if not messages:
            return
        box = self.history
        follow = self.empty_history or box.yview()[1] >= 1
        box.configure(state="normal")
        if self.empty_history:
            box.delete("1.0", "end")
            self.empty_history = False
        else:
            box.insert("end", "\n")
        box.insert("end", "\n".join(messages))
        box.delete("1.0", f"end - {LOG_LINES} lines linestart")
        if follow:
            box.see("end-1c")
        box.configure(state="disabled")
