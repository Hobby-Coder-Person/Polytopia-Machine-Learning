@echo off
setlocal
call "%~dp0tools\find-python.cmd" || (pause & exit /b 1)
"%polyPython%" "%~dp0dashboard\launch.py" %*
set "code=%errorlevel%"
if not "%code%"=="0" pause
exit /b %code%
