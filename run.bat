@echo off
echo.
echo   SmartInv v3.0 - SME Edition
echo   ==============================
echo.

set PYTHON=

py --version >nul 2>&1
if not errorlevel 1 ( set PYTHON=py & goto :found )
python3 --version >nul 2>&1
if not errorlevel 1 ( set PYTHON=python3 & goto :found )
python --version >nul 2>&1
if not errorlevel 1 ( set PYTHON=python & goto :found )

echo   ERROR: Python not found.
echo   Install from https://python.org and tick "Add Python to PATH"
pause & exit /b 1

:found
echo   Installing dependencies...
%PYTHON% -m pip install flask scikit-learn numpy pandas --quiet
echo   Starting SmartInv...
echo   Open http://localhost:5000 in your browser
echo   Press Ctrl+C to stop
echo.
%PYTHON% app.py
pause
