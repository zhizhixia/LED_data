"""图形界面的参数校验和用户级设置，不改写源码配置。"""

from dataclasses import asdict, dataclass
import json
import logging
import math
import os
from pathlib import Path
import re
import stat
import tempfile

from config import EXCEL_CONFIG, SERIAL_CONFIG


log = logging.getLogger("led.settings")
PARITIES = {"N": "无校验", "E": "偶校验", "O": "奇校验", "M": "标记", "S": "空格"}


def user_directory():
    """返回当前用户的本地数据目录，不依赖程序位置或工作目录。"""
    base = os.environ.get("LOCALAPPDATA")
    return (Path(base) if base else Path.home() / "AppData" / "Local") / "LED_data"


def check_workbook(file_path):
    """仅在保存或开始时检查目标文件，不打开工作簿。"""
    path = Path(file_path)
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            raise ValueError("请选择现有的 .xls 文件，不能选择目录")
        if not os.access(path, os.W_OK):
            raise ValueError("工作簿不可写，请检查只读属性和文件权限")
    except OSError as exc:
        raise ValueError(f"无法访问工作簿：{exc}") from exc


@dataclass(frozen=True)
class Settings:
    """一轮采集使用不可变的参数快照。"""

    port: str = SERIAL_CONFIG["port"]
    baud_rate: int = SERIAL_CONFIG["baud_rate"]
    data_bits: int = SERIAL_CONFIG["data_bits"]
    stop_bits: float = SERIAL_CONFIG["stop_bits"]
    parity: str = SERIAL_CONFIG["parity"]
    timeout: float = SERIAL_CONFIG["timeout"]
    file_path: str = EXCEL_CONFIG["file_path"]
    sheet_name: str = EXCEL_CONFIG["sheet_name"]

    @classmethod
    def parse(cls, fields, *, check_file=True):
        """统一校验表单和存档，恢复时不访问文件或设备。"""
        if not isinstance(fields, dict) or not cls.__annotations__.keys() <= fields.keys():
            raise ValueError("设置格式不正确或缺少必要字段")
        for key in ("port", "parity", "file_path", "sheet_name"):
            if not isinstance(fields[key], str):
                raise ValueError("端口、校验位、工作簿和工作表必须是文本")
        port = fields["port"].strip().upper()
        if not re.fullmatch(r"COM[1-9][0-9]*", port):
            raise ValueError("端口名应为 COM 加正整数，例如 COM6")
        try:
            baud = int(str(fields["baud_rate"]))
            bits = int(str(fields["data_bits"]))
            stop = float(str(fields["stop_bits"]))
            timeout = float(str(fields["timeout"]))
        except ValueError as exc:
            raise ValueError("波特率和数据位须为整数，停止位和读超时须为数字") from exc
        if not 1 <= baud <= 0xFFFFFFFF:
            raise ValueError("波特率必须是有效的正整数")
        if bits not in (5, 6, 7, 8):
            raise ValueError("数据位请选择 5、6、7 或 8")
        if stop not in (1, 1.5, 2):
            raise ValueError("停止位请选择 1、1.5 或 2")
        parity = fields["parity"].strip().upper()
        if parity not in PARITIES:
            raise ValueError("校验位请选择 N、E、O、M 或 S")
        if not math.isfinite(timeout) or not 0.1 <= timeout <= 30:
            raise ValueError("读超时须为 0.1 至 30 秒之间的数字")
        sheet = fields["sheet_name"].strip()
        if (not 1 <= len(sheet) <= 31 or sheet.startswith("'") or sheet.endswith("'")
                or re.search(r"[\x00-\x1f\\/*?:\[\]]", sheet)):
            raise ValueError("工作表名应为 1 至 31 个字符，不能包含 \\ / * ? : [ ] 或首尾单引号")
        path = fields["file_path"].strip()
        if "\x00" in path or not Path(path).is_absolute() or Path(path).suffix.lower() != ".xls":
            raise ValueError("请选择已有的 .xls 工作簿，或输入完整的绝对路径")
        if check_file:
            check_workbook(path)
        return cls(port, baud, bits, stop, parity, timeout, path, sheet)

    @classmethod
    def load(cls, path):
        """仅恢复界面配置，缺失或损坏时保留原文件并回到默认值。"""
        try:
            with path.open(encoding="utf-8") as stream:
                content = stream.read(65537)
                if len(content) > 65536:
                    raise ValueError("设置文件过大")
                fields = json.loads(content)
                return cls.parse(fields, check_file=False)
        except FileNotFoundError:
            return cls()
        except (OSError, ValueError, RecursionError) as exc:
            log.warning("读取设置失败，已使用默认参数，请重新核对：%s", exc)
            return cls()

    def save(self, path):
        """同目录写完再替换，写入失败不破坏原配置。"""
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False,
            ) as stream:
                temp_path = Path(stream.name)
                json.dump(asdict(self), stream, ensure_ascii=False, indent=2)
            temp_path.replace(path)
            temp_path = None
        finally:
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError as exc:
                    log.warning("无法清理未写完的设置文件 %s：%s", temp_path, exc)
