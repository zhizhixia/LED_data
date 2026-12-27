"""核对实采锚点、墙钟安全日和失效画面。"""

from datetime import datetime
import unittest

from display_live.receiver import Snapshot
from display_live.view import age_seconds, frame_for
from display_preview.model import METRICS, format_frame


def valid_state(clock, received=10.5):
    """以不同字段值构造一份不可变状态。"""
    values = list(range(1, 67))
    values[51:57] = clock
    return Snapshot("正常", tuple(values), received, 1, received + 30)


class FrameTests(unittest.TestCase):
    """设备时间与安全日故意使用不同年份。"""

    morning = datetime(2012, 8, 2, 11, 59, 59)
    noon = datetime(2012, 8, 2, 12)

    def test_original_contract_and_clock(self):
        """核对正常帧、设备跨日、重新校时与正午安全日进位。"""
        state = valid_state((2024, 2, 29, 23, 59, 58))
        self.assertEqual(age_seconds(state, 11.499), 0)
        self.assertEqual(frame_for(state, 11.499, self.morning),
                         format_frame(state.values, self.morning))
        advanced = frame_for(state, 12.5, self.noon)
        self.assertEqual(advanced["B5"], "2024年03月01日")
        self.assertEqual(advanced["B9"], "00时00分00秒")
        self.assertEqual(advanced["B13"], "供热安全日:2天")
        self.assertEqual(frame_for(state, 12.5, self.morning)["B13"], "供热安全日:1天")
        corrected = valid_state((2026, 12, 31, 23, 59, 59), 12.65)
        self.assertEqual(frame_for(corrected, 12.9, self.noon)["B9"], "23时59分59秒")
        self.assertEqual(frame_for(corrected, 13.65, self.noon)["B5"], "2027年01月01日")

    def test_independently_invalid_parts(self):
        """检查无效时间不替换成电脑时间，也不覆盖独立有效的字段。"""
        for parts in ((2023, 2, 29, 12, 30, 40), (2024, 1, 1, 24, 3, 2),
                      (2024, 1, None, 0, 0, 3), (2024, 1, 1, 0, 0, 0.5)):
            with self.subTest(parts=parts):
                state = valid_state(parts)
                self.assertEqual(frame_for(state, 20, self.noon),
                                 format_frame(state.values, self.noon))
        last = valid_state((9999, 12, 31, 23, 59, 59))
        self.assertEqual(frame_for(last, 12, self.noon)["B9"], "--")

    def test_expire_and_recover(self):
        """检查截止前、到期和新帧到达时的指标。"""
        state = valid_state((2024, 1, 1, 0, 0, 0))
        self.assertEqual(frame_for(state, 40.49, self.noon)["I5"], "1.0MW")
        expired = frame_for(state, 40.5, self.noon)
        self.assertEqual(expired["B5"], "数据超时")
        self.assertEqual(expired["B9"], "--")
        self.assertEqual({expired[key] for key in METRICS}, {"--"})
        restored = valid_state((2024, 1, 1, 0, 1, 30), 100.5)
        self.assertEqual(frame_for(restored, 100.5, self.noon),
                         format_frame(restored.values, self.noon))