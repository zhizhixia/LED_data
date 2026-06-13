"""
项目配置文件
"""

EXCEL_CONFIG = {
    "file_path": r"C:\Users\17992\Desktop\LED显示execl版本20260318.xls",  #excel文件路径
    "sheet_name": "data",  #excel工作表名称
    "data_rows": 70,  #数据行数
    "update_interval": 2.0,  #更新间隔（秒）
}

SERIAL_CONFIG = {
    "port": "COM6",  #串口端口
    "baud_rate": 115200,  #波特率
    "data_bits": 8,  #数据位
    "stop_bits": 1,  #停止位
    "parity": "N",  #校验位
    "timeout": 2.0,  #超时时间（秒）
    "data_offset": 7,  #IEEE754浮点数起始偏移字节数
    "data_offset_int16": 191,  #INT16整数起始偏移字节数（IEEE754到此为止）
    "frame_length": 233,  #完整数据帧长度（字节）
    "frame_header": "05 10 00 00 00 70 E0",  #帧头固定字节（7字节）
}

WPS_CONFIG = {
    "app_names": [
        ("Ket.Application", "WPS表格"),
        ("ET.Application", "WPS表格(旧版)"),
        ("Excel.Application", "Microsoft Excel"),
        ("Kwps.Application", "WPS文字"),
    ],
    "reconnect_cooldown": 5,
    "max_retries": 3,
}
