"""设置测试只使用指定临时目录中的独立文件。"""

from dataclasses import replace
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

from display_live.settings import LiveSettings, SerialSettings, settings_path


class SettingsTests(unittest.TestCase):
    """不探测设备或读取真实设置。"""

    screen = (1920, 1080)

    def test_serial_form_and_strict_storage(self):
        """分别核对表单输入和持久化值的类型与范围。"""
        self.assertEqual(SerialSettings(), SerialSettings("COM6", 115200))
        self.assertEqual(SerialSettings.parse(" com8 ", "57600", form=True),
                         SerialSettings("COM8", 57600))
        for name in ("", "COM0", "COM01", "COM65536", "LPT3", "COM6:", 3):
            with self.assertRaises(ValueError):
                SerialSettings.parse(name, 115200)
        for baud in (True, 0, 1.5, -1, "9600", 2**32, None):
            with self.assertRaises(ValueError):
                SerialSettings.parse("COM1", baud)
        for text in ("0", "１", "2e3", "-1", "3.0"):
            with self.assertRaises(ValueError):
                SerialSettings.parse("COM1", text, form=True)

    def test_local_path(self):
        """验证直显配置与原版隔离，不回退到当前目录。"""
        base = Path(os.environ["TEMP"])
        with patch.dict(os.environ, LOCALAPPDATA=str(base)):
            self.assertEqual(settings_path(), base / "LED_data_Live" / "settings.json")
        with patch.dict(os.environ, LOCALAPPDATA=""):
            self.assertIsNone(settings_path())
            with self.assertRaises(OSError):
                LiveSettings.defaults(self.screen).save(None, self.screen)

    def test_round_trip_and_atomic_failure(self):
        """验证正常保存、替换失败和异常输入不会损坏原件。"""
        path = Path(os.environ["TEMP"]) / f"live-test-{uuid4().hex}.json"
        self.addCleanup(path.unlink, missing_ok=True)
        default = LiveSettings.defaults(self.screen)
        self.assertEqual(LiveSettings.load(path, self.screen), default)
        self.assertFalse(path.exists())
        display = replace(default.display, scale=85, grid=True, topmost=False, y=5)
        saved = LiveSettings(SerialSettings("COM99", 9600), display)
        saved.save(path, self.screen)
        self.assertEqual(LiveSettings.load(path, self.screen), saved)
        with patch("display_live.settings.os.replace", side_effect=OSError("写保护")) as swap:
            with self.assertRaisesRegex(OSError, "写保护"):
                default.save(path, self.screen)
        temp = Path(swap.call_args.args[0])
        self.assertEqual(temp.parent, path.parent)
        self.assertFalse(temp.exists())
        self.assertEqual(LiveSettings.load(path, self.screen), saved)
        with self.assertRaises(ValueError):
            LiveSettings.load(path, (800, 600))
        for broken in (b"{", b"{}", b" " * 8193):
            path.write_bytes(broken)
            with self.assertRaises(ValueError):
                LiveSettings.load(path, self.screen)
            self.assertEqual(path.read_bytes(), broken)