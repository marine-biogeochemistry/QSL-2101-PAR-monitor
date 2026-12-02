@echo off
rem ---------------------------------------------------------------------------
rem Build PAR_monitor.exe from PAR_monitor_gui.py + qsl2101.py
rem
rem Run this from a command prompt that has your Python environment active,
rem for example:
rem     conda activate your-env            (Anaconda / Miniconda Prompt)
rem     .venv\Scripts\activate             (venv)
rem or any prompt where "python" already starts the interpreter you want.
rem
rem The build uses whichever python is first on PATH - the version and path
rem are printed below, so check them before going further. The .exe is tied
rem to that interpreter's Python version and architecture.
rem ---------------------------------------------------------------------------
setlocal
cd /d "%~dp0"

set PAR_ONEFILE=1
set PAR_CONSOLE=0
if /i "%1"=="dir" set PAR_ONEFILE=0
if /i "%1"=="console" set PAR_CONSOLE=1
if /i "%2"=="console" set PAR_CONSOLE=1
if /i "%2"=="dir" set PAR_ONEFILE=0

echo.
echo Using Python:
python -c "import sys; print('   ', sys.executable)"
if errorlevel 1 (
    echo ERROR: no python on PATH. Open the Anaconda Prompt and run:
    echo        conda activate marine_env
    exit /b 1
)

echo Checking build requirements...
python -c "import PySide6, serial, matplotlib" 2>nul
if errorlevel 1 (
    echo   installing PySide6 / pyserial / matplotlib
    python -m pip install PySide6 pyserial matplotlib || exit /b 1
)
python -c "import PyInstaller" 2>nul
if errorlevel 1 (
    echo   installing pyinstaller
    python -m pip install pyinstaller || exit /b 1
)

echo.
echo Building (onefile=%PAR_ONEFILE% console=%PAR_CONSOLE%) ...
python -m PyInstaller --noconfirm --clean PAR_monitor.spec
if errorlevel 1 (
    echo.
    echo BUILD FAILED - scroll up for the error.
    exit /b 1
)

echo.
rem The help is also built into the exe (Help menu / F1); ship a readable copy too.
if "%PAR_ONEFILE%"=="1" (
    copy /y PAR_monitor_help.md dist\ >nul
    echo Done:  %cd%\dist\PAR_monitor.exe
) else (
    copy /y PAR_monitor_help.md dist\PAR_monitor\ >nul
    echo Done:  %cd%\dist\PAR_monitor\PAR_monitor.exe
)
echo.
echo Note: the first run of a onefile build is slow - it unpacks itself to a
echo temp folder. Use "build_exe.bat dir" if that bothers you.
echo If the window closes with no message, rebuild with "build_exe.bat console".
endlocal
