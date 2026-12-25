@echo off
chcp 65001 >nul
rem نصب وابستگی‌های روش ترکیبی داخل همان venv آرشیو (فقط یک بار)
set ARCH=F:\کنکور\konkur_archive
set PY=%ARCH%\.venv\Scripts\python.exe

if not exist "%PY%" (
  echo venv پیدا نشد: %PY%
  pause
  exit /b 1
)

"%PY%" -m pip install --upgrade pip
"%PY%" -m pip install pymupdf pillow numpy
rem img2table به opencv-contrib نیاز دارد (ximgproc)
"%PY%" -m pip uninstall -y opencv-python-headless
"%PY%" -m pip install opencv-contrib-python-headless
"%PY%" -m pip install img2table

echo.
echo نصب تمام شد. حالا probe.bat را اجرا کنید.
pause
