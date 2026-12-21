"""从被动串口流恢复最新有效帧，并保留手动字段验证接口。"""

import logging
import struct
import threading
import time

import serial

from config import SERIAL_CONFIG


log = logging.getLogger("led.port")
FLOAT_COUNT = (SERIAL_CONFIG["data_offset_int16"] - SERIAL_CONFIG["data_offset"]) // 4
INT_COUNT = (SERIAL_CONFIG["frame_length"] - 2 - SERIAL_CONFIG["data_offset_int16"]) // 2
VALUE_COUNT = FLOAT_COUNT + INT_COUNT
_PAYLOAD = struct.Struct(f">{FLOAT_COUNT}f{INT_COUNT}h")
_READ_LIMIT = 65536


def _crc16_entry(value: int) -> int:
    """预先算好一个字节的 Modbus 余数，避免每帧逐位循环。"""
    for _ in range(8):
        value = (value >> 1) ^ 0xA001 if value & 1 else value >> 1
    return value


_CRC16_TABLE = tuple(_crc16_entry(i) for i in range(256))


class SerialPortManager:
    """单个读线程拥有串口，停止时其他线程可取消挂起的读取。"""

    def __init__(self, port_name=None, baud_rate=None, data_bits=None,
                 stop_bits=None, parity=None, timeout=None):
        """记录参数和本次采集的计数，不枚举或打开设备。"""
        self.port_name = port_name or SERIAL_CONFIG["port"]
        self.baud_rate = baud_rate or SERIAL_CONFIG["baud_rate"]
        self.data_bits = data_bits or SERIAL_CONFIG["data_bits"]
        self.stop_bits = stop_bits or SERIAL_CONFIG["stop_bits"]
        self.parity = parity or SERIAL_CONFIG["parity"]
        self.timeout = timeout or SERIAL_CONFIG["timeout"]
        self.data_offset = SERIAL_CONFIG["data_offset"]
        self.data_offset_int16 = SERIAL_CONFIG["data_offset_int16"]
        self.frame_length = SERIAL_CONFIG["frame_length"]
        self.frame_header = bytes.fromhex(SERIAL_CONFIG["frame_header"])
        self.serial_conn = None
        self.is_connected = False
        self.lock = threading.Lock()
        self.frame_count = 0
        self.crc_errors = 0
        self.last_error = ""
        self._tail = b""
        self._next_crc_warning = 0.0

    def list_available_ports(self):
        """按需枚举串口，不尝试打开。"""
        from serial.tools import list_ports

        return [
            {"device": p.device, "description": p.description, "hwid": p.hwid}
            for p in list_ports.comports()
        ]

    def connect(self):
        """打开串口，失败时保留系统原因并清理连接。"""
        if self.serial_conn is not None:
            self.disconnect()
        self._tail = b""
        try:
            self.serial_conn = serial.Serial(
                port=self.port_name, baudrate=self.baud_rate, bytesize=self.data_bits,
                stopbits=self.stop_bits, parity=self.parity, timeout=self.timeout,
            )
            if not self.serial_conn.is_open:
                raise serial.SerialException("驱动未打开端口")
        except Exception as exc:
            self.last_error = f"无法打开串口 {self.port_name}：{exc}"
            log.error(self.last_error)
            self.disconnect()
            return False
        self.is_connected = True
        self.last_error = ""
        log.info("串口 %s 已连接，%s 波特，%s%s%s", self.port_name, self.baud_rate,
                 self.data_bits, self.parity, self.stop_bits)
        return True

    def cancel_read(self):
        """唤醒阻塞读取，不从其他线程关闭串口。"""
        with self.lock:
            conn = self.serial_conn
            if conn is not None:
                try:
                    conn.cancel_read()
                except Exception as exc:
                    log.warning("取消串口读取失败，将等待本次读超时：%s", exc)

    def disconnect(self):
        """清空残帧并释放串口，即使关闭失败也不再复用。"""
        with self.lock:
            conn, self.serial_conn = self.serial_conn, None
            self.is_connected = False
            self._tail = b""
        if conn is not None:
            try:
                conn.close()
                log.info("串口 %s 已断开", self.port_name)
            except Exception as exc:
                self.last_error = f"关闭串口 {self.port_name} 失败：{exc}"
                log.error(self.last_error)
                return False
        return True

    def reconnect(self, stop_event=None):
        """断开后等待一秒再重连，停止请求可中断等待。"""
        self.disconnect()
        if (stop_event or threading.Event()).wait(1):
            return False
        return self.connect()

    def _read_chunk(self, wait_seconds=None):
        """有积压时直接取一批，空闲时阻塞等到可能凑齐一帧。"""
        conn = self.serial_conn
        try:
            if not conn.is_open:
                raise serial.SerialException("端口已关闭")
            waiting = conn.in_waiting
            if waiting:
                return conn.read(min(waiting, _READ_LIMIT))
            if wait_seconds is None:
                return b""
            # 临近有效帧截止时间时缩短最后一次读，不在每帧重配驱动。
            timeout = min(self.timeout, wait_seconds)
            if conn.timeout != timeout:
                conn.timeout = timeout
            raw = conn.read(self.frame_length - len(self._tail))
            if raw:
                waiting = conn.in_waiting
                if waiting:
                    raw += conn.read(min(waiting, _READ_LIMIT - len(raw)))
            return raw
        except Exception as exc:
            self.is_connected = False
            self.last_error = f"读取串口 {self.port_name} 失败：{exc}"
            log.error(self.last_error)
            return None

    def read_data(self, expected_values=None):
        """只处理已经到达的字节，不足一帧时留给下次读取。"""
        if not self.is_connected:
            log.error("串口 %s 未连接", self.port_name)
            return None
        raw = self._read_chunk()
        return self._try_read_frame(raw, expected_values) if raw else None

    def read_frame_blocking(self, expected_values=None, timeout_seconds=30, stop_event=None):
        """用单调时钟限制等待时间，噪声和坏帧均不延长截止时间。"""
        stop = stop_event or threading.Event()
        deadline = time.monotonic() + timeout_seconds
        while self.is_connected and not stop.is_set():
            started = time.monotonic()
            remaining = deadline - started
            if remaining <= 0:
                self.last_error = f"串口 {self.port_name} 在 {timeout_seconds:g} 秒内未收到有效帧"
                log.warning(self.last_error)
                return None
            raw = self._read_chunk(remaining)
            if raw is None or stop.is_set():
                return None
            if not raw:
                # 部分驱动会在读超时前空返回，补足等待，避免空转。
                rest = min(remaining, self.timeout) - (time.monotonic() - started)
                if rest > 0:
                    stop.wait(rest)
                continue
            values = self._try_read_frame(raw, expected_values)
            if values is not None:
                self.last_error = ""
                return values
        return None

    def _try_read_frame(self, raw_bytes, expected_values):
        """扫描整批字节，只解包最后一帧；保留半帧或跨块帧头。"""
        data = self._tail + raw_bytes if self._tail else raw_bytes
        header, size = self.frame_header, self.frame_length
        self._tail = b""
        cursor = 0
        latest = None
        bad = 0
        while cursor < len(data):
            start = data.find(header, cursor)
            if start < 0:
                # 消费过的有效帧不能参与下一个帧头的匹配。
                for length in range(min(len(header) - 1, len(data) - cursor), 0, -1):
                    if data.endswith(header[:length]):
                        self._tail = header[:length]
                        break
                break
            end = start + size
            if end > len(data):
                self._tail = bytes(data[start:])
                break
            if self._crc16(data[start:end - 2]) != data[end - 2:end]:
                bad += 1
                cursor = start + 1  # 伪帧头后的数据内可能已有下一帧。
                continue
            latest = start
            self.frame_count += 1
            cursor = end

        if bad:
            self.crc_errors += bad
            now = time.monotonic()
            if now >= self._next_crc_warning:
                log.warning("跳过 CRC 校验失败的帧，本次采集累计 %d 帧", self.crc_errors)
                self._next_crc_warning = now + 30
        if latest is None:
            return None
        return self._parse_hex_to_float(data[latest:latest + size], expected_values)

    def _parse_hex_to_float(self, raw_bytes, expected_values):
        """解析字段，不校验帧头和 CRC，兼容手工工具的短输入和行数参数。"""
        length = len(raw_bytes)
        if length < self.data_offset:
            log.warning("数据不足以到达字段起点，仅收到 %d 字节", length)
            return None
        if length >= self.frame_length - 2:
            fields = _PAYLOAD.unpack_from(raw_bytes, self.data_offset)
            values = [round(v, 4) for v in fields[:FLOAT_COUNT]]
            values.extend(fields[FLOAT_COUNT:])
            return values

        # 只有手工工具会传入短数据，跳过残缺浮点数，缺失的整数补零。
        floats = min(FLOAT_COUNT, (length - self.data_offset) // 4)
        integers = max(0, (length - self.data_offset_int16) // 2)
        values = [round(v, 4) for v in struct.unpack_from(f">{floats}f", raw_bytes, self.data_offset)]
        if integers:
            values.extend(struct.unpack_from(f">{integers}h", raw_bytes, self.data_offset_int16))
        log.warning("手工输入仅 %d 字节，解析 %d 个浮点数，缺少的 %d 个整数补零",
                    length, floats, INT_COUNT - integers)
        return values + [0] * (INT_COUNT - integers)

    def _bytes_to_float(self, byte_data):
        """兼容旧接口，读取单个大端浮点数。"""
        try:
            return struct.unpack(">f", byte_data)[0]
        except struct.error as exc:
            log.error("IEEE754 转换失败：%s", exc)
            return 0.0

    def _bytes_to_int16(self, byte_data):
        """兼容旧接口，读取单个大端有符号整数。"""
        try:
            return struct.unpack(">h", byte_data)[0]
        except struct.error as exc:
            log.error("INT16 转换失败：%s", exc)
            return 0

    @staticmethod
    def _crc16(data: bytes) -> bytes:
        """计算 Modbus CRC-16，返回可与帧尾直接比对的两个小端字节。"""
        crc = 0xFFFF
        for byte in data:
            crc = (crc >> 8) ^ _CRC16_TABLE[(crc ^ byte) & 0xFF]
        return struct.pack('<H', crc)

    def get_connection_status(self):
        """返回本地连接标志和参数，不探测设备是否在线。"""
        return {
            'port': self.port_name,
            'connected': self.is_connected,
            'baud_rate': self.baud_rate,
            'config': {
                'data_bits': self.data_bits,
                'stop_bits': self.stop_bits,
                'parity': self.parity,
                'timeout': self.timeout
            }
        }


def parse_preview_hex(text):
    """离线预览只接受一帧完整的 HEX，禁止搜索、拼帧或补零。"""
    if not text.strip():
        raise ValueError("请粘贴一帧 HEX，或点击“一键演示”")
    if len(text) > 4096:
        raise ValueError("输入过长，预览一次只接受一帧")
    compact = "".join(text.replace(",", " ").split())
    try:
        raw = bytes.fromhex(compact)
    except ValueError as exc:
        raise ValueError("HEX 必须是成对的十六进制数字，可用空格或逗号分隔") from exc
    parser = SerialPortManager()
    if len(raw) != parser.frame_length:
        raise ValueError(f"帧长错误，需要 {parser.frame_length} 字节，实际 {len(raw)} 字节")
    if not raw.startswith(parser.frame_header):
        raise ValueError(f"帧头错误，需要 {parser.frame_header.hex(' ').upper()}")
    if raw[-2:] != parser._crc16(raw[:-2]):
        raise ValueError("CRC 校验失败，请检查帧尾和数据完整性")
    return tuple(parser._parse_hex_to_float(raw, VALUE_COUNT))


def demo_hex():
    """用等差数列生成演示帧，不使用现场数据。"""
    floats = [(i - 8) * 1.125 for i in range(FLOAT_COUNT)]
    integers = [i * 10 - 90 for i in range(INT_COUNT)]
    body = bytes.fromhex(SERIAL_CONFIG["frame_header"]) + _PAYLOAD.pack(*floats, *integers)
    return (body + SerialPortManager._crc16(body)).hex(" ").upper()


def create_serial_manager(port_name=None, baud_rate=None):
    """创建管理器并尝试连接；连接失败时仍返回管理器。"""
    manager = SerialPortManager(
        port_name=port_name,
        baud_rate=baud_rate
    )
    manager.connect()
    return manager


def print_available_ports():
    """打印系统枚举到的串口信息。"""
    print("\n" + "=" * 50)
    print("可用串口列表:")
    print("=" * 50)

    manager = SerialPortManager()
    ports = manager.list_available_ports()

    if not ports:
        print("未检测到任何串口设备")
    else:
        for i, port in enumerate(ports, 1):
            print(f"{i}. {port['device']}")
            print(f"   描述: {port['description']}")
            print(f"   硬件ID: {port['hwid']}")

    print("=" * 50 + "\n")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    print_available_ports()

    print("测试串口管理器...")
    manager = create_serial_manager()

    if manager.is_connected:
        print(f"\n连接状态: {manager.get_connection_status()}")

        print("\n读取数据测试 (持续读取，按Ctrl+C停止):")
        try:
            count = 0
            while True:
                data = manager.read_data()
                if data:
                    count += 1
                    print(f"  第{count}次: {data}")
                time.sleep(1)
        except KeyboardInterrupt:
            print("\n停止测试")

        manager.disconnect()
    else:
        print("[ERROR] 无法连接串口")

    print("\n测试完成")
