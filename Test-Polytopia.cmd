@echo off
setlocal
call "%~dp0tools\find-python.cmd" || (pause & exit /b 1)
"%polyPython%" -m unittest discover -s "%~dp0polylearn\tests" -t "%~dp0." %*
set "code=%errorlevel%"
exit /b %code%
