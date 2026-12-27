"""直显版独立保存串口与单桌面校准参数。"""

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
import tempfile

from display_preview.settings import MAX_BYTES, Settings
from port import SERIAL_CONFIG


def settings_path() -> Path | None:
    """无法确定本地应用目录时不回退到程序目录。"""
    base = Path(os.environ.get("LOCALAPPDATA", ""))
    return base / "LED_data_Live" / "settings.json" if base.is_absolute() else None


@dataclass(frozen=True)
class SerialSettings:
    """只开放端口和波特率，其余由原串口管理器从配置读取。"""

    port: str = SERIAL_CONFIG["port"]
    baud_rate: int = SERIAL_CONFIG["baud_rate"]

    @staticmethod
    def port_name(value) -> str:
        """枚举、手填和存档共用同一范围，无效的设备名不进入下拉列表。"""
        name = value.strip().upper() if isinstance(value, str) else ""
        if re.fullmatch(r"COM[1-9][0-9]{0,4}", name) and int(name[3:]) <= 65535:
            return name
        return ""

    @classmethod
    def parse(cls, port, baud_rate, *, form=False) -> "SerialSettings":
        """表单只接受十进制数字，存档须使用整数。"""
        name = cls.port_name(port)
        if not name:
            raise ValueError("串口请填 COM1 至 COM65535，例如 COM6。")
        if form and isinstance(baud_rate, str) and re.fullmatch(r"[0-9]{1,10}", baud_rate.strip()):
            baud_rate = int(baud_rate)
        if type(baud_rate) is not int or not 1 <= baud_rate <= 0xFFFFFFFF:
            raise ValueError("波特率请填 1 至 4294967295 的整数。")
        return cls(name, baud_rate)


@dataclass(frozen=True)
class LiveSettings:
    """两类设置共用一个文件，一次完整保存。"""

    serial: SerialSettings
    display: Settings

    @classmethod
    def defaults(cls, screen):
        """使用项目串口默认值和预览版等比居中尺寸。"""
        return cls(SerialSettings(), Settings.defaults(screen))

    @classmethod
    def parse(cls, data, screen):
        """存档不接受缺项或未知字段，屏幕尺寸按本次桌面检查。"""
        if not isinstance(data, dict) or data.keys() != {"serial", "display"}:
            raise ValueError("设置文件格式不正确。")
        serial = data["serial"]
        if not isinstance(serial, dict) or serial.keys() != {"port", "baud_rate"}:
            raise ValueError("串口设置不完整或版本不符。")
        return cls(SerialSettings.parse(**serial), Settings.parse(data["display"], screen))

    @classmethod
    def load(cls, path, screen):
        """没有存档时返回默认值，其他读取错误交给界面提示。"""
        if path is None:
            raise OSError("本地应用目录不可用。")
        try:
            with path.open("rb") as stream:
                raw = stream.read(MAX_BYTES + 1)
        except FileNotFoundError:
            return cls.defaults(screen)
        if len(raw) > MAX_BYTES:
            raise ValueError("设置文件过大。")
        return cls.parse(json.loads(raw.decode("utf-8")), screen)

    def save(self, path, screen):
        """写完并关闭同目录临时文件后再原子替换旧设置。"""
        if path is None:
            raise OSError("本地应用目录不可用，无法保存。")
        checked = self.parse(asdict(self), screen)
        path.parent.mkdir(parents=True, exist_ok=True)
        stream = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                             prefix="live-", suffix=".tmp", delete=False)
        try:
            with stream:
                json.dump(asdict(checked), stream, ensure_ascii=False, indent=2)
            os.replace(stream.name, path)
        finally:
            Path(stream.name).unlink(missing_ok=True)
