@echo off
chcp 65001 >nul
rem گزارش پیشرفت و نوشتن نتایج در ستون text_hybrid (متن اصلی تغییر نمی‌کند)
set ARCH=F:\کنکور\konkur_archive
set PY=%ARCH%\.venv\Scripts\python.exe
set SCRIPT=%ARCH%\hybrid_assets\hybrid_assets.py

"%PY%" "%SCRIPT%" report --db "%ARCH%\konkur_archive.db"
"%PY%" "%SCRIPT%" apply --db "%ARCH%\konkur_archive.db"
pause
