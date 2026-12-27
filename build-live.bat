@echo off
setlocal EnableExtensions DisableDelayedExpansion
for /f "tokens=2 delims=:" %%C in ('chcp') do set "LED_OLD_CP=%%C"
chcp 65001 >nul
set "LED_EXIT=1"
pushd "%~dp0"
if errorlevel 1 goto end

if not defined LED_PYTHON set "LED_PYTHON=python"
if not defined LED_BUILD_DIR set "LED_BUILD_DIR=%CD%\build-live"
for %%I in ("%LED_BUILD_DIR%") do set "LED_BUILD_DIR=%%~fI"
set "PYINSTALLER_CONFIG_DIR=%LED_BUILD_DIR%\cache"
set "PYTHONDONTWRITEBYTECODE=1"

echo 正在检查本地 Windows x64 构建环境...
"%LED_PYTHON%" -B -c "import sys,sysconfig,tkinter,PyInstaller,PIL,serial.serialwin32; from PIL import ImageTk,_imagingft; sys.exit(0 if sysconfig.get_platform()=='win-amd64' and PIL.__version__=='13.0.0' and PyInstaller.__version__=='6.22.3' and serial.__version__=='3.5' else '请使用 Windows x64 解释器及 requirements-live.txt 指定的版本。')"
if errorlevel 1 goto failed

echo 正在构建 LED_data_Live.exe ...
"%LED_PYTHON%" -B -m PyInstaller --onefile --windowed --noupx --noconfirm ^
    --name LED_data_Live ^
    --distpath "%CD%\dist" ^
    --workpath "%LED_BUILD_DIR%\work" ^
    --specpath "%LED_BUILD_DIR%\spec" ^
    --paths "%CD%" ^
    --hidden-import serial.serialwin32 ^
    --hidden-import serial.tools.list_ports ^
    --hidden-import serial.tools.list_ports_windows ^
    --exclude-module display_preview.app --exclude-module display_preview.demo ^
    --exclude-module source_workbook --exclude-module wps_excel_writer ^
    --exclude-module win32com --exclude-module pythoncom --exclude-module comtypes ^
    "%CD%\led_live.py"
if errorlevel 1 goto failed
if not exist "%CD%\dist\LED_data_Live.exe" goto failed
echo 构建完成 "%CD%\dist\LED_data_Live.exe"
set "LED_EXIT=0"
goto done

:failed
echo 构建失败，请检查上述错误和 requirements-live.txt。 1>&2
:done
popd
:end
if defined LED_OLD_CP chcp %LED_OLD_CP% >nul
exit /b %LED_EXIT%