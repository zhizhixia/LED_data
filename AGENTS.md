# AGENTS.md — 集控室LED程序

集控室 LED 数据采集程序：Windows 平台 Python 3 项目，通过串口读取 Modbus RTU 数据帧，实时解析后写入 WPS/Excel 表格 B 列供 LED 大屏展示。设计为无人值守长期运行。

## Repository Map

完整 codemap 位于项目根目录 `codemap.md`。

开始任何任务前，请先阅读 `codemap.md` 了解：
- 项目架构和入口点
- 目录职责和设计模式
- 数据流与模块间集成点

深入某个目录的工作，另外阅读该目录的 `codemap.md`（当前仅 `config/codemap.md`）。

## 入口文件

| 文件 | 用途 |
|------|------|
| `wps_excel_writer.py` | 生产入口：启动串口数据线程 + WPS 写入主循环（每帧触发） |
| `verify_hex.py` | 开发工具：手动粘贴 HEX 字符串，解析并写入 Excel 验证 |
| `port.py` | 串口管理：连接、帧同步、CRC 校验、HEX→float/int 解析 |
| `run.bat` | Windows watchdog 批处理：程序退出后 5 秒自动重启 |

## 快速命令

```powershell
# 生产程序部署运行（双击或命令行启动 watchdog）
run.bat

# 直接运行主程序（无 watchdog 自动重启）
python wps_excel_writer.py

# HEX 验证工具（手动粘贴）
python verify_hex.py

# 安装依赖
pip install pywin32 pyserial
```

## 配置

集中配置在 `config/config.py`，关键参数：

- **串口**：COM6，115200-8N1，读超时 2.0s
- **数据协议**（字节偏移 0-based）：
  - 字节 0–6：Modbus 头（`05 10 00 00 00 70 E0`）
  - 字节 7–190：IEEE754 32 位浮点数，大端序，46 个
  - 字节 191–230：INT16 有符号整数，大端序，20 个
  - 字节 231–232：Modbus CRC-16（小端）
  - 解析后共 **66 个有效值**，写入 `data` 工作表 B1:B66
- **Excel**：写 `data` 工作表 B 列（`Cells(row, 2)`），共 70 行（后 4 行预置 0.0）
- **目标文件**（hardcoded）：`C:\Users\xzh\Desktop\LED显示execl版本20260318.xls`
- **WPS COM 名称**（按优先级）：`Ket.Application` → `ET.Application` → `Excel.Application` → `Kwps.Application`

## 架构与关键特性

- **sys.path hack**：所有模块都执行 `sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))`，以便从父目录导入 `config`。脚本必须从项目根目录运行。
- **线程模型**：`wps_excel_writer.py` 启动 daemon 线程 (`update_global_data`) 进行串口读取，主线程处理 Excel 写入。`data_lock` (`threading.Lock()`) 保护 `global_data`；`data_ready` (`threading.Event()`) 实现线程间通知。
- **Save 策略**：写入单元格后**不调用 `Save()`**（数据已在 WPS 窗口实时显示），仅在程序退出时 `cleanup()` 保存一次。COM 调用频率从 900 次/小时降到 0 次/小时。
- **WPS 重连**：`max_retries=3`，`reconnect_cooldown=5s`。写入失败累计 3 次后程序主动退出，依赖 watchdog 重启。
- **串口超时保护**：`read_frame_blocking` 默认 30 秒无有效帧即退出，防止垃圾数据导致线程永久阻塞。
- **pythoncom.CoInitialize()** 必须在 COM Dispatch 之前调用。
- **大端序**：IEEE754 用 `struct.unpack('>f')`，INT16 用 `struct.unpack('>h')`，CRC-16 用 `struct.pack('<H')` 小端。
- **浮点数处理**：所有 IEEE754 值经 `round(value, 4)` 写入。

## 容错路径

```
串口断线      → reconnect (限 5 次) → 失败则 running=False 退出
串口垃圾数据   → 30 秒超时退出 → 进入重连流程
WPS 崩溃      → 写入失败累计 3 次 → running=False 退出
程序自身退出  → run.bat 等待 5 秒 → goto restart 重启
```

## 依赖

```
pywin32>=305    # COM 自动化（Windows 专属）
pyserial>=3.5   # 串口 I/O
```

## 测试与验证

无测试套件。不连接串口时可用 `verify_hex.py` 手动粘贴 `realdata.txt` 中的 HEX 数据来验证解析与写入流程。

开发稳定性测试（mock）覆盖了：
- `read_frame_blocking` 30 秒超时返回 None
- `read_frame_blocking` 立即返回有效帧
- CRC-16 通过 / 篡改失败
- `_parse_hex_to_float` 返回 46 + 20 = 66 个值
- `write_data_to_column_b` 连续 3 次失败触发退出
- `run.bat` watchdog 结构验证
- `verify_hex.py` 私有方法兼容性

## 约束

- **Windows 专属**（pywin32 COM 自动化）
- 需要 WPS Office 或 Microsoft Excel 已安装
- 需要串口设备（COM6 默认，可改 `config.py`）
- 使用 `.xls` 格式（Excel 97-2003）
- 无 CI、无 linter、无类型检查器配置
- 项目根目录应在工作目录运行（`sys.path` hack 依赖）

## 语言规范

- 注释、docstring、日志、错误信息使用**简体中文**
- 变量名、函数名、类名、文件名使用英文
- Commit message 中文，格式：`类型: 描述`