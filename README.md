# 集控室 LED 数据采集程序

在 Windows 上接收串口设备主动推送的 Modbus RTU 数据，把最新一帧解析后的数值写入 WPS/Excel 工作表 B 列，供 LED 大屏读取。程序不向设备发送请求，也不记录每一帧的历史。

## 功能

串口接收先找帧头、检查长度和 CRC-16，再解析 46 个 IEEE754 单精度浮点数和 20 个有符号 INT16。默认写入 `data` 工作表 B1:B66；B67:B70 不会被程序填零或清空。主线程收到通知后取最新数据，来不及写入的中间帧不会排队。

## 环境要求

- Windows、Python 3.9+、WPS Office 或 Microsoft Excel。
- 生产运行需要串口设备（仓库记录的默认端口为 COM6）。
- 准备已有的 `.xls` 工作簿（Excel 97-2003），确认目标工作表存在、文件可写。启动和调试前先备份工作簿，不要用生产文件试写。

## 安装

在运行程序所用的 Python 环境中安装依赖，版本下限见 `requirements.txt`：

```powershell
pip install pywin32 pyserial
```

`run.bat` 使用 `conda run -n port python wps_excel_writer.py`，使用该启动方式时，确保启动环境能找到 `conda`，且 `port` 环境中已安装依赖。

## 快速开始

1. 在 `config/config.py` 核对 `SERIAL_CONFIG["port"]`、`EXCEL_CONFIG["file_path"]` 和 `EXCEL_CONFIG["sheet_name"]`。目标路径含本机用户名，换机器部署时必须核对；修改配置后重启程序。
2. 无人值守运行时双击 `run.bat`。脚本切换到自身目录，Python 进程退出后等待 5 秒再启动，不区分退出码。
3. 如需单次运行，从项目根目录执行：

   ```powershell
   python wps_excel_writer.py
   ```

4. 单次运行按 `Ctrl+C` 停止；用 `run.bat` 启动时，还要中断批处理循环。如果第一次 `Ctrl+C` 只中断了 Python，再按一次并确认启动窗口不再重启。

## 配置参考

以下为仓库文档所列默认值；以部署使用的 `config/config.py` 为准。

### 串口参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| `port` | COM6 | 串口端口 |
| `baud_rate` | 115200 | 波特率 |
| `data_bits` | 8 | 数据位 |
| `stop_bits` | 1 | 停止位 |
| `parity` | N | 校验位 |
| `timeout` | 2.0 | pyserial 读超时（秒），不是等待有效帧的轮询预算 |
| `data_offset` | 7 | IEEE754 浮点数起始偏移 |
| `data_offset_int16` | 191 | INT16 起始偏移 |
| `frame_length` | 233 | 数据帧长度（字节） |
| `frame_header` | `05 10 00 00 00 70 E0` | 帧头 |

### Excel 参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| `file_path` | 本机桌面上的目标 `.xls` 路径 | 已存在的工作簿 |
| `sheet_name` | `data` | 目标工作表 |
| `data_rows` | 70 | 启动日志中的“数据行数”：生产入口保留值的上限，不是实际写入行数 |

### WPS 参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| `app_names` | `Ket.Application` → `ET.Application` → `Excel.Application` → `Kwps.Application` | 依次尝试，直到应用打开目标工作表 |
| `reconnect_cooldown` | 5 | 两次实际重连尝试的间隔限制（秒） |
| `max_retries` | 3 | 一次 B 列写入最多尝试的次数，含首次 |

## 数据协议

默认布局每帧 233 字节：7 字节帧头、184 字节大端 IEEE754、40 字节大端 INT16、2 字节小端 CRC。设备约每 4 秒推送一帧（协议文档记载，不是程序定时）。逐字节布局见 [PROTOCOL.md](PROTOCOL.md)。

## 容错机制

| 现象 | 程序行为与排查 |
|---|---|
| 启动时串口打不开 | 主程序直接返回。检查端口号、设备和端口是否被占用；通过 `run.bat` 启动时，脚本会重启程序。 |
| 串口缺帧或连续坏帧 | 轮询次数耗尽后记录无有效帧，不改变连接标志；标志仍为已连接时继续等帧。默认预算按约 30 秒的轮询折算，不是严格的墙钟上限。 |
| 运行中连接标志为未连接 | 采集线程最多尝试重连 5 次，仍未连接则通知主循环退出。串口读取本身抛出的 I/O 异常没有这层恢复，可能只终止采集线程。 |
| WPS/Excel 写入失败 | 单次写入按 `max_retries` 尝试；尝试之间受重连冷却限制。主循环连续 3 次写入调用失败才主动退出，中间写入成功会清零。先核对工作簿路径、工作表和 Office 安装。 |

## 项目结构

- `run.bat`、`wps_excel_writer.py`：自动重启脚本和生产入口。
- `port.py`、`verify_hex.py`：串口帧接收与解析、手动字段验证。
- `config/`、`requirements.txt`：部署配置和依赖。
- `realdata.txt`：现场参考数据；不是生产入口的输入文件。
- [代码地图](codemap.md)、[协议说明](PROTOCOL.md)、[维护约束](AGENTS.md)。

## 验证工具

```powershell
python verify_hex.py
```

工具不连接串口，但会先通过 COM 打开配置中的工作簿，解析成功后尝试写入，输入 `q` 或按 `Ctrl+C` 结束时尝试保存。请把配置指向用于验证的副本。手工输入的 HEX 只走字段解析，不校验帧头、完整帧长度或 CRC，不能用来判断采集链路是否正常。仓库中的 `realdata.txt` 是现场参考资料，按现场授权使用。

## 注意事项

- 写入单元格不调用 `Save()`；正常走到清理流程时才尝试保存并关闭。重连会尝试不保存地关闭旧工作簿；进程强制结束或保存失败时，不能保证本轮显示的值已落盘。
- 一般部署从项目根目录启动。`run.bat` 已自行切换目录；直接运行脚本时仍须让项目的 `config` 包可导入。

## 许可证

MIT
