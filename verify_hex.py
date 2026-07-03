"""
HEX数据验证程序
功能：手动输入HEX数据，解析为浮点数并写入Excel
"""

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import EXCEL_CONFIG, SERIAL_CONFIG
from port import SerialPortManager
from wps_excel_writer import WPSExcelManager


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
        return byte_data
    except ValueError as e:
        print(f"[ERROR] HEX字符串格式错误: {e}")
        return None


def main():
    print("=" * 60)
    print("HEX数据验证程序")
    print(f"目标文件: {EXCEL_CONFIG['file_path']}")
    print(f"目标工作表: {EXCEL_CONFIG['sheet_name']}")
    print(f"帧长度: {SERIAL_CONFIG['frame_length']} 字节")
    print("=" * 60)

    print("\n输入 'q' 退出程序\n")

    excel = WPSExcelManager()

    if not excel.initialize():
        print("[ERROR] 无法初始化Excel，程序退出")
        return

    parser = SerialPortManager()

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
                values = parser._parse_hex_to_float(byte_data, EXCEL_CONFIG["data_rows"])
                if values:
                    excel.write_data_to_column_b(values)
                else:
                    print("[ERROR] 未能解析出有效数据")

            print()

        except KeyboardInterrupt:
            print("\n[INFO] 退出程序")
            break
        except Exception as e:
            print(f"[ERROR] 发生错误: {e}")

    excel.cleanup()
    print("[INFO] 程序已退出")


if __name__ == "__main__":
    main()