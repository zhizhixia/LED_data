"""
HEX数据验证程序
功能：手动输入HEX数据，解析为浮点数并写入Excel
"""

import struct
import win32com.client
import pythoncom
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import EXCEL_CONFIG, SERIAL_CONFIG, WPS_CONFIG


def hex_string_to_bytes(hex_string):
    """
    将HEX字符串转换为字节数组
    参数：hex_string - HEX字符串，如 "AA BB CC DD" 或 "AABBCCDD"
    返回：字节数组
    """
    hex_string = hex_string.replace(" ", "").replace(",", "").replace("\n", "").replace("\t", "")
    
    if len(hex_string) % 2 != 0:
        print(f"[ERROR] HEX字符串长度必须是偶数，当前长度: {len(hex_string)}")
        return None
    
    try:
        byte_data = bytes.fromhex(hex_string)
        print(f"[INFO] 成功解析HEX字符串，共 {len(byte_data)} 字节")
        print(f"       原始数据: {byte_data.hex(' ').upper()}")
        return byte_data
    except ValueError as e:
        print(f"[ERROR] HEX字符串格式错误: {e}")
        return None


def parse_hex_to_float(byte_data, expected_values=None):
    """
    解析HEX数据
    - data_offset 到 data_offset_int16 之间：IEEE754单精度浮点数（每4字节）
    - data_offset_int16 之后：INT16整数（每2字节）
    参数：
        byte_data: 字节数据
        expected_values: 期望的数据个数（未使用，自动计算）
    返回：数值列表
    """
    data_offset = SERIAL_CONFIG["data_offset"]
    data_offset_int16 = SERIAL_CONFIG["data_offset_int16"]
    
    if len(byte_data) < data_offset:
        print(f"[WARNING] 数据长度不足: 收到{len(byte_data)}字节")
        return []
    
    float_values = []
    
    ieee754_start = data_offset
    ieee754_end = data_offset_int16
    ieee754_bytes = ieee754_end - ieee754_start
    ieee754_count = ieee754_bytes // 4
    
    print(f"\n[INFO] IEEE754解析: 字节[{ieee754_start}-{ieee754_end}], 共{ieee754_count}个浮点数")
    for i in range(ieee754_count):
        start_idx = ieee754_start + i * 4
        if start_idx + 4 <= len(byte_data):
            float_bytes = byte_data[start_idx:start_idx + 4]
            float_value = struct.unpack('>f', float_bytes)[0]
            float_values.append(round(float_value, 4))
            print(f"       字节[{start_idx}-{start_idx + 3}]: "
                  f"{float_bytes.hex(' ').upper()} -> {float_values[-1]}")
    
    int16_start = data_offset_int16
    int16_idx = 0
    print(f"\n[INFO] INT16解析: 从字节[{int16_start}]开始")
    while True:
        start_idx = int16_start + int16_idx * 2
        if start_idx + 2 <= len(byte_data):
            int16_bytes = byte_data[start_idx:start_idx + 2]
            int16_value = struct.unpack('>h', int16_bytes)[0]
            float_values.append(int16_value)
            print(f"       字节[{start_idx}-{start_idx + 1}]: "
                  f"{int16_bytes.hex(' ').upper()} -> {int16_value}")
            int16_idx += 1
        else:
            break
    
    print(f"\n[RESULT] 共解析: IEEE754({ieee754_count}个) + INT16({int16_idx}个) = {len(float_values)}个数据")
    return float_values


class ExcelWriter:
    """
    Excel写入器类
    负责连接WPS/Excel并写入数据
    """
    
    def __init__(self, file_path=None, sheet_name=None):
        self.file_path = file_path or EXCEL_CONFIG["file_path"]
        self.sheet_name = sheet_name or EXCEL_CONFIG["sheet_name"]
        self.wps_app = None
        self.workbook = None
        self.worksheet = None
    
    def initialize(self):
        """
        初始化Excel连接
        返回：True表示成功，False表示失败
        """
        try:
            pythoncom.CoInitialize()
            
            for app_name, app_desc in WPS_CONFIG["app_names"]:
                try:
                    self.wps_app = win32com.client.Dispatch(app_name)
                    self.wps_app.Visible = True
                    self.wps_app.DisplayAlerts = False
                    
                    self.workbook = self.wps_app.Workbooks.Open(self.file_path)
                    self.worksheet = self.workbook.Worksheets(self.sheet_name)
                    
                    print(f"[INFO] 成功连接到 {app_desc} 并打开文件")
                    return True
                except Exception:
                    continue
            
            print("[ERROR] 无法连接到WPS表格或Excel")
            return False
            
        except Exception as e:
            print(f"[ERROR] 初始化失败: {e}")
            return False
    
    def write_data(self, data):
        """
        将数据写入Excel的B列
        参数：data - 数据列表
        """
        try:
            for i, value in enumerate(data):
                row = i + 1
                self.worksheet.Cells(row, 2).Value = value
            
            self.workbook.Save()
            print(f"[INFO] 数据已写入Excel B列: {data}")
            return True
        except Exception as e:
            print(f"[ERROR] 写入Excel失败: {e}")
            return False
    
    def cleanup(self):
        """
        清理资源
        """
        try:
            if self.workbook:
                self.workbook.Save()
                self.workbook.Close(SaveChanges=True)
        except:
            pass
        
        try:
            if self.wps_app:
                self.wps_app.Quit()
        except:
            pass
        
        try:
            pythoncom.CoUninitialize()
        except:
            pass


def main():
    """
    主函数
    """
    print("=" * 60)
    print("HEX数据验证程序")
    print(f"目标文件: {EXCEL_CONFIG['file_path']}")
    print(f"目标工作表: {EXCEL_CONFIG['sheet_name']}")
    print(f"IEEE754偏移: {SERIAL_CONFIG['data_offset']} 字节")
    print(f"INT16偏移: {SERIAL_CONFIG['data_offset_int16']} 字节")
    print("=" * 60)
    
    print("\n数据格式说明:")
    print(f"  - 字节[{SERIAL_CONFIG['data_offset']}-{SERIAL_CONFIG['data_offset_int16']-1}]: IEEE754单精度浮点数（每4字节，大端序）")
    print(f"  - 字节[{SERIAL_CONFIG['data_offset_int16']}...]: INT16整数（每2字节，大端序）")
    print("\n输入示例:")
    print("  AA BB CC DD EE FF 11 42 84 D1 6B ...")
    print("")
    
    excel_writer = ExcelWriter()
    
    if not excel_writer.initialize():
        print("[ERROR] 无法初始化Excel，程序退出")
        return
    
    print("\n" + "-" * 60)
    print("输入 'q' 退出程序")
    print("-" * 60 + "\n")
    
    while True:
        try:
            user_input = input("请输入HEX数据: ").strip()
            
            if user_input.lower() == 'q':
                print("[INFO] 退出程序")
                break
            
            if not user_input:
                continue
            
            byte_data = hex_string_to_bytes(user_input)
            
            if byte_data:
                float_values = parse_hex_to_float(byte_data)
                
                if float_values:
                    excel_writer.write_data(float_values)
                else:
                    print("[ERROR] 未能解析出有效数据")
            
            print()
            
        except KeyboardInterrupt:
            print("\n[INFO] 退出程序")
            break
        except Exception as e:
            print(f"[ERROR] 发生错误: {e}")
    
    excel_writer.cleanup()
    print("[INFO] 程序已退出")


if __name__ == "__main__":
    main()
