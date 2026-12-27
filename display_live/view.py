"""将采集状态投影到 My1 原有格位，设备时间与本机安全日各自独立。"""

from datetime import datetime, timedelta

from display_preview.model import INVALID, format_frame
from .receiver import Snapshot


def age_seconds(state: Snapshot, now: float) -> int | None:
    """以收到有效帧为零点，只有完整经过一秒才进位。"""
    return None if state.received is None else max(0, int(now - state.received))


def frame_for(state: Snapshot, now: float, local: datetime) -> dict[str, str]:
    """只推进完整合法的设备钟，无效日期与时间仍由原模型分别判定。"""
    state = state.at(now)
    frame = format_frame(state.values, local)
    if not state.values:
        frame["B5"] = state.phase
        return frame

    seconds = age_seconds(state, now)
    if not seconds or INVALID in (frame["B5"], frame["B9"]):
        return frame
    anchor = datetime(*map(int, state.values[51:57]))
    delta = timedelta(seconds=seconds)
    if datetime.max - anchor < delta:
        frame["B5"] = frame["B9"] = INVALID
        return frame
    device = anchor + delta
    advanced = state.values[:51] + device.timetuple()[:6] + state.values[57:]
    return format_frame(advanced, local)
