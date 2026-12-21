"""离线预览、用户设置和滚动日志测试，只在任务临时目录写文件。"""

from dataclasses import asdict, replace
import json
import logging
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import Mock, patch

from led_log import GuiLog, LOG_LINES
from led_settings import Settings, user_directory
from port import demo_hex, parse_preview_hex
from test_port import A, B, BAD, FIRST, reference_crc


class PreviewTests(unittest.TestCase):
    """检查预览的完整帧约束及与硬件、写表路径的隔离。"""

    def test_strict_frame_and_demo(self):
        """合成演示可由独立 CRC 算法验证，预览不调用外部接口。"""
        with patch("port.serial.Serial") as device, \
                patch("port.SerialPortManager.list_available_ports") as ports, \
                patch("wps_excel_writer._office_modules") as office:
            self.assertEqual(parse_preview_hex(A.hex(",")), tuple(FIRST))
            text = demo_hex()
            raw = bytes.fromhex(text)
            self.assertEqual(len(raw), 233)
            self.assertEqual(reference_crc(raw[:-2]), raw[-2:])
            values = parse_preview_hex(text)
            self.assertEqual(len(values), 66)
            self.assertEqual(values[:2], (-9.0, -7.875))
            self.assertEqual(values[46:], tuple(range(-90, 110, 10)))
            device.assert_not_called()
            ports.assert_not_called()
            office.assert_not_called()

    def test_bad_preview(self):
        """伪头即使 CRC 正确也拒绝，不从噪声或两帧中查找。"""
        body = b"\x06" + A[1:-2]
        wrong = body + reference_crc(body)
        for value, reason in [
            ("", "粘贴"), ("xy", "十六进制"), ("0", "十六进制"),
            ("F" * 4097, "过长"), (A[:232].hex(), "帧长"), ((A + B).hex(), "帧长"),
            ((b"x" + A).hex(), "帧长"), (wrong.hex(), "帧头"), (BAD.hex(), "CRC"),
        ]:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                parse_preview_hex(value)


class FileTests(unittest.TestCase):
    """仅创建临时设置和日志，不创建任何工作簿。"""

    def setUp(self):
        """显式使用测试进程的 TEMP 目录。"""
        self.base = Path(os.environ["TEMP"])
        self.fields = asdict(Settings(file_path=str(self.base / "含 空格的合成.XLS"), sheet_name="示例表"))

    def temp_file(self):
        """只在指定目录创建单个唯一文件，自动清理它及对应日志备份。"""
        with tempfile.NamedTemporaryFile(
            dir=self.base, prefix="LED 临时测试 ", delete=False,
        ) as stream:
            path = Path(stream.name)
        for suffix in ("", ".1", ".2"):
            self.addCleanup(Path(str(path) + suffix).unlink, missing_ok=True)
        return path

    def test_valid_settings_and_load_without_target_io(self):
        """手填值可规范化，恢复时不访问工作簿或设备。"""
        path = self.temp_file()
        self.fields.update(port=" com23 ", baud_rate="9600", data_bits="7",
                           stop_bits="1", parity="e", timeout="0.5")
        with patch("led_settings.check_workbook") as check:
            settings = Settings.parse(self.fields)
            check.assert_called_once_with(self.fields["file_path"])
            self.assertEqual((settings.port, settings.baud_rate, settings.parity), ("COM23", 9600, "E"))
            settings.save(path)
            self.assertEqual(Settings.load(path), settings)
            self.assertEqual(check.call_count, 1)
        self.assertIn("示例表", path.read_text(encoding="utf-8"))
        with patch.dict(os.environ, LOCALAPPDATA=str(self.base)):
            self.assertEqual(user_directory(), self.base / "LED_data")

    def test_invalid_fields(self):
        """拒绝非法串口参数、路径、表名和非有限超时。"""
        invalid = dict(
            port=["", "COM0", "6", "COM1/x"], baud_rate=[0, -1, True, "1.5", 2 ** 32],
            parity=["X", None], data_bits=[4, 9], stop_bits=[0, 1.6],
            timeout=["NaN", "Inf", 0, 31], file_path=["relative.xls", "C:/样例.xlsx", ""],
            sheet_name=[" ", "/data", "abc?", "a" * 32, "'表格", "表格'", None],
        )
        for field, values in invalid.items():
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    Settings.parse({**self.fields, field: value}, check_file=False)

    def test_check_missing_readonly_or_directory(self):
        """访问检查只使用路径替身。"""
        with patch.object(Path, "stat", side_effect=FileNotFoundError("文件不存在")):
            with self.assertRaisesRegex(ValueError, "文件不存在"):
                Settings.parse(self.fields)
        with patch.object(Path, "stat", return_value=Mock(st_mode=stat.S_IFDIR)):
            with self.assertRaisesRegex(ValueError, "目录"):
                Settings.parse(self.fields)
        with patch.object(Path, "stat", return_value=Mock(st_mode=stat.S_IFREG)), \
                patch("led_settings.os.access", return_value=False):
            with self.assertRaisesRegex(ValueError, "不可写"):
                Settings.parse(self.fields)

    def test_missing_and_corrupt_settings(self):
        """首次使用和坏配置均能进入待机，损坏原件留存。"""
        path = self.temp_file()
        path.unlink()
        self.assertEqual(Settings.load(path), Settings())
        for content in (b"{bad", b"\xff", b"[]", b'{"port": 42}', b"x" * 65537):
            path.write_bytes(content)
            with self.assertLogs("led.settings", level="WARNING"):
                self.assertEqual(Settings.load(path), Settings())
            self.assertEqual(path.read_bytes(), content)

    def test_failed_replace_preserves_previous_file(self):
        """原子替换失败不破坏旧值，也不留下临时文件。"""
        path = self.temp_file()
        settings = Settings.parse(self.fields, check_file=False)
        settings.save(path)
        with patch.object(Path, "replace", autospec=True, side_effect=PermissionError("目标被占用")) as move:
            with self.assertRaisesRegex(PermissionError, "目标被占用"):
                replace(settings, port="COM7").save(path)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), asdict(settings))
        self.assertFalse(move.call_args.args[0].exists())

    def test_bounded_log_and_rotation(self):
        """内存队列保留最新消息，磁盘最多三份，换行不会突破显示行数。"""
        path = self.temp_file()
        handler = GuiLog(path)
        self.addCleanup(handler.close)
        handler.maxBytes = 1024
        for i in range(LOG_LINES + 25):
            record = logging.LogRecord("led", logging.WARNING, "", 1, "消息\n%d", (i,), None)
            handler.handle(record)
        records = handler.drain()
        self.assertEqual(len(records), LOG_LINES)
        self.assertIn("警告  消息 25", records[0][1])
        self.assertIn(str(LOG_LINES + 24), records[-1][1])
        self.assertEqual(handler.drain(), [])
        self.assertTrue(Path(str(path) + ".2").is_file())
        self.assertFalse(Path(str(path) + ".3").exists())

    def test_log_error_is_visible(self):
        """滚动日志不可写时不依赖控制台输出错误。"""
        handler = GuiLog(self.temp_file())
        self.addCleanup(handler.close)
        with patch.object(handler, "_open", side_effect=OSError("磁盘写入错误")):
            handler.handle(logging.LogRecord("led", logging.INFO, "", 1, "启动", (), None))
        records = handler.drain()
        self.assertEqual(records[-1][0], logging.ERROR)
        self.assertIn("磁盘写入错误", records[-1][1])
