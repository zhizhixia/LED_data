# AGENTS.md — 集控室LED程序

Windows-only Python 3 project. Reads serial port data and writes to WPS/Excel via COM automation.

## Entrypoints

| File | Purpose |
|---|---|
| `wps_excel_writer.py` | Production: read serial → write Excel B column every 2s |
| `verify_hex.py` | Dev tool: paste HEX strings → parse → write Excel B column |
| `port.py` | Serial port manager (connect, read, parse HEX→float/int) |

## Quick commands

```powershell
# Main production program (must run from execl/ directory)
python wps_excel_writer.py

# HEX verification tool (manual paste)
python verify_hex.py

# Install deps
pip install pywin32 pyserial
```

## Configuration

All config in `config/config.py`. Key values:

- **Serial**: COM6, 115200 baud, 8N1
- **Data protocol** (byte offsets, 0-based):
  - Bytes 7–190: IEEE754 32-bit floats, big-endian, 4 bytes each (46 values)
  - Bytes 191+: INT16 signed shorts, big-endian, 2 bytes each (24 values)
  - Total: 70 data rows written to Excel
- **Excel**: writes to `data` sheet, column B (`Cells(row, 2)`)
- **Update interval**: 2 seconds
- **Target file** (hardcoded in config): `C:\Users\17992\Desktop\LED显示execl版本20260318.xls`
- **WPS COM names** (tried in order): `Ket.Application` → `ET.Application` → `Excel.Application` → `Kwps.Application`

## Architecture & quirks

- **sys.path hack**: every module does `sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))` to import `config` from the parent directory. Scripts MUST run from the `execl/` directory.
- **Threading**: `wps_excel_writer.py` spawns a daemon thread (`update_global_data`) for serial reads, main thread writes Excel. `data_lock` (`threading.Lock()`) protects `global_data`.
- **WPS reconnect**: `max_retries=3`, `reconnect_cooldown=5s`. Handles WPS/Excel crashes during long runs.
- **pythoncom.CoInitialize()** MUST be called before any COM dispatch.
- **Big-endian** for both IEEE754 (`struct.unpack('>f')`) and INT16 (`struct.unpack('>h')`).
- **`round(value, 4)`** on all float values before writing.

## Dependencies

```
pywin32>=305    # COM automation (Windows only)
pyserial>=3.5   # serial port I/O
```

## Testing & verification

No test suite. Use `verify_hex.py` to test data parsing without a serial device — paste HEX strings and verify Excel output.

## Constraints

- **Windows only** (pywin32 COM)
- Requires WPS Office OR Microsoft Excel installed
- Requires serial device on COM6 (or edit config)
- `.xls` format (legacy Excel 97-2003)
- No CI, no linter, no type checker configured
- Repo root is `C:\` (non-standard; all project code is in this directory)
