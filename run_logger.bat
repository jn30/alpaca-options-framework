@echo off
REM Runs the market data logger forever; relaunches it 30s after a crash.
REM Exit code 2 = a logger is already running -> stop, do not loop.
cd /d "%~dp0"
:loop
python data_logger.py
set RC=%errorlevel%
if %RC%==2 exit /b 2
echo [run_logger] exited with code %RC%, restarting in 30s...
timeout /t 30 /nobreak >nul
goto loop
