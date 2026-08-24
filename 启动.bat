@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

rem ---- M6-14.4：数据与服务器根落用户侧（安装目录 Program Files 只读）----
set "MCAI_ROOT=%LOCALAPPDATA%\MCAgentX"
set "MCAI_DATA_DIR=%MCAI_ROOT%\data"
set "MCAI_SERVER_DIR=%MCAI_ROOT%\server"
rem 首次运行：把 server 层（jar+plugins）从安装目录同步到用户侧工作目录
if not exist "%MCAI_SERVER_DIR%\paper-*.jar" (
    echo [MCAgentX] 初始化用户数据目录...
    mkdir "%MCAI_SERVER_DIR%" 2>nul
    xcopy /s /e /y /q "%~dp0server" "%MCAI_SERVER_DIR%" >nul
)

set "MCAI_APP_DIR=%~dp0app"
set "PYTHONPATH=%MCAI_APP_DIR%\minecraft-sdk;%MCAI_APP_DIR%"
start "" "%~dp0runtime\python\pythonw.exe" -m shell.window
endlocal
