"""管理窗口的颜色、可滚动容器和共用图像控件。"""

import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageTk

from .render import fit_size

BG = "#EDF3F4"
CARD = "#FFFFFF"
INK = "#142F37"
MUTED = "#48636D"
DARK = "#103641"
TEAL = "#007668"
AMBER = "#924D0D"
RED = "#AF3029"
FONT = "Microsoft YaHei UI"


class PreviewRoot(tk.Tk):
    """独立启动，不加载用户目录中的 Tk 启动脚本。"""

    def readprofile(self, baseName, className):
        """离线展示无需个人 Tk 配置。"""
        return


class Theme:
    """按屏幕像素和当前 DPI 设置字号与间距。"""

    def __init__(self, root: tk.Tk):
        """在低分辨率桌面限制控件放大倍率。"""
        dpi = root.winfo_fpixels("1i") / 96
        # 为 Windows 标题栏、边框和任务栏预留当前 DPI 下的空间。
        self.available = max(120, root.winfo_screenheight() - round(100 * dpi))
        self.factor = max(0.85, min(dpi, root.winfo_screenwidth() / 1050,
                                    self.available / 625, 2.5))
        p = self.px
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(".", font=self.font(), background=CARD, foreground=INK)
        for name, bg, fg, hover in (
            ("TButton", "#E3EFEE", "#15574F", "#CDE6E2"),
            ("Primary.TButton", TEAL, CARD, "#005E54"),
            ("Output.TButton", TEAL, CARD, "#005E54"),
        ):
            large = name == "Output.TButton"
            style.configure(name, background=bg, foreground=fg, borderwidth=0,
                            font=self.font(16 if large else 14, True),
                            padding=(p(18), p(10)) if large else (p(10), p(6)))
            style.map(name, background=[("active", hover)])
        for name in ("TEntry", "TCombobox"):
            style.configure(name, padding=p(5), bordercolor="#ADC3C8", fieldbackground=CARD)
            style.map(name, fieldbackground=[("readonly", CARD)], bordercolor=[("focus", TEAL)])
        style.map("TCheckbutton", background=[("active", BG)])
        root.option_add("*TCombobox*Listbox.font", self.font())

    def px(self, pixels: int) -> int:
        """把设计像素换算为控件像素。"""
        return round(self.factor * pixels)

    def font(self, pixels: int = 14, bold: bool = False) -> tuple:
        """使用负数指定像素字号，避免重复应用 DPI。"""
        return FONT, -self.px(pixels), "bold" if bold else "normal"


class WorkArea(tk.Canvas):
    """正常尺寸下填满窗口，小屏时提供滚动条以访问所有操作。"""

    def __init__(self, root: tk.Tk):
        """将整页放进一个可缩放视口。"""
        super().__init__(root, bg=BG, highlightthickness=0, width=1, height=1)
        self.page = tk.Frame(self, bg=BG)
        self.item = self.create_window(0, 0, anchor="nw", window=self.page)
        self.vertical = ttk.Scrollbar(root, orient="vertical", command=self.yview)
        self.horizontal = ttk.Scrollbar(root, orient="horizontal", command=self.xview)
        self.configure(yscrollcommand=self.vertical.set, xscrollcommand=self.horizontal.set)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        self.grid(row=0, column=0, sticky="nsew")
        root.bind("<Configure>", self._layout)
        root.bind("<MouseWheel>", self._scroll)

    def _layout(self, event):
        """根据页面实际最小尺寸决定是否需要滚动条。"""
        if event.widget is not self.master:
            return
        width, height = event.width, event.height
        min_w, min_h = self.page.winfo_reqwidth(), self.page.winfo_reqheight()
        bar_w, bar_h = self.vertical.winfo_reqwidth(), self.horizontal.winfo_reqheight()
        need_y = height < min_h or (width < min_w and height - bar_h < min_h)
        if need_y:
            self.vertical.grid(row=0, column=1, sticky="ns")
            width -= bar_w
        else:
            self.vertical.grid_remove()
        if width < min_w:
            self.horizontal.grid(row=1, column=0, sticky="ew")
            height -= bar_h
        else:
            self.horizontal.grid_remove()
        width, height = max(width, min_w), max(height, min_h)
        self.itemconfigure(self.item, width=width, height=height)
        self.configure(scrollregion=(0, 0, width, height))

    def _scroll(self, event):
        """只在管理窗口内滚动。"""
        if self.vertical.winfo_ismapped() and not isinstance(event.widget, ttk.Combobox):
            self.yview_scroll(-int(event.delta / 120), "units")


class Picture(tk.Canvas):
    """在黑底画布内保留单个 Tk 图像对象。"""

    def __init__(self, parent, height: int = 1):
        """画面区域不使用控件边框。"""
        super().__init__(parent, width=1, height=height, bg="black", bd=0, highlightthickness=0)
        self.item = self.create_image(0, 0, anchor="nw")
        self.photo = None

    def show(self, image: Image.Image, output_size: tuple[int, int] | None = None):
        """管理窗保持比例，只有输出窗使用经校验的独立宽高。"""
        if output_size is None:
            width, height = self.winfo_width(), self.winfo_height()
            size = fit_size(image.size, (min(width, 8192), min(height, 1024)))
        else:
            width, height = size = output_size
        if image.size != size:
            image = image.resize(size, Image.Resampling.LANCZOS)
        photo = ImageTk.PhotoImage(image, master=self)
        self.coords(self.item, (width - size[0]) // 2, (height - size[1]) // 2)
        self.itemconfigure(self.item, image=photo)
        self.photo = photo
