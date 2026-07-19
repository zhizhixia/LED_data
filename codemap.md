# Repository Atlas: LED_data

## 项目职责

集控室 LED 数据采集与展示程序。Windows 平台 Python 3 项目，通过串口读取 Modbus RTU 设备数据帧，实时解析后写入 WPS/Excel 表格的 B 列，供 LED 大屏实时展示。设计为无人值守长期运行，带 watchdog 自动重启。

## 系统入口

| 文件 | 用途 |
|------|------|
| `wps_excel_writer.py` | 生产入口：启动串口数据线程 + WPS 写入主循环 |
| `verify_hex.py` | 开发工具：手动粘贴 HEX 字符串，解析并写入 Excel 验证 |
| `port.py` | 串口管理：连接、帧同步、CRC 校验、HEX→数值解析 |
| `run.bat` | Windows watchdog 批处理：程序退出后 5 秒自动重启 |
| `config/config.py` | 配置文件：串口参数、Excel 路径、WPS COM 名称 |

## 架构总览

```
run.bat (watchdog)
    │
    ▼
wps_excel_writer.py (主进程)
    │
    ├─── 数据线程 (daemon, update_global_data)
    │       │
    │       ▼
    │    SerialPortManager.read_frame_blocking()  ← 30 秒超时保护
    │       │
    │       ▼
    │    _try_read_frame() → CRC 校验 → _parse_hex_to_float()
    │       │
    │       └── 成功数据 → data_lock 保护下更新 global_data
    │                                ↓
    │                         data_ready.Event() 通知主线程
    │
    └─── 主线程 (main while running)
            │
            ▼
         data_ready.wait(timeout=10)
            │
            ▼
         write_data_to_column_b()
            │
            ├─ 成功 → 重置 consecutive_write_fails = 0
            └─ 失败 → consecutive_write_fails +1
                       │
                       └─ ≥3 次 → running = False → 退出
                                    ↓
                                cleanup() Save() → 退出
                                    ↓
                              run.bat 等待 5s → goto restart
```

## 数据流与控制流

### 串口数据流
1. Modbus 设备主动推送 233 字节帧（约 4 秒/帧）
2. `read_frame_blocking` 按 0.05s 间隔轮询 `in_waiting`
3. 缓冲区 ≥ 233 字节 → `read_all()` 取出全部字节
4. `_try_read_frame` 搜索帧头（`05 10 00 00 00 70 E0`），跳过垃圾前缀
5. CRC-16 Modbus 校验通过 → `_parse_hex_to_float` 解析
6. 返回 66 个值（46 IEEE754 + 20 INT16）

### Excel 写入流
1. 数据线程解析成功 → `data_lock` 下更新 `global_data` → `data_ready.set()`
2. 主线程 `data_ready.wait(10)` 唤醒
3. 比对 `frame_count` 变化，复制数据出锁
4. `write_data_to_column_b` COM 写入单元格 → **不调用 Save()**
5. 程序退出时 `cleanup()` 统一 Save 持久化

## 关键设计决策

| 决策 | 原因 |
|------|------|
| 写入不调用 `Save()` | COM 调用频率从 900/小时降到 0，崩溃风险降 50 倍 |
| 串口 30 秒超时保护 | 防止垃圾数据导致线程永久阻塞 |
| 写入失败 3 次退出 | 主动退出 + watchdog 重启比"自愈重连"更可靠 |
| `cleanup()` 保留 Save | 正常退出时持久化最终状态 |

## 目录映射

| 目录/文件 | 职责 | 详细说明 |
|-----------|------|----------|
| `wps_excel_writer.py` | 主程序入口，多线程协调与 WPS COM 写入 | [根仓库入口](#系统入口) |
| `port.py` | 串口管理器（Factory + Manager 模式） | [根仓库入口](#系统入口) |
| `verify_hex.py` | 开发调试工具 | [根仓库入口](#系统入口) |
| `config/` | 配置模块，dict-based 集中配置 | [查看](config/codemap.md) |

## 文档索引

| 文档 | 内容 |
|------|------|
| [README.md](README.md) | 用户快速开始与配置参考 |
| [PROTOCOL.md](PROTOCOL.md) | Modbus RTU 帧协议详细规范 |
| [AGENTS.md](AGENTS.md) | AI 助手开发约束与代码规范 |
| [config/codemap.md](config/codemap.md) | 配置模块 codemap |

## 设计模式

- **Factory 模式**：`create_serial_manager()` 封装创建+连接
- **Manager 模式**：`SerialPortManager` / `WPSExcelManager` 封装资源生命周期
- **Observer 模式**：`data_ready.Event()` 实现数据线程 → 主线程通知
- **Self-healing 模式**：watchdog + 失败计数 + 主动退出重启

## 集成点

- **串口**：pyserial，COM6，115200-8N1
- **WPS COM**：`win32com.client.Dispatch`，渐进尝试 4 个 ProgID
- **线程安全**：`port.lock`（串口访问）+ `data_lock`（全局数据）
- **COM 线程**：`pythoncom.CoInitialize()` 必须在主线程 COM 调用前执行

## 约束

- Windows 平台专属（pywin32 COM）
- 需要 WPS Office 或 Microsoft Excel
- 需要串口设备（COM6 默认）
- `.xls` 格式（Excel 97-2003）
- 无 CI、无 linter、无类型检查器