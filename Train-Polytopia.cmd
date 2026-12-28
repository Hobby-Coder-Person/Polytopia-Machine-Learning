@echo off
setlocal
call "%~dp0tools\find-python.cmd" || (pause & exit /b 1)
"%polyPython%" "%~dp0polylearn\jobs.py" train %*
set "code=%errorlevel%"
exit /b %code%
