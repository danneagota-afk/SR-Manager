@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  python install_ocr.py
) else (
  py -3 install_ocr.py
)
pause
