@echo off
rem Starts the AX Risk Terminal and opens it in the browser.
rem Close this window, or press Ctrl+C, to stop it and free its memory.
rem Extra options go to the server, e.g.  start_server.bat --port 8051 --model AXUS51-SH
setlocal

rem Snowflake login settings. A value already set in your environment wins.
if not defined SNOWFLAKE_ACCOUNT   set SNOWFLAKE_ACCOUNT=ry37894.east-us-2.azure
if not defined SNOWFLAKE_USER      set SNOWFLAKE_USER=glho@simcorp.com
if not defined SNOWFLAKE_ROLE      set SNOWFLAKE_ROLE=ORG_FIRISKMODELS_ROLE
if not defined SNOWFLAKE_WAREHOUSE set SNOWFLAKE_WAREHOUSE=US5_SIM_FIRISK_P_WH1

set PYTHONIOENCODING=utf-8
set PYTHONDONTWRITEBYTECODE=1

where python >nul 2>nul
if errorlevel 1 (
    echo Python was not found. Install Python 3.12 or add it to PATH.
    pause
    exit /b 1
)

echo Starting the terminal. A browser window opens for the Snowflake sign in.
echo The first load of a model takes up to a minute.
echo.

python "%~dp0server.py" %*
set EXITCODE=%ERRORLEVEL%

echo.
echo The server has stopped (exit code %EXITCODE%).
pause
exit /b %EXITCODE%
