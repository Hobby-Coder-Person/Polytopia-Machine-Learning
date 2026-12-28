@echo off
rem Sets polyPython to a 64-bit Python 3.10+ for the *-Polytopia.cmd launchers.
rem Order: POLY_PYTHON, the project's .venv, the standard Python 3.12 install, the py launcher, python on PATH.
set "polyPython="
if defined POLY_PYTHON if exist "%POLY_PYTHON%" set "polyPython=%POLY_PYTHON%"
if not defined polyPython if exist "%~dp0..\.venv\Scripts\python.exe" set "polyPython=%~dp0..\.venv\Scripts\python.exe"
if not defined polyPython if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "polyPython=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined polyPython for /f "delims=" %%p in ('py -3 -c "import sys; assert sys.version_info >= (3, 10) and sys.maxsize > 2**32; print(sys.executable)" 2^>nul') do set "polyPython=%%p"
if not defined polyPython for /f "delims=" %%p in ('python -c "import sys; assert sys.version_info >= (3, 10) and sys.maxsize > 2**32; print(sys.executable)" 2^>nul') do set "polyPython=%%p"
if defined polyPython exit /b 0
echo.
echo  Polytopia-ML needs 64-bit Python 3.10 or newer (3.12 recommended), and none was found.
echo.
echo  Install it from https://www.python.org/downloads/  (tick "Add python.exe to PATH")
echo  or in a terminal:  winget install Python.Python.3.12
echo.
echo  Then run this launcher again.
echo.
exit /b 9009
