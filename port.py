"""接收串口固定长度帧，校验 CRC 后解析浮点数和有符号整数。"""

import serial
import serial.tools.list_ports
import threading
import struct
import sys
import os
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import SERIAL_CONFIG


class SerialPortManager:
    """管理串口连接，并按配置中的帧布局解析数据。"""
    
    def __init__(self, port_name=None, baud_rate=None, data_bits=None, 
                 stop_bits=None, parity=None, timeout=None):
        """记录连接参数，不打开串口；假值（包括超时 0）沿用配置值。"""
        self.port_name = port_name or SERIAL_CONFIG["port"]
        self.baud_rate = baud_rate or SERIAL_CONFIG["baud_rate"]
        self.data_bits = data_bits or SERIAL_CONFIG["data_bits"]
        self.stop_bits = stop_bits or SERIAL_CONFIG["stop_bits"]
        self.parity = parity or SERIAL_CONFIG["parity"]
        self.timeout = timeout or SERIAL_CONFIG["timeout"]
        self.data_offset = SERIAL_CONFIG["data_offset"]
        self.data_offset_int16 = SERIAL_CONFIG["data_offset_int16"]
        self.frame_length = SERIAL_CONFIG["frame_length"]
        self.frame_header = bytes.fromhex(SERIAL_CONFIG["frame_header"].replace(" ", ""))
        self.serial_conn = None
        self.is_connected = False
        self.lock = threading.Lock()
    
    def list_available_ports(self):
        """枚举系统报告的串口及其描述和硬件 ID，不尝试打开端口。"""
        ports = serial.tools.list_ports.comports()
        available_ports = []
        for port in ports:
            available_ports.append({
                'device': port.device,
                'description': port.description,
                'hwid': port.hwid
            })
        return available_ports
    
    def connect(self):
        """打开配置的串口；打开失败时记录日志并返回 False。"""
        try:
            self.serial_conn = serial.Serial(
                port=self.port_name,
                baudrate=self.baud_rate,
                bytesize=self.data_bits,
                stopbits=self.stop_bits,
                parity=self.parity,
                timeout=self.timeout
            )
            
            if self.serial_conn.is_open:
                self.is_connected = True
                print(f"[INFO] 串口 {self.port_name} 连接成功")
                print(f"       波特率: {self.baud_rate}, 数据位: {self.data_bits}, "
                      f"停止位: {self.stop_bits}, 校验位: {self.parity}")
                return True
            else:
                print(f"[ERROR] 串口 {self.port_name} 打开失败")
                return False
                
        except serial.SerialException as e:
            print(f"[ERROR] 串口连接失败: {e}")
            return False
        except Exception as e:
            print(f"[ERROR] 未知错误: {e}")
            return False
    
    def disconnect(self):
        """尝试关闭串口；关闭异常只记日志，连接标志仍置为 False。"""
        if self.serial_conn and self.serial_conn.is_open:
            try:
                self.serial_conn.close()
                print(f"[INFO] 串口 {self.port_name} 已断开")
            except Exception as e:
                print(f"[WARNING] 关闭串口时出错: {e}")
        
        self.is_connected = False
    
    def reconnect(self):
        """先断开，等 1 秒再尝试打开，返回本次打开结果。"""
        self.disconnect()
        time.sleep(1)
        return self.connect()
    
    def read_data(self, expected_values=None):
        """检查一次串口缓冲区，取出并解析一帧；无有效帧或读取失败时返回 None。"""
        if expected_values is None:
            from config import EXCEL_CONFIG
            expected_values = EXCEL_CONFIG["data_rows"]
            
        with self.lock:
            if not self.is_connected or not self.serial_conn:
                print("[ERROR] 串口未连接")
                return None
            
            try:
                if self.serial_conn.in_waiting < self.frame_length:
                    return None

                raw_bytes = self.serial_conn.read_all()
                return self._try_read_frame(raw_bytes, expected_values)
                    
            except serial.SerialTimeoutException:
                print("[WARNING] 串口读取超时")
                return None
            except serial.SerialException as e:
                print(f"[ERROR] 串口读取错误: {e}")
                return None
            except Exception as e:
                print(f"[ERROR] 数据处理错误: {e}")
                return None

    def _try_read_frame(self, raw_bytes, expected_values):
        """只检查本批字节中首个帧头对应的帧，不保留半帧或扫描后续帧。"""
        header_pos = raw_bytes.find(self.frame_header)
        if header_pos == -1:
            print(f"[WARNING] 未找到帧头 {SERIAL_CONFIG['frame_header']}，丢弃 {len(raw_bytes)} 字节")
            return None

        if header_pos > 0:
            print(f"[INFO] 丢弃前 {header_pos} 字节，在偏移 {header_pos} 处找到帧头")

        if len(raw_bytes) - header_pos < self.frame_length:
            return None

        raw_bytes = raw_bytes[header_pos:header_pos + self.frame_length]

        crc_calculated = self._crc16(raw_bytes[:-2])
        if raw_bytes[-2:] != crc_calculated:
            print(f"[WARNING] CRC校验失败，接收 {raw_bytes[-2:].hex(' ').upper()}，计算 {crc_calculated.hex(' ').upper()}")
            return None

        return self._parse_hex_to_float(raw_bytes, expected_values)

    def read_frame_blocking(self, expected_values=None, timeout_seconds=30):
        """等到读出有效帧；未连接或用完轮询次数时返回 None，串口 I/O 异常向上传递。

        timeout_seconds 换算成轮询次数，不是墙钟截止时间；返回 None 不改变连接状态。
        """
        if expected_values is None:
            from config import EXCEL_CONFIG
            expected_values = EXCEL_CONFIG["data_rows"]

        max_consecutive_none = int(timeout_seconds / 0.05)
        consecutive_none = 0

        while self.is_connected and self.serial_conn:
            with self.lock:
                if not self.is_connected or not self.serial_conn:
                    return None
                if self.serial_conn.in_waiting < self.frame_length:
                    raw_bytes = None
                else:
                    raw_bytes = self.serial_conn.read_all()

            if raw_bytes is not None:
                result = self._try_read_frame(raw_bytes, expected_values)
                if result is not None:
                    return result

            # 缓冲不足和解析不出有效帧共用轮询预算。
            consecutive_none += 1
            if consecutive_none >= max_consecutive_none:
                print(f"[WARNING] 串口读取超时（{timeout_seconds}秒内无有效帧），退出阻塞读取")
                return None
            time.sleep(0.05)

        return None
    
    def _parse_hex_to_float(self, raw_bytes, expected_values):
        """按配置偏移解析数据体，不检查帧头或 CRC。

        expected_values 保留给既有调用方，不控制返回数量。短输入会跳过不完整的浮点字段，
        但 INT16 仍按配置的帧长读取，转换失败时记日志并填 0。
        """
        try:
            if len(raw_bytes) < self.data_offset:
                print(f"[WARNING] 数据长度不足: 收到{len(raw_bytes)}字节")
                return None
            
            values = []
            ieee754_start = self.data_offset
            ieee754_count = (self.data_offset_int16 - ieee754_start) // 4

            for i in range(ieee754_count):
                start_idx = ieee754_start + i * 4
                if start_idx + 4 <= len(raw_bytes):
                    value = self._bytes_to_float(raw_bytes[start_idx:start_idx + 4])
                    values.append(round(value, 4))

            int16_start = self.data_offset_int16
            payload_end = self.frame_length - 2  # 排除帧尾 CRC。
            # 每个起点必须在数据体内留足两个字节。
            int16_offsets = range(int16_start, payload_end - 1, 2)
            for start_idx in int16_offsets:
                values.append(self._bytes_to_int16(raw_bytes[start_idx:start_idx + 2]))

            if values:
                print(f"[INFO] 解析数据成功: IEEE754({ieee754_count}个), INT16({len(int16_offsets)}个)")
                return values
            return None
                
        except Exception as e:
            print(f"[ERROR] HEX数据解析失败: {e}")
            return None
    
    def _bytes_to_float(self, byte_data):
        """读取大端 IEEE754 单精度值，解包失败时记日志并返回 0.0。"""
        try:
            float_value = struct.unpack('>f', byte_data)[0]
            return float_value
        except struct.error as e:
            print(f"[ERROR] IEEE754转换失败: {e}")
            return 0.0
    
    def _bytes_to_int16(self, byte_data):
        """读取大端有符号 16 位整数，解包失败时记日志并返回 0。"""
        try:
            int_value = struct.unpack('>h', byte_data)[0]
            return int_value
        except struct.error as e:
            print(f"[ERROR] INT16转换失败: {e}")
            return 0
    
    @staticmethod
    def _crc16(data):
        """计算 Modbus CRC-16，返回可与帧尾直接比对的两个小端字节。"""
        crc = 0xFFFF
        for byte in data:
            crc ^= byte
            for _ in range(8):
                if crc & 1:
                    crc = (crc >> 1) ^ 0xA001
                else:
                    crc >>= 1
        return struct.pack('<H', crc & 0xFFFF)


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
    print_available_ports()
    
    print("测试串口管理器...")
    manager = create_serial_manager()
    
    if manager.is_connected:
        print(f"\n连接状态: {manager.get_connection_status()}")
        
        print("\n读取数据测试 (持续读取，按Ctrl+C停止):")
        try:
            import time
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
