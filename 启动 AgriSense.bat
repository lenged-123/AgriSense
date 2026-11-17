@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d %~dp0

title AgriSense 农作物监测系统

set PY=runtime\python.exe
if not exist "%PY%" (
    echo [错误] 缺少运行时 runtime\python.exe，压缩包可能没解压完整。
    pause
    exit /b 1
)

echo ============================================
echo    AgriSense 农作物监测系统
echo ============================================
echo.

rem ---- 端口占用检测：已运行就直接开浏览器 ----
netstat -ano | findstr ":8000" | findstr "LISTENING" >nul 2>&1
if not errorlevel 1 (
    echo 检测到系统已在运行，正在打开浏览器...
    start "" http://127.0.0.1:8000
    timeout /t 2 >nul
    exit /b 0
)

rem ---- 首次运行初始化演示数据 ----
if not exist "backend\data\db.sqlite3" (
    echo 首次启动，正在初始化演示数据（约 10 秒）...
    cd backend
    ..\%PY% scripts\seed.py --reset
    cd ..
    echo.
)

echo [1/3] 启动推理服务（端口 8001）...
start "AgriSense - 推理服务" cmd /k "chcp 65001 >nul && cd /d %~dp0backend && set AGRI_INFER_MODEL=ml/weights/yolo11n.pt && ..\%PY% -m uvicorn ml.server:app --host 127.0.0.1 --port 8001"
timeout /t 3 >nul

echo [2/3] 启动业务服务（端口 8000）...
start "AgriSense - 业务服务" cmd /k "chcp 65001 >nul && cd /d %~dp0backend && ..\%PY% -m uvicorn app.main:app --host 0.0.0.0 --port 8000"
timeout /t 3 >nul

echo [3/3] 启动模拟采集端（可关闭，不影响其他功能）...
start "AgriSense - 模拟采集端" cmd /k "chcp 65001 >nul && cd /d %~dp0 && %PY% simulator\collector.py --interval 12 --source images --images-dir simulator\frames"

echo.
echo 等待服务就绪...
set /a n=0
:wait
set /a n+=1
if !n! gtr 40 goto :timeout
timeout /t 1 >nul
curl -s -o nul --max-time 2 http://127.0.0.1:8000/api/v1/healthz
if errorlevel 1 goto :wait

echo.
echo ============================================
echo    已就绪：http://127.0.0.1:8000
echo.
echo    演示账号（口令均为 123456）
echo      farmer01   农户
echo      agri01     农技员
echo      admin      管理员
echo.
echo    关闭三个黑色窗口即可停止全部服务
echo ============================================
start "" http://127.0.0.1:8000
timeout /t 8 >nul
exit /b 0

:timeout
echo.
echo [警告] 服务 40 秒内未就绪，请查看「AgriSense - 业务服务」窗口的报错信息。
pause
exit /b 1
