@echo off
chcp 65001 >nul
cd /d %~dp0
echo 正在停止 AgriSense 服务...
for %%P in (8000 8001) do (
    for /f "tokens=5" %%p in ('netstat -ano ^| findstr ":%%P" ^| findstr "LISTENING"') do (
        taskkill /f /pid %%p >nul 2>&1
        if not errorlevel 1 echo   已停止端口 %%P 上的进程
    )
)
taskkill /f /fi "WINDOWTITLE eq AgriSense*" >nul 2>&1
echo.
echo 全部服务已停止。
timeout /t 3 >nul
