"""
串口数据读取模块
功能：配置串口连接、读取HEX数据、IEEE754浮点数转换
"""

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
    """
    串口管理器类
    负责串口的配置、连接、HEX数据读取和IEEE754浮点数转换
    """
    
    def __init__(self, port_name=None, baud_rate=None, data_bits=None, 
                 stop_bits=None, parity=None, timeout=None):
        """
        初始化串口管理器
        参数均可选，未指定时使用config中的默认值
        """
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
        """
        列出所有可用的串口
        返回：可用串口列表
        """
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
        """
        连接串口
        返回：True表示成功，False表示失败
        """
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
        """
        断开串口连接
        """
        if self.serial_conn and self.serial_conn.is_open:
            try:
                self.serial_conn.close()
                print(f"[INFO] 串口 {self.port_name} 已断开")
            except Exception as e:
                print(f"[WARNING] 关闭串口时出错: {e}")
        
        self.is_connected = False
    
    def reconnect(self):
        """
        重新连接串口
        返回：True表示成功，False表示失败
        """
        self.disconnect()
        time.sleep(1)
        return self.connect()
    
    def read_data(self, expected_values=None):
        """
        从串口读取HEX数据并转换为浮点数
        数据格式：从第8个字节开始，每4个字节为一组IEEE754单精度浮点数
        参数：expected_values - 期望读取的浮点数个数
        返回：浮点数列表，读取失败返回None
        """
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
        """阻塞式读取一帧有效数据，支持超时退出"""
        if expected_values is None:
            from config import EXCEL_CONFIG
            expected_values = EXCEL_CONFIG["data_rows"]

        max_consecutive_none = int(timeout_seconds / 0.05)   # 30s ÷ 0.05s = 600次
        consecutive_none = 0

        while self.is_connected and self.serial_conn:
            with self.lock:
                if not self.is_connected or not self.serial_conn:
                    return None
                if self.serial_conn.in_waiting < self.frame_length:
                    raw_bytes = None
                else:
                    raw_bytes = self.serial_conn.read_all()

            if raw_bytes is None:
                consecutive_none += 1
                if consecutive_none >= max_consecutive_none:
                    print(f"[WARNING] 串口读取超时（{timeout_seconds}秒内无有效帧），退出阻塞读取")
                    return None
                time.sleep(0.05)
                continue

            result = self._try_read_frame(raw_bytes, expected_values)
            if result is not None:
                return result

            # 有数据但帧无效（校验失败等），也计入无帧计数
            consecutive_none += 1
            if consecutive_none >= max_consecutive_none:
                print(f"[WARNING] 串口读取超时（{timeout_seconds}秒内无有效帧），退出阻塞读取")
                return None
            time.sleep(0.05)

        return None
    
    def _parse_hex_to_float(self, raw_bytes, expected_values):
        """
        解析HEX数据
        - data_offset 到 data_offset_int16 之间：IEEE754单精度浮点数（每4字节）
        - data_offset_int16 之后：INT16整数（每2字节）
        参数：
            raw_bytes: 原始字节数据
            expected_values: 期望的数据个数
        返回：数值列表
        """
        try:
            if len(raw_bytes) < self.data_offset:
                print(f"[WARNING] 数据长度不足: 收到{len(raw_bytes)}字节")
                return None
            
            float_values = []
            
            ieee754_start = self.data_offset
            ieee754_end = self.data_offset_int16
            ieee754_bytes = ieee754_end - ieee754_start
            ieee754_count = ieee754_bytes // 4
            
            for i in range(ieee754_count):
                start_idx = ieee754_start + i * 4
                if start_idx + 4 <= len(raw_bytes):
                    float_bytes = raw_bytes[start_idx:start_idx + 4]
                    float_value = self._bytes_to_float(float_bytes)
                    float_values.append(round(float_value, 4))
            
            int16_start = self.data_offset_int16
            int16_end = self.frame_length - 2
            int16_idx = 0
            while True:
                start_idx = int16_start + int16_idx * 2
                if start_idx + 2 <= int16_end:
                    int16_bytes = raw_bytes[start_idx:start_idx + 2]
                    int16_value = self._bytes_to_int16(int16_bytes)
                    float_values.append(int16_value)
                    int16_idx += 1
                else:
                    break
            
            if float_values:
                print(f"[INFO] 解析数据成功: IEEE754({ieee754_count}个), INT16({int16_idx}个)")
                return float_values
            else:
                return None
                
        except Exception as e:
            print(f"[ERROR] HEX数据解析失败: {e}")
            return None
    
    def _bytes_to_float(self, byte_data):
        """
        将4个字节转换为IEEE754单精度浮点数（大端序）
        参数：byte_data - 4字节数据
        返回：浮点数值
        """
        try:
            float_value = struct.unpack('>f', byte_data)[0]
            return float_value
        except struct.error as e:
            print(f"[ERROR] IEEE754转换失败: {e}")
            return 0.0
    
    def _bytes_to_int16(self, byte_data):
        """
        将2个字节转换为INT16整数（大端序）
        参数：byte_data - 2字节数据
        返回：整数值
        """
        try:
            int_value = struct.unpack('>h', byte_data)[0]
            return int_value
        except struct.error as e:
            print(f"[ERROR] INT16转换失败: {e}")
            return 0
    
    @staticmethod
    def _crc16(data):
        """
        Modbus CRC-16 校验
        参数：data - 待校验字节数据
        返回：2字节校验值（小端序）
        """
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
        """
        获取连接状态信息
        返回：状态字典
        """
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
    """
    工厂函数：创建并连接串口管理器
    参数：
        port_name: 串口名称（可选）
        baud_rate: 波特率（可选）
    返回：SerialPortManager实例
    """
    manager = SerialPortManager(
        port_name=port_name,
        baud_rate=baud_rate
    )
    manager.connect()
    return manager


def print_available_ports():
    """
    打印所有可用的串口信息
    """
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
