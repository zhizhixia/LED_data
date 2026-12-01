# config/

## 职责

集中配置模块。将串口参数、Excel 路径、WPS COM 名称从代码中剥离，提供单一配置入口。

## 设计

配置以 Python 字典定义在 `config.py`，由包的 `__init__.py` 导出。下表为仓库文档记录的默认值，实际部署以该文件为准。

### 配置结构

| 配置项 | 字段 | 默认值 | 说明 |
|--------|------|--------|------|
| `EXCEL_CONFIG` | `file_path` | `C:\Users\xzh\Desktop\LED显示execl版本20260318.xls` | 目标 Excel 文件 |
| | `sheet_name` | `"data"` | 工作表名称 |
| | `data_rows` | `70` | 生产入口截取的最大数值个数，不补零、不清除余行 |
| `SERIAL_CONFIG` | `port` | `"COM6"` | 串口端口 |
| | `baud_rate` | `115200` | 波特率 |
| | `data_bits` | `8` | 数据位 |
| | `stop_bits` | `1` | 停止位 |
| | `parity` | `"N"` | 校验位 |
| | `timeout` | `2.0` | pyserial 读取超时（秒） |
| | `data_offset` | `7` | IEEE754 浮点数起始偏移 |
| | `data_offset_int16` | `191` | INT16 起始偏移（IEEE754 到此为止） |
| | `frame_length` | `233` | 完整数据帧长度（字节） |
| | `frame_header` | `"05 10 00 00 00 70 E0"` | 帧头固定字节（7 字节） |
| `WPS_CONFIG` | `app_names` | `Ket.Application` → `ET.Application` → `Excel.Application` → `Kwps.Application` | 按顺序尝试的 COM ProgID（配置项还带应用说明） |
| | `reconnect_cooldown` | `5` | 重连冷却时间（秒） |
| | `max_retries` | `3` | 单次写入调用的尝试上限，含首次；不是主循环的连续失败退出阈值 |

## 数据流

```
config.py (定义)
    │
    ├──▶ port.py       用 SERIAL_CONFIG
    ├──▶ wps_excel_writer.py  用 EXCEL_CONFIG + SERIAL_CONFIG + WPS_CONFIG
    └──▶ verify_hex.py 用 EXCEL_CONFIG + SERIAL_CONFIG，写表时经 WPSExcelManager 使用 WPS_CONFIG
```

## 集成点

- 被三个主模块导入：`port.py`、`wps_excel_writer.py`、`verify_hex.py`
- `__init__.py` 使用 `__all__` 显式导出三个配置 dict
- 三个脚本都把项目的上级目录插入 `sys.path`，以 `from config import ...` 导入配置；这不是改变当前工作目录。

## 注意事项

- `file_path` 硬编码用户名，跨机器部署时需手动修改
- 修改后无需重新编译，重启程序即生效
- 两个入口都不从环境变量或命令行参数读取这些配置。