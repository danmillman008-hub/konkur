@echo off
chcp 65001 >nul
setlocal EnableExtensions

rem ==================================================================
rem  یک‌کلیکی: نصب خودکار، دریافت آخرین اسکریپت، بررسی، اجرا و نوشتن نتیجه
rem  حالت پیش‌فرض: تست ۲۰۰ آیتمی.  برای اجرای کامل: ONE_CLICK_RUN.bat full
rem ==================================================================

set "ARCH=F:\کنکور\konkur_archive"
set "PDFROOT=F:\کنکور"
set "TOOLDIR=%ARCH%\hybrid_assets"
set "VENV=%ARCH%\hybrid_venv"
set "DB=%ARCH%\konkur_archive.db"
set "SCRIPT=%TOOLDIR%\hybrid_assets.py"
set "RAW=https://raw.githubusercontent.com/danmillman008-hub/konkur/arena/a078c27d-konkur/tools/hybrid_assets/hybrid_assets.py"

set "MODE=test"
if /i "%~1"=="full" set "MODE=full"

echo ================================================
echo  روش ترکیبی فرمول و جدول - حالت: %MODE%
echo ================================================

echo.
echo [1/6] بررسی دیتابیس
if not exist "%DB%" goto nodb
echo دیتابیس پیدا شد: %DB%

echo.
echo [2/6] پیدا کردن پایتون
set "PYLAUNCH="
py -3 -c "import sys" >nul 2>&1 && set "PYLAUNCH=py -3"
if defined PYLAUNCH goto have_python
python -c "import sys" >nul 2>&1 && set "PYLAUNCH=python"
if defined PYLAUNCH goto have_python
goto nopython
:have_python
echo پایتون: %PYLAUNCH%

echo.
echo [3/6] آماده‌سازی محیط و وابستگی‌ها (بار اول چند دقیقه طول می‌کشد)
if exist "%VENV%\Scripts\python.exe" goto venv_ready
%PYLAUNCH% -m venv "%VENV%"
if errorlevel 1 goto fail
:venv_ready
set "PY=%VENV%\Scripts\python.exe"
"%PY%" -c "import pymupdf, onnxruntime, img2table, cv2, PIL, numpy" >nul 2>&1 && goto deps_ready
"%PY%" -m pip install --upgrade pip
if errorlevel 1 goto fail
"%PY%" -m pip install pymupdf pillow numpy
if errorlevel 1 goto fail
set "ORT=onnxruntime"
where nvidia-smi >nul 2>&1 && set "ORT=onnxruntime-gpu"
echo نصب %ORT%
"%PY%" -m pip install %ORT%
if errorlevel 1 goto fail
"%PY%" -m pip install img2table
if errorlevel 1 goto fail
rem img2table به ximgproc نیاز دارد؛ باید opencv-contrib باشد و نسخه‌ی معمولی نباید همراه آن بماند
"%PY%" -m pip uninstall -y opencv-python opencv-python-headless >nul 2>&1
"%PY%" -m pip install --force-reinstall opencv-contrib-python-headless
if errorlevel 1 goto fail
:deps_ready
echo وابستگی‌ها آماده‌اند.

echo.
echo [4/6] دریافت آخرین نسخه‌ی اسکریپت از GitHub
if not exist "%TOOLDIR%" mkdir "%TOOLDIR%"
curl.exe -L -f -o "%SCRIPT%" "%RAW%"
if errorlevel 1 goto fail_download

echo.
echo [5/6] بررسی ساختار دیتابیس (probe)
"%PY%" "%SCRIPT%" probe --db "%DB%" --pdf-root "%PDFROOT%"
if errorlevel 1 goto fail

echo.
echo [6/6] اجرا (%MODE%)  - مدل‌های فرمول در اولین اجرا دانلود می‌شوند
if /i "%MODE%"=="full" goto run_full
"%PY%" -u "%SCRIPT%" run --db "%DB%" --pdf-root "%PDFROOT%" --provider cuda --gpu-mem-mb 1536 --gpu-temp-limit 80 --zoom 2.0 --pause 0.2 --limit 200
if errorlevel 1 goto fail
goto after_run
:run_full
"%PY%" -u "%SCRIPT%" run --db "%DB%" --pdf-root "%PDFROOT%" --provider cuda --gpu-mem-mb 1536 --gpu-temp-limit 80 --zoom 2.0 --pause 0.2 --max-hours 8
if errorlevel 1 goto fail
:after_run

echo.
echo نوشتن نتیجه در ستون text_hybrid و گزارش نهایی
"%PY%" "%SCRIPT%" apply --db "%DB%"
"%PY%" "%SCRIPT%" report --db "%DB%"

echo.
if /i "%MODE%"=="test" echo تست ۲۰۰ آیتمی تمام شد. اگر گزارش درست بود، همین فایل را با آرگومان full اجرا کنید: ONE_CLICK_RUN.bat full
if /i "%MODE%"=="full" echo اجرای کامل تمام شد. اگر کامل نشد، دوباره اجرا کنید تا ادامه یابد.
goto end

:nodb
echo.
echo دیتابیس پیدا نشد: %DB%
echo مسیر پوشه‌ی konkur_archive را در خط ARCH بالای همین فایل درست کنید.
goto fail

:nopython
echo.
echo پایتون پیدا نشد. Python 3.11 یا 3.12 را از python.org نصب کنید و گزینه‌ی Add python.exe to PATH را فعال کنید، سپس دوباره اجرا کنید.
goto fail

:fail_download
echo.
echo دریافت اسکریپت از GitHub ناموفق بود. اتصال اینترنت را بررسی کنید و دوباره اجرا کنید.
goto fail

:fail
echo.
echo اجرا متوقف شد. متن بالا را برای پشتیبانی بفرستید.

:end
echo.
pause
endlocal
