@echo off
chcp 65001 >nul
rem اجرای روش ترکیبی (فرمول + جدول) روی GPU با سقف زمان و مکث‌های ایمنی
rem قابل ادامه است: دوباره اجرا کنید تا از همان جایی که ماند ادامه دهد.
set ARCH=F:\کنکور\konkur_archive
set PY=%ARCH%\.venv\Scripts\python.exe
set SCRIPT=%ARCH%\hybrid_assets\hybrid_assets.py

rem برای تست اول: --limit 200 را اضافه کنید.
"%PY%" -u "%SCRIPT%" run --db "%ARCH%\konkur_archive.db" --pdf-root "F:\کنکور" ^
  --provider cuda --gpu-mem-mb 1536 --gpu-temp-limit 80 ^
  --zoom 2.0 --pause 0.2 --max-hours 8 >> "%ARCH%\hybrid.log" 2>&1

echo.
echo اجرا تمام شد. گزارش در hybrid.log است.
pause
