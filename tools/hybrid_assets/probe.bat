@echo off
chcp 65001 >nul
rem بررسی ساختار دیتابیس و تطابق PDFها؛ هیچ پردازشی انجام نمی‌دهد
set ARCH=F:\کنکور\konkur_archive
set PY=%ARCH%\.venv\Scripts\python.exe
set SCRIPT=%ARCH%\hybrid_assets\hybrid_assets.py

"%PY%" "%SCRIPT%" probe --db "%ARCH%\konkur_archive.db" --pdf-root "F:\کنکور"
pause
