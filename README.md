# 集控室 LED 数据采集程序

通过串口读取 Modbus RTU 设备数据，实时解析后写入 Excel 表格 B 列。

## 功能

- 串口连接（COM6，115200 baud，8N1）
- Modbus RTU 帧同步、CRC-16 校验
- 解析 IEEE754 单精度浮点数（46 个）和 INT16 整数（20 个）
- 事件驱动写入 WPS / Excel（数据就绪即写，无定时轮询）
- WPS / Excel 断连自动重连

## 环境要求

- Windows 操作系统
- Python 3.9+
- WPS Office 或 Microsoft Excel
- 串口设备（COM6）

## 安装

```powershell
pip install pywin32 pyserial
```

## 快速开始

1. 编辑 `config/config.py`，修改串口端口和 Excel 文件路径：

```python
SERIAL_CONFIG = {
    "port": "COM6",       # 你的串口号
    ...
}

EXCEL_CONFIG = {
    "file_path": r"你的Excel文件路径.xls",
    ...
}
```

2. 运行主程序：

```powershell
cd execl
python wps_excel_writer.py
```

3. 或双击 `run.bat`（Windows 桌面快捷方式）。

## 配置参考

### 串口参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| `port` | COM6 | 串口端口 |
| `baud_rate` | 115200 | 波特率 |
| `data_bits` | 8 | 数据位 |
| `stop_bits` | 1 | 停止位 |
| `parity` | N | 校验位 |
| `timeout` | 2.0 | 超时（秒） |
| `data_offset` | 7 | IEEE754 浮点数起始偏移 |
| `data_offset_int16` | 191 | INT16 整数起始偏移 |
| `frame_length` | 233 | 数据帧长度（字节） |
| `frame_header` | 05 10 00 00 00 70 E0 | 帧头 |

### Excel 参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| `file_path` | 目标文件路径 | Excel 文件 |
| `sheet_name` | data | 工作表名称 |
| `data_rows` | 70 | 写入行数 |
| `update_interval` | 2.0 | 更新间隔（秒） |

## 数据协议

基于 **Modbus RTU**，一帧 233 字节：

| 字节 | 字段 | 说明 |
|---|---|---|
| 0 | 从站地址 | 固定 05 |
| 1 | 功能码 | 10（预置多个寄存器） |
| 2–3 | 起始地址 | 00 00 |
| 4–5 | 寄存器数量 | 00 70（112 个） |
| 6 | 数据字节数 | E0（224 字节） |
| 7–190 | IEEE754 浮点数 | 46 个，大端序 |
| 191–230 | INT16 整数 | 20 个，大端序 |
| 231–232 | CRC-16 | Modbus 校验 |

解析结果按顺序写入 Excel 的 `data` 工作表 B 列（B1 起）。

详细说明见 [PROTOCOL.md](PROTOCOL.md)。

## 项目结构

```
execl/
├── wps_excel_writer.py   # 主程序：串口读取 → Excel 写入
├── port.py               # 串口管理：连接、帧同步、CRC 校验、数据解析
├── verify_hex.py         # 验证工具：手动粘贴 HEX 数据测试解析
├── config/
│   ├── __init__.py
│   └── config.py         # 配置文件
├── requirements.txt      # 依赖
├── realdata.txt          # 真实数据样本（参考）
├── PROTOCOL.md           # 数据协议详细说明
├── AGENTS.md             # AI 助手指令
└── run.bat               # Windows 一键启动脚本

```

## 验证工具

在不连接串口设备的情况下，可以用 `verify_hex.py` 测试数据解析：

```powershell
python verify_hex.py
```

粘贴 HEX 数据（从 `realdata.txt` 复制完整一行）即可验证解析结果是否正确写入 Excel。

## 注意事项

- **仅支持 Windows**（依赖 `pywin32` COM 自动化）
- 需要 WPS 或 Microsoft Excel 已安装
- Excel 文件使用 `.xls` 格式（Excel 97-2003）
- 程序必须从 `execl/` 目录运行（`sys.path` 依赖）
- 串口设备每约 4 秒推送一帧数据，程序被动接收
- 数据到达后立即写入 Excel，无固定定时延迟

## 许可证

MIT
