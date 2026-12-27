"""显示合同。源字段编号从 1 开始，与画面上的格名相互独立。"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Context, Decimal, ROUND_HALF_UP, localcontext


@dataclass(frozen=True)
class Metric:
    """一项指标的名称、源字段、显示精度、单位和分组规则。"""

    label: str
    source: int | tuple[int, ...]
    places: int
    unit: str
    # 原表 FIXED 的第三参表示「不分组」；这里为 True 对应原公式 FALSE。
    grouped: bool = False


@dataclass(frozen=True)
class Group:
    """左侧间隔、标题和成对的名称列与数值列，共用同一套宽度权重。"""

    name: str
    title: tuple[str, ...]
    gap: int
    widths: tuple[int, ...]
    columns: dict[str, tuple[Metric, ...]]


ROWS = (5, 8, 11, 14)
CLOCK = "时钟"
CLOCK_WIDTH = 4160
CLOCK_KEYS = ("B5", "B9", "B13")
INVALID = "--"
GROUPS = (
    Group("11号机组", ("11", "号", "机", "组"), 0,
          (640, 2304, 2336, 2304, 2016), {
              "G": (
                  Metric("压气效率", 40, 1, "%"),
                  Metric("燃机转速", 30, 1, "r/m"),
                  Metric("主汽流量", 2, 1, "t/h"),
                  Metric("高压水位", 18, 1, "mm"),
              ),
              "I": (
                  Metric("负    荷", 1, 1, "MW", True),
                  Metric("主汽压力", 3, 2, "MPa"),
                  Metric("主汽温度", 4, 1, "℃"),
                  Metric("低压水位", 19, 1, "mm"),
              ),
          }),
    Group("10号机组", ("10", "号", "机", "组"), 64,
          (704, 2304, 1920, 2304, 1920, 1920, 1920), {
              "M": (
                  Metric("抽汽负荷", 13, 1, "t/h"),
                  Metric("汽机转速", 31, 1, "r/m"),
                  Metric("最大轴振", 32, 1, "um"),
                  Metric("热井水位", 20, 2, "m", True),
              ),
              "O": (
                  Metric("发电负荷", 5, 1, "MW", True),
                  Metric("主汽压力", 7, 2, "MPa", True),
                  Metric("主汽温度", 8, 1, "℃", True),
                  Metric("真    空", 21, 1, "kPa", True),
              ),
              "Q": (
                  Metric("润滑油压", 36, 3, "MPa", True),
                  Metric("E  H油压", 37, 1, "MPa", True),
                  Metric("轴封压力", 38, 2, "kPa", True),
                  Metric("润滑油温", 39, 2, "℃", True),
              ),
          }),
    Group("12号机组", ("12", "号", "机", "组"), 96,
          (672, 2304, 2240, 2304, 1760), {
              "U": (
                  Metric("压气效率", 41, 1, "%"),
                  Metric("燃机转速", 33, 1, "r/m"),
                  Metric("主汽流量", 10, 1, "t/h", True),
                  Metric("高压水位", 22, 1, "mm", True),
              ),
              "W": (
                  Metric("负    荷", 9, 1, "MW", True),
                  Metric("主汽压力", 11, 2, "MPa", True),
                  Metric("主汽温度", 12, 1, "℃", True),
                  Metric("低压水位", 23, 1, "mm", True),
              ),
          }),
    Group("全厂概况", ("全", "厂", "概", "况"), 96,
          (672, 2304, 1824, 2048, 2400, 1984, 2304), {
              "AA": (
                  Metric("总 负 荷", (1, 5, 9), 1, "MW", True),
                  Metric("供热压力", 15, 2, "MPa", True),
                  Metric("供热温度", 16, 1, "℃", True),
                  Metric("供热流量", 14, 1, "t/h", True),
              ),
              "AC": (
                  Metric("仪用气压", 34, 3, "MPa"),
                  Metric("天然气量", 24, 1, "kNm³/h", True),
                  Metric("天然气压", 25, 2, "MPa", True),
                  Metric("大池水位", 26, 2, "m", True),
              ),
              "AE": (
                  Metric("日发电量", 27, 1, "万kwh", True),
                  Metric("日用气量", 28, 1, "kNm³", True),
                  Metric("当日气量", 29, 1, "kNm³", True),
                  Metric("母线电压", 35, 1, "kV"),
              ),
          }),
)
METRICS = {
    f"{column}{row}": metric
    for group in GROUPS
    for column, metrics in group.columns.items()
    for row, metric in zip(ROWS, metrics, strict=True)
}


def _number(value: object) -> Decimal | None:
    """拒绝空值、布尔值、非数和异常量级，覆盖有限双精度浮点数。"""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None
    if isinstance(value, int) and value.bit_length() > 1024:
        return None
    number = Decimal(str(value)) if isinstance(value, float) else Decimal(value)
    if not number.is_finite() or not -324 <= number.adjusted() <= 308:
        return None
    return number


def _fixed(metric: Metric, fields: dict[int, Decimal | None]) -> str:
    """先加原始十进制值，再按显示精度取整，百分号仅作单位。"""
    sources = (metric.source,) if isinstance(metric.source, int) else metric.source
    total = Decimal(0)
    for source in sources:
        value = fields.get(source)
        if value is None:
            return INVALID
        total += value
    rounded = total.quantize(Decimal(1).scaleb(-metric.places))
    if rounded.is_zero():
        rounded = rounded.copy_abs()
    separator = "," if metric.grouped else ""
    return f"{rounded:{separator}.{metric.places}f}{metric.unit}"


def _device_clock(fields: dict[int, Decimal | None], start: int) -> str:
    """独立校验设备日期和时间，禁止把不足一秒或一天的字段截成整数。"""
    parts = []
    for index in range(start, start + 3):
        value = fields.get(index)
        if value is None or not 0 <= value <= 9999 or value != int(value):
            return INVALID
        parts.append(int(value))
    try:
        if start == 52:
            day = date(*parts)
            return f"{day.year:04}年{day.month:02}月{day.day:02}日"
        clock = time(*parts)
        return f"{clock.hour:02}时{clock.minute:02}分{clock.second:02}秒"
    except ValueError:
        return INVALID


def _safety(now: datetime) -> str:
    """以当地墙钟计算完整微秒差，恰好半天时向远离零的方向取整。"""
    if not isinstance(now, datetime):
        return INVALID
    delta = now.replace(tzinfo=None) - datetime(2012, 8, 1)
    days = (abs(delta) + timedelta(hours=12)).days
    return f"供热安全日:{-days if delta < timedelta(0) else days}天"


def format_frame(values: Sequence[object], now: datetime) -> dict[str, str]:
    """将 B1 至 B66 和本机时间转换为恰好 43 格，异常字段只影响依赖项。"""
    if not isinstance(values, Sequence) or isinstance(values, (bytes, bytearray, str)):
        values = ()
    fields = {i: _number(values[i - 1]) for i in range(1, min(len(values), 66) + 1)}
    # 同时容纳极大整数和极小小数，避免调用方的十进制上下文改变结果。
    with localcontext(Context(prec=650, rounding=ROUND_HALF_UP)):
        frame = {key: _fixed(metric, fields) for key, metric in METRICS.items()}
    frame["B5"] = _device_clock(fields, 52)
    frame["B9"] = _device_clock(fields, 55)
    frame["B13"] = _safety(now)
    return frame
