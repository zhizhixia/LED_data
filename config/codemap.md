# config/

## 职责

集中配置模块。将串口参数、Excel 路径、WPS COM 名称从代码中剥离，提供单一配置入口。

## 设计

采用 Python dict 形式（非外部 JSON/YAML），直接被其他模块以 `from config import SERIAL_CONFIG` 形式引用。

### 配置结构

| 配置项 | 字段 | 默认值 | 说明 |
|--------|------|--------|------|
| `EXCEL_CONFIG` | `file_path` | `C:\Users\xzh\Desktop\LED显示execl版本20260318.xls` | 目标 Excel 文件 |
| | `sheet_name` | `"data"` | 工作表名称 |
| | `data_rows` | `70` | 写入行数（实际有效数据 66 个，多出 4 行预置 0.0） |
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
| `WPS_CONFIG` | `app_names` | `[(Ket, ET, Excel, Kwps)]` | WPS/Excel COM ProgID 列表（按优先级） |
| | `reconnect_cooldown` | `5` | 重连冷却时间（秒） |
| | `max_retries` | `3` | 写入最大重试次数 |

## 数据流

```
config.py (定义)
    │
    ├──▶ port.py       用 SERIAL_CONFIG
    ├──▶ wps_excel_writer.py  用 EXCEL_CONFIG + SERIAL_CONFIG + WPS_CONFIG
    └──▶ verify_hex.py 用 EXCEL_CONFIG + SERIAL_CONFIG
```

## 集成点

- 被三个主模块导入：`port.py`、`wps_excel_writer.py`、`verify_hex.py`
- `__init__.py` 使用 `__all__` 显式导出三个配置 dict
- `port.py` 顶部 `sys.path.insert` 钩子保证 `config` 可从父目录导入

## 注意事项

- `file_path` 硬编码用户名，跨机器部署时需手动修改
- 修改后无需重新编译，重启程序即生效
- 没有环境变量或命令行参数覆盖机制（已评估跳过）