# LED_data 代码地图

Windows 上的串口采集程序：接收设备主动推送的固定布局帧，把最新数据写入 WPS/Excel，供 LED 大屏读取。

## 系统入口

| 文件 | 维护时从这里查 |
|---|---|
| `run.bat` | 切换到脚本目录，用 Conda 的 `port` 环境启动 Python；进程退出后等待 5 秒再启动。不会监测线程或窗口是否仍更新。 |
| `wps_excel_writer.py` | `main()` 启动串口采集线程，在主线程打开工作簿、写入和清理 COM。 |
| `port.py` | `SerialPortManager` 负责串口开关、读帧和字段解析；直接执行此文件会枚举并尝试连接串口。 |
| `verify_hex.py` | `main()` 打开目标工作簿，交互输入 HEX；不接串口，但会写表。 |
| `config/` | [配置项与引用位置](config/codemap.md)。 |

## 串口接收

`update_global_data()` 调用 `read_frame_blocking()`。串口锁下检查 `in_waiting`，足一帧才调用 `read_all()`，之后出锁校验和解析。`_try_read_frame()` 只检查本次读出的首个帧头：头后不足一帧或 CRC 不匹配即返回 `None`，不留残字节，也不再搜索第二个帧头。同一批中即使有后续完整帧，也不会另行处理。

等待预算是 `int(timeout_seconds / 0.05)` 次无有效帧的轮询；未凑足字节和校验失败都计数。默认参数 `30` 用于计算预算，不是墙钟截止时间。预算用完返回 `None`，不改变连接标志；仍标为连接时，采集线程会再次读取。只有连接标志为否时才走最多 5 次的重连分支。阻塞读取里的串口 I/O 异常没有被采集线程捕获，线程异常退出不等同于进程退出。另一个入口 `read_data()` 只检查一轮，读取和处理都在串口锁内，捕获异常后返回 `None`。

`_parse_hex_to_float()` 依配置偏移切出大端 IEEE754 和有符号 INT16，浮点值经 `round(value, 4)`。`expected_values` 保留给既有调用方，不控制输出数量。`verify_hex.py` 直接调用这一层，跳过串口的帧头、完整帧长度和 CRC 检查；长度达到解析起点但仍不完整的输入，缺失的 INT16 字段可能以 `0` 返回。字段布局见 [PROTOCOL.md](PROTOCOL.md)。

## 数据交接与表格写入

1. 采集线程将解析结果转为浮点数并舍入，转换捕获到 `ValueError` 或 `TypeError` 时填 `0.0`；只保留前 `data_rows` 项，不补齐。在 `data_lock` 下替换 `global_data` 并递增 `frame_count`，出锁后通知 `data_ready`。
2. 主线程等通知或等待 10 秒超时，比较帧号。帧号未变则跳过；有新帧时在锁内复制最新数据并记为已取，出锁清除通知再调用 COM。不逐帧排队；一次写入调用最终失败，不会再取同一帧号。
3. `WPSExcelManager.initialize()` 在调用线程先执行 `CoInitialize()`，再按配置顺序尝试打开工作簿与目标工作表。初始化失败，生产入口断开串口并返回，不经过主循环的 `finally`；手动工具也会直接返回。
4. `write_data_to_column_b()` 批量写 B1 到 B`len(data)`，不保存，也不动其余行。单次调用由 `max_retries` 限制尝试次数；主循环另计连续失败的调用次数，3 次才退出，成功会清零。
5. `_reconnect()` 受冷却限制，尝试关闭旧工作簿时用 `SaveChanges=False`。生产主循环的 `finally` 先断开串口，再由 `cleanup()` 尝试 `Save()`、`Close(SaveChanges=True)`、退出应用和释放 COM。若 `Save()` 抛异常，同一个块里的 `Close()` 会跳过，之后仍会尝试退出应用和释放 COM。

## 目录映射与文档索引

- [README.md](README.md)：安装、配置、启停和排查。
- [PROTOCOL.md](PROTOCOL.md)：串口帧布局及数据解释。
- [config/codemap.md](config/codemap.md)：配置模块。
- [AGENTS.md](AGENTS.md)：开发和维护约束。仓库没有内置测试套件、CI、linter 或类型检查器配置。
