@echo off
setlocal EnableExtensions

set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
set "MAIN_PY=%ROOT%\main.py"
set "REQ_TXT=%ROOT%\requirements.txt"

if not exist "%MAIN_PY%" (
    echo [PerfMonitor] ERROR: main.py not found at "%MAIN_PY%"
    pause
    exit /b 1
)

set "PYTHON_EXE="

rem 1. Prefer project-local .venv if present
if exist "%ROOT%\.venv\Scripts\python.exe" (
    set "PYTHON_EXE=%ROOT%\.venv\Scripts\python.exe"
)

rem 2. Resolve via Python Launcher (py -3)
if not defined PYTHON_EXE (
    for /f "usebackq delims=" %%I in (`py -3 -c "import sys; print(sys.executable)" 2^>nul`) do (
        if not defined PYTHON_EXE set "PYTHON_EXE=%%I"
    )
)

rem 3. Fallback to python on PATH (skipping WindowsApps Store stub)
if not defined PYTHON_EXE (
    for /f "usebackq delims=" %%I in (`"%SystemRoot%\System32\where.exe" python 2^>nul`) do (
        echo "%%I" | "%SystemRoot%\System32\findstr.exe" /i "\\WindowsApps\\" >nul
        if errorlevel 1 (
            if not defined PYTHON_EXE set "PYTHON_EXE=%%I"
        )
    )
)

if not defined PYTHON_EXE (
    echo [PerfMonitor] ERROR: Python 3.10+ not found.
    echo Please install Python 3.10+ and ensure python or py is on PATH.
    pause
    exit /b 1
)

rem Verify runtime dependencies before launching GUI
"%PYTHON_EXE%" -c "import PyQt6.QtWidgets, pyqtgraph" 1>nul 2>&1
if errorlevel 1 (
    echo [PerfMonitor] ERROR: Missing dependencies in "%PYTHON_EXE%".
    echo Run the following command to install them:
    echo   "%PYTHON_EXE%" -m pip install -r "%REQ_TXT%"
    pause
    exit /b 1
)

rem Prefer pythonw.exe in the same directory so no console stays open
for %%I in ("%PYTHON_EXE%") do set "PY_DIR=%%~dpI"
set "PYTHONW_EXE=%PY_DIR%pythonw.exe"
if not exist "%PYTHONW_EXE%" set "PYTHONW_EXE=%PYTHON_EXE%"

set "PM_ROOT=%ROOT%"
set "PM_MAIN=%MAIN_PY%"
set "PM_PYW=%PYTHONW_EXE%"

rem Launch detached via PowerShell Start-Process (ShellExecute, no pipe handle inheritance)
rem and verify it does not exit immediately on startup.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command ^
    "$q = [char]34; $arg = $q + $env:PM_MAIN + $q; " ^
    "$p = Start-Process -FilePath $env:PM_PYW -ArgumentList $arg -WorkingDirectory $env:PM_ROOT -PassThru; " ^
    "Start-Sleep -Milliseconds 1200; " ^
    "if ($p.HasExited) { exit 2 } else { exit 0 }"

if errorlevel 1 (
    echo [PerfMonitor] ERROR: PerfMonitor exited unexpectedly during startup. Re-running with console output:
    "%PYTHON_EXE%" "%MAIN_PY%"
    pause
    exit /b 1
)

exit /b 0
