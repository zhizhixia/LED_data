"""单一活动桌面的像素校准和本地设置。"""

import json
import os
import tempfile
from dataclasses import asdict, dataclass
from math import isqrt
from pathlib import Path

from .render import SIZE, fit_size

MAX_WIDTH = 16384
MAX_HEIGHT = 4320
MAX_PIXELS = 3840 * 2304
MAX_BYTES = 8192
FIELDS = {"width": "宽度", "height": "高度", "x": "左偏移", "y": "上偏移", "scale": "字号"}


@dataclass(frozen=True)
class Settings:
    """校准矩形使用当前桌面左上角作为原点。"""

    width: int
    height: int
    x: int
    y: int
    scale: int = 100
    topmost: bool = True
    grid: bool = False

    @classmethod
    def defaults(cls, screen: tuple[int, int]) -> "Settings":
        """默认保持设计比例，在当前桌面居中。"""
        sw, sh = screen
        # 超宽桌面即使没有越界，也可能超过单张输出的总像素上限。
        safe_height = isqrt(MAX_PIXELS * SIZE[1] // SIZE[0])
        width, height = fit_size(SIZE, (min(sw, MAX_WIDTH), min(sh, MAX_HEIGHT, safe_height)))
        return cls(width, height, (sw - width) // 2, (sh - height) // 2)

    @classmethod
    def parse(cls, data: object, screen: tuple[int, int], *, form: bool = False) -> "Settings":
        """表单接受十进制数字，配置文件严格检查整数和布尔类型。"""
        if not isinstance(data, dict) or data.keys() != set(FIELDS) | {"topmost", "grid"}:
            raise ValueError("设置字段不完整或版本不匹配。")
        numbers = {}
        for key, label in FIELDS.items():
            value = data[key]
            if form and isinstance(value, str):
                value = value.strip()
                if not (1 <= len(value) <= 6 and value.isascii() and value.isdecimal()):
                    raise ValueError(f"{label}请填写非负整数，最多 6 位。")
                value = int(value)
            if type(value) is not int:
                raise ValueError(f"{label}须为整数。")
            numbers[key] = value
        if type(data["topmost"]) is not bool or type(data["grid"]) is not bool:
            raise ValueError("置顶或网格开关无效。")
        result = cls(**numbers, topmost=data["topmost"], grid=data["grid"])
        result.check(screen)
        return result

    def check(self, screen: tuple[int, int]) -> None:
        """分配输出图像前检查矩形、字号和总像素数。"""
        sw, sh = screen
        if not 240 <= self.width <= MAX_WIDTH or not 10 <= self.height <= MAX_HEIGHT:
            raise ValueError(f"宽度范围 240–{MAX_WIDTH}，高度范围 10–{MAX_HEIGHT} 像素。")
        if self.width * self.height > MAX_PIXELS:
            raise ValueError(f"输出超过 {MAX_PIXELS:,} 像素，请减小宽度或高度。")
        if min(self.x, self.y) < 0 or self.x + self.width > sw or self.y + self.height > sh:
            raise ValueError(f"输出超出当前桌面 {sw} × {sh}，请减小尺寸或偏移。")
        if not 70 <= self.scale <= 120:
            raise ValueError("字号缩放须在 70% 到 120% 之间。")


def settings_path() -> Path | None:
    """缺少本地应用目录时禁止向当前目录回退写入。"""
    base = os.environ.get("LOCALAPPDATA", "")
    if not base or not Path(base).is_absolute():
        return None
    return Path(base) / "LED_data_Display" / "settings.json"


def load_settings(path: Path | None, screen: tuple[int, int]) -> tuple[Settings, str]:
    """损坏或越界时使用默认值并返回行内提示，不改写源文件。"""
    default = Settings.defaults(screen)
    if path is None:
        return default, "本地应用目录不可用，已使用默认值。"
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("设置文件过大。")
        return Settings.parse(json.loads(raw.decode("utf-8")), screen), "已载入保存的设置。"
    except FileNotFoundError:
        return default, "尚无已保存的设置，使用等比居中。"
    except (OSError, ValueError, RecursionError) as exc:
        return default, f"读取设置失败，已恢复默认值。{exc}"


def save_settings(path: Path | None, settings: Settings, screen: tuple[int, int]) -> None:
    """先在同一目录完整写入，再原子替换。写入错误由管理窗报告。"""
    if path is None:
        raise OSError("本地应用目录不可用，无法保存。")
    data = asdict(settings)
    Settings.parse(data, screen)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix="settings-", suffix=".tmp", delete=False
    )
    try:
        with temporary:
            json.dump(data, temporary, ensure_ascii=False, indent=2)
        os.replace(temporary.name, path)
    finally:
        Path(temporary.name).unlink(missing_ok=True)
