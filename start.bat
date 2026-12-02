@echo off
rem Windows: double-click this file to start Open Backtester.
setlocal
cd /d "%~dp0"
where py >nul 2>nul && goto usepy
where python >nul 2>nul && goto usepython
echo Python 3 is not installed.
echo Download it from https://www.python.org/downloads/ and tick "Add python.exe to PATH" when installing.
pause
exit /b 1
:usepy
py -3 start.py %*
goto end
:usepython
python start.py %*
:end
pause
