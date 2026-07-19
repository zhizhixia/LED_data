@echo off
chcp 65001 >nul
cd /d "%~dp0"

:restart
echo [%date% %time%] 启动LED数据采集程序...
C:\Users\xzh\miniconda3\python.exe wps_excel_writer.py
set EXIT_CODE=%ERRORLEVEL%

echo [%date% %time%] 程序退出，退出码: %EXIT_CODE%
echo 5秒后自动重启...
timeout /t 5 /nobreak >nul

goto restart