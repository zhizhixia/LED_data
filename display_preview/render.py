"""6144 × 256 逻辑画布。所有坐标使用左闭右开的像素矩形。"""

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .model import CLOCK, CLOCK_KEYS, CLOCK_WIDTH, GROUPS, INVALID, ROWS

SIZE = (6144, 256)
BLACK = "#000000"
RED = "#FF0000"
GOLD = "#FFC000"
GRID = "#00DFE8"
Box = tuple[int, int, int, int]

# 分别指定设计字号和墨迹高度（像素）。时钟占三行，字号并不随行高等比增加。
# 数值以数字和拉丁字母为主，按原屏比例留上下边距，不拉高到汉字高度。
CLOCK_TEXT = (54, 54)
TITLE_TEXT = (54, 48)
LABEL_TEXT = (48, 48)
VALUE_TEXT = (48, 41)


@dataclass(frozen=True)
class Layout:
    """分区、动态格、固定文字和外框，均由相同列宽与行高推算。"""

    regions: dict[str, Box]
    cells: dict[str, Box]
    labels: list[tuple[Box, str, str]]
    borders: list[tuple[Box, int]]


def _layout() -> Layout:
    """累计相对列宽后再取整，确保最后一列精确到达画布右端。"""
    width, height = SIZE
    total = CLOCK_WIDTH + sum(group.gap + sum(group.widths) for group in GROUPS)

    def x(weight: int) -> int:
        """将累计权重变为横坐标。"""
        return round(weight * width / total)

    def row_box(left: int, right: int, index: int, count: int = 4) -> Box:
        """等分行高，保证相邻行共享边界。"""
        return left, round(index * height / count), right, round((index + 1) * height / count)

    position = CLOCK_WIDTH
    layout = Layout(
        {CLOCK: (0, 0, x(position), height)},
        {key: row_box(0, x(position), i, 3) for i, key in enumerate(CLOCK_KEYS)},
        [], [],
    )
    for group in GROUPS:
        position += group.gap
        edges = [x(position)]
        for weight in group.widths:
            position += weight
            edges.append(x(position))
        bounds = (edges[0], 0, edges[-1], height)
        layout.regions[group.name] = bounds
        layout.borders.append((bounds, edges[1]))
        for i, text in enumerate(group.title):
            layout.labels.append((row_box(edges[0], edges[1], i), text, RED))
        for j, (column, metrics) in enumerate(group.columns.items()):
            left, middle, right = edges[1 + 2 * j:4 + 2 * j]
            for i, (row, metric) in enumerate(zip(ROWS, metrics, strict=True)):
                layout.labels.append((row_box(left, middle, i), metric.label + ":", GOLD))
                layout.cells[f"{column}{row}"] = row_box(middle, right, i)
    return layout


LAYOUT = _layout()


@lru_cache(maxsize=8)
def _font(size: int) -> ImageFont.FreeTypeFont:
    """只查找系统字体目录，优先使用宋体。"""
    folder = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Fonts"
    errors = []
    for name in ("simsun.ttc", "msyh.ttc", "msyh.ttf", "Deng.ttf", "simhei.ttf", "simfang.ttf"):
        path = folder / name
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size)
            except OSError as exc:
                errors.append(f"{name} {exc}")
    raise OSError("无法加载系统中文字体，请检查宋体或微软雅黑。" + " ".join(errors))


def _missing_cube(font: ImageFont.FreeTypeFont) -> bool:
    """区分真正的上标三、空白和字体的缺字符号。"""
    glyph = font.getmask("³")
    return not glyph.getbbox() or bytes(glyph) == bytes(font.getmask("\U0010ffff"))


def _text_mask(text: str, font: ImageFont.FreeTypeFont) -> Image.Image:
    """生成单行文字；部分系统黑体、仿宋缺少上标三，缺字时用同字体小号数字上移。"""
    substitute = "³" in text and _missing_cube(font)
    line = text.replace("³", " ") if substitute else text
    left, top, right, bottom = font.getbbox(line, stroke_width=1)
    mask = Image.new("L", (right - left, bottom - top))
    draw = ImageDraw.Draw(mask)
    draw.text((-left, -top), line, fill=255, font=font, stroke_width=1)
    if substitute:
        small = _font(round(font.size * 0.6))
        for index, char in enumerate(text):
            if char == "³":
                x = round(font.getlength(line[:index])) - left
                draw.text((x, 1), "3", anchor="lt", fill=255, font=small, stroke_width=1)
    return mask


def _text(image: Image.Image, box: Box, text: str, color: str, scale: int,
          dimensions: tuple[int, int]) -> None:
    """先按墨迹边界居中，长数字只压缩宽度，保留四周黑边。"""
    x0, y0, x1, y1 = box
    height = y1 - y0
    font_size, ink_size = dimensions
    font = _font(round(font_size * scale / 100))
    mask = _text_mask(text, font)
    mask = mask.crop(mask.getbbox())
    ink_width = min(mask.width, x1 - x0 - 14)
    ink_height = min(height - 10, round(ink_size * scale / 100), round(mask.height * 1.35))
    if mask.size != (ink_width, ink_height):
        mask = mask.resize((ink_width, ink_height), Image.Resampling.LANCZOS)
    x = (x0 + x1 - ink_width) // 2
    y = (y0 + y1 - ink_height) // 2
    image.paste(color, (x, y, x + ink_width, y + ink_height), mask)


def _grid_mask() -> Image.Image:
    """构造校准外边框、等距纵线和四排水平参考线。"""
    width, height = SIZE
    mask = Image.new("L", SIZE)
    draw = ImageDraw.Draw(mask)
    draw.rectangle((0, 0, width - 1, height - 1), outline=255, width=4)
    for x in range(height, width, height):
        draw.line((x, 0, x, height - 1), fill=255, width=2)
    for y in range(64, height, 64):
        draw.line((0, y, width - 1, y), fill=255, width=2)
    return mask


class DisplayRenderer:
    """保留一张静态底图、一张当前画面和最近一帧文字。"""

    def __init__(self, scale: int = 100, grid: bool = False):
        """字号或校准模式改变时重建静态层。"""
        if not 70 <= scale <= 120:
            raise ValueError("字号缩放须在 70% 到 120% 之间。")
        self.scale = scale
        self.grid = grid
        self._overlay = _grid_mask() if grid else None
        self._base = Image.new("RGB", SIZE, BLACK)
        draw = ImageDraw.Draw(self._base)
        for (left, top, right, bottom), divider in LAYOUT.borders:
            draw.rectangle((left, top, right - 1, bottom - 1), outline=GOLD, width=2)
            draw.line((divider, top, divider, bottom - 1), fill=GOLD, width=2)
        for box, label, color in LAYOUT.labels:
            _text(self._base, box, label, color, scale, TITLE_TEXT if color == RED else LABEL_TEXT)
        if grid:
            self._base.paste(GRID, (0, 0, *SIZE), self._overlay)
        self._image = self._base.copy()
        self._previous: dict[str, str] = {}

    def render(self, frame: dict[str, str]) -> Image.Image:
        """更新变化格并返回复用的逻辑画布。需保留历史画面时调用方使用 copy()。"""
        for key, box in LAYOUT.cells.items():
            text = frame.get(key)
            if not isinstance(text, str) or not text.strip() or len(text) > 512:
                text = INVALID
            if self._previous.get(key) == text:
                continue
            self._image.paste(self._base.crop(box), box)
            _text(self._image, box, text, RED, self.scale, CLOCK_TEXT if key in CLOCK_KEYS else VALUE_TEXT)
            if self._overlay is not None:
                self._image.paste(GRID, box, self._overlay.crop(box))
            self._previous[key] = text
        return self._image


def fit_size(source: tuple[int, int], bounds: tuple[int, int]) -> tuple[int, int]:
    """等比缩放到给定范围，用于整屏预览和分区放大。"""
    width, height = source
    factor = min(bounds[0] / width, bounds[1] / height)
    return max(1, round(width * factor)), max(1, round(height * factor))
