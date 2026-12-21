# config 配置地图

[config.py](config.py) 定义三个字典，由 [__init__.py](__init__.py) 统一导出。命令行和手工工具使用源码配置。图形界面从这些默认值起步，优先恢复已保存的用户参数，开始时传入独立的串口和写表管理器，不修改全局字典。

## 工作簿

| `EXCEL_CONFIG` 字段 | 默认值和使用位置 |
|---|---|
| `file_path` | 源码运行时取 [source_workbook.py](../source_workbook.py) 的 `DEFAULT_WORKBOOK`，保留原有部署路径。冻结运行时为空字符串，构建脚本不打包这个仅含个人文件名的模块。 |
| `sheet_name` | `data`。工作表必须已存在。 |
| `data_rows` | `70`。命令行采集的写入上限，只写前 `min(data_rows, 66)` 项。图形界面写 B1:B66，不补齐或清空 B67:B70。手工工具仍传入该参数，但它不控制解析数量。 |

## 串口和协议

| `SERIAL_CONFIG` 字段 | 默认值 | 说明 |
|---|---|---|
| `port` | `COM6` | 可手动填写或在界面刷新后选择 |
| `baud_rate` | `115200` | 波特率 |
| `data_bits` | `8` | 数据位 |
| `stop_bits` | `1` | 停止位 |
| `parity` | `N` | 无校验 |
| `timeout` | `2.0` | pyserial 单次读超时，单位为秒 |
| `data_offset` | `7` | 大端 IEEE754 Float32 起始字节，偏移从 0 计数 |
| `data_offset_int16` | `191` | 大端有符号 INT16 起始字节 |
| `frame_length` | `233` | 含末尾 2 字节小端 CRC |
| `frame_header` | `05 10 00 00 00 70 E0` | 7 字节固定头 |

[port.py](../port.py) 按偏移计算两个字段数量及批量解包格式。协议参数不在界面开放。默认 30 秒没有有效帧触发重连，连续重连最多 5 次。上限见 [acquisition.py](../acquisition.py)。

## WPS 与 Excel

| `WPS_CONFIG` 字段 | 默认值 | 说明 |
|---|---|---|
| `app_names` | `Ket.Application` → `ET.Application` → `Excel.Application` → `Kwps.Application` | [WPSExcelManager](../wps_excel_writer.py) 按顺序尝试，直到目标簿和工作表均可用 |
| `reconnect_cooldown` | `5` | 两次实际表格重连的最小间隔，单位为秒 |
| `max_retries` | `3` | 单次写入的尝试总数，含首次。任务另有连续 3 次写入调用失败的退出阈值 |

## 用户级文件

[led_settings.py](../led_settings.py) 的 `Settings` 保存六项串口参数、工作簿绝对路径及工作表名。界面只在点击**保存设置**时替换 `%LOCALAPPDATA%\LED_data\settings.json`。恢复时不访问工作簿或设备，保存和开始时校验路径。界面日志由 [led_log.py](../led_log.py) 写入同目录的 `LED_data.log`，另保留两份备份。详情见 [使用说明](../README.md)。
