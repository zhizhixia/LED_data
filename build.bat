@echo off
setlocal EnableExtensions DisableDelayedExpansion
for /f "tokens=2 delims=:" %%C in ('chcp') do set "LED_OLD_CP=%%C"
chcp 65001 >nul
set "LED_EXIT=1"
pushd "%~dp0"
if errorlevel 1 goto end

if not defined LED_PYTHON set "LED_PYTHON=python"
if not defined LED_BUILD_DIR set "LED_BUILD_DIR=%CD%\build"
for %%I in ("%LED_BUILD_DIR%") do set "LED_BUILD_DIR=%%~fI"
set "PYINSTALLER_CONFIG_DIR=%LED_BUILD_DIR%\cache"
set "PYTHONDONTWRITEBYTECODE=1"

echo 正在检查本地构建环境...
"%LED_PYTHON%" -B -c "from importlib.util import find_spec; import sys; missing=[m for m in ('PyInstaller','tkinter','_tkinter','serial','win32com','win32process','pythoncom','pywintypes') if find_spec(m) is None]; sys.exit('缺少模块 ' + ', '.join(missing) if missing else 0)"
if errorlevel 1 goto failed

echo 正在构建 LED_data.exe ...
"%LED_PYTHON%" -B -m PyInstaller --onefile --windowed --noupx ^
    --noconfirm --clean --name LED_data ^
    --distpath "%CD%\dist" ^
    --workpath "%LED_BUILD_DIR%\work" ^
    --specpath "%LED_BUILD_DIR%\spec" ^
    --paths "%CD%" ^
    --hidden-import tkinter --hidden-import tkinter.ttk ^
    --hidden-import tkinter.filedialog --hidden-import tkinter.messagebox ^
    --hidden-import serial.serialwin32 --hidden-import serial.tools.list_ports_windows ^
    --hidden-import win32com.client --hidden-import win32process ^
    --hidden-import pythoncom --hidden-import pywintypes --hidden-import win32timezone ^
    --exclude-module source_workbook ^
    "%CD%\led_gui.py"
if errorlevel 1 goto failed
if not exist "%CD%\dist\LED_data.exe" goto failed
echo 构建完成 "%CD%\dist\LED_data.exe"
set "LED_EXIT=0"
goto done

:failed
echo 构建失败，请检查上述错误和 requirements-build.txt。 1>&2
:done
popd
:end
if defined LED_OLD_CP chcp %LED_OLD_CP% >nul
exit /b %LED_EXIT%
