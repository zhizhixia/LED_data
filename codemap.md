# LED_data 代码地图

Windows 集控室 LED 采集程序。串口被动接收数据，采集任务只保留最新有效快照，写表线程将数值批量交给 WPS 或 Excel。界面和命令行共用同一套接收、重连和写表逻辑。

## 入口和边界

| 文件 | 职责 |
|---|---|
| [led_gui.py](led_gui.py) | `main()` 创建中文 Tk 窗口与滚动日志。`LedApp` 只在主线程操作控件，按需启动枚举线程或写表线程。启动待机。 |
| [wps_excel_writer.py](wps_excel_writer.py) | `main()` 保留命令行启动即采集行为，在主线程执行 `Acquisition.run()`。`WPSExcelManager` 管理 COM。 |
| [acquisition.py](acquisition.py) | `Acquisition` 持有单轮任务的条件变量、停止事件、状态和最新值。每轮新建实例。 |
| [port.py](port.py) | `SerialPortManager` 管理串口和帧同步。`parse_preview_hex()`、`demo_hex()` 只处理内存数据。直接执行该文件会枚举并尝试连接串口。 |
| [led_settings.py](led_settings.py) | `Settings` 解析表单和 JSON，保存时用同目录临时文件替换。用户级配置独立于源码配置。 |
| [led_log.py](led_log.py) | `GuiLog` 将中文分级文本同时写入有界队列和滚动文件。文件不可写时通过队列报告。 |
| [config/](config/codemap.md) | 协议、串口、工作簿、COM 重试参数。仅源码部署导入 [source_workbook.py](source_workbook.py) 的原始默认文件名。 |
| [verify_hex.py](verify_hex.py) | 旧工具直接调用字段解析和写表接口，不接串口。它会打开、修改并保存工作簿。 |
| [run.bat](run.bat) | 在 Conda 的 `port` 环境中循环启动命令行入口，进程退出后等待 5 秒。它不监视 GUI。 |
| [build.bat](build.bat) | 从项目根目录构建窗口版单文件，构建依赖见 [requirements-build.txt](requirements-build.txt)。 |

## 字节流到快照

1. `SerialPortManager.connect()` 打开端口。`read_frame_blocking()` 以单调时钟设置 30 秒有效帧截止时间。驱动有积压时一次最多读 64 KiB，空闲时阻塞等待足以组成一帧的字节，随后合并已到达的字节。单次驱动超时受剩余时间限制。`read_data()` 只处理当前已到达的字节。
2. `_try_read_frame(raw_bytes, expected_values)` 拼接上次尾部并搜索固定帧头。完整候选帧按原查表 CRC-16 校验。错误时从该头后一字节继续找，有效时跨过整帧。只留不足一帧的尾部或可能组成帧头的后缀，断开时清空。
3. 有效帧全部计数，每批仅将最后一个有效帧交给 `_parse_hex_to_float()`。完整数据体用缓存的 `Struct` 一次解包，46 个大端 Float32 舍入四位小数后接 20 个大端有符号 INT16。校验码为小端，字段布局见 [PROTOCOL.md](PROTOCOL.md)。
4. `expected_values` 保留原调用签名，不决定字段数。手工解析小于偏移起点时返回 `None`，否则跳过残缺浮点数，缺少的整数填零。离线预览独立检查长度、固定头和 CRC，拒绝噪声、短帧和多帧，永不进入写表任务。

## 线程、写表和退出

- `Acquisition.run()` 先连接串口，再启动 `_receive()`，在调用线程中初始化 Office、执行 `_write_latest()`、最终清理。GUI 使用后台写表线程，命令行使用主线程。两个入口都只在该线程创建和使用 COM 对象。
- `_receive()` 在同一 `Condition` 下替换不可变数值元组、有效帧号和最近收帧时间，并通知消费者。`_write_latest()` 在锁内按帧号取最新快照，锁外调用 COM。慢写期间的更新合并为一次，失败后不把旧帧重新排队。
- 读异常或有效帧超时后最多重连 5 次，重连成功后仍需收到有效帧才清零次数。未预期的工作线程异常会记录故障、设置停止事件并唤醒等待者。
- `WPSExcelManager.initialize()` 在写表线程调用 `CoInitialize()` 后，按配置顺序用 `DispatchEx` 请求独立实例。检查已有同名簿、工作簿集合变化和只读状态，每个失败候选独立释放。进程归属无法确认时保留应用。
- `write_data_to_column_b()` 构造二维列，默认一次赋给 `Range("B1:B66").Value`。命令行在交给写表方法前按 `data_rows` 截取，手工短输入只写实际行数，越过 B66 的请求被拒绝。单次调用最多尝试 3 次，重连冷却 5 秒。连续 3 次调用均失败结束任务，成功清零。
- `stop()` 设置共享事件并通知条件变量。写表线程取消挂起的串口读取，等读线程退出，断开端口并调用 `cleanup()`。正常收尾保存一次，重连时不保存旧簿。保存失败保留窗口供人工处理。退出应用前再次确认没有其他工作簿，结束时释放 COM。
- `LedApp._poll()` 在 Tk 主线程读取 `Status` 副本与日志。运行期间每约 200 毫秒刷新，待机时每约 500 毫秒检查。线程结束后读取最终状态，关窗等收尾完成再销毁窗口。预览结果仅存在于界面，编辑或切换来源时清空。

## 测试入口

从根目录运行 `python -B -m unittest discover -s tests -v`。文件测试在进程的 `TEMP` 目录下使用随机临时文件。没有真实串口、COM、Tk 窗口或工作簿操作。

| 测试 | 重点 |
|---|---|
| [test_port.py](tests/test_port.py) | 独立按位 CRC 与逐字段编码、所有帧切分点、伪头和坏帧、残留与读取上限、驱动超时。 |
| [test_acquisition.py](tests/test_acquisition.py) | 受控线程交错、慢写合并、重连上限、连续失败清零、异常和停止唤醒。 |
| [test_writer.py](tests/test_writer.py) | COM 顺序和线程归属、写入范围、重试冷却、清理失败、保护已有应用与工作簿。 |
| [test_offline.py](tests/test_offline.py) | 严格预览、设置校验和原子替换、日志滚动及磁盘异常。 |
| [test_gui.py](tests/test_gui.py) | 控件替身下验证待机、手动枚举、演示隔离、连续启停和关窗。 |

使用与构建见 [README.md](README.md)，维护约束见 [AGENTS.md](AGENTS.md)。
