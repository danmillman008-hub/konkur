@echo off
chcp 65001 >nul
setlocal EnableExtensions

rem ==================================================================
rem  نمونه‌ی طلایی ۵۰ سؤالی: دوبار کلیک کنید.
rem  خروجی: F:\کنکور\review\review.html  (در مرورگر باز می‌شود)
rem ==================================================================

set "BASE=F:\کنکور"
set "PDFROOT=F:\کنکور"
set "OUT=%BASE%\review"
set "VENV=%BASE%\review_venv"
set "DB=%BASE%\konkur_questions.db"
set "SCRIPT=%BASE%\make_review.py"
set "RAW=https://raw.githubusercontent.com/danmillman008-hub/konkur/arena/a078c27d-konkur/tools/quality_check"

echo ================================================
echo  نمونه‌ی طلایی بانک سؤالات
echo ================================================

if not exist "%BASE%" mkdir "%BASE%"

echo.
echo [1/5] پیدا کردن پایتون
set "PYLAUNCH="
py -3 -c "import sys" >nul 2>&1 && set "PYLAUNCH=py -3"
if defined PYLAUNCH goto have_python
python -c "import sys" >nul 2>&1 && set "PYLAUNCH=python"
if defined PYLAUNCH goto have_python
goto nopython
:have_python
echo پایتون: %PYLAUNCH%

echo.
echo [2/5] آماده‌سازی محیط (بار اول کمی طول می‌کشد)
if exist "%VENV%\Scripts\python.exe" goto venv_ready
%PYLAUNCH% -m venv "%VENV%"
if errorlevel 1 goto fail
:venv_ready
set "PY=%VENV%\Scripts\python.exe"
"%PY%" -c "import pymupdf" >nul 2>&1 && goto deps_ready
"%PY%" -m pip install pymupdf
if errorlevel 1 goto fail
:deps_ready

echo.
echo [3/5] دریافت اسکریپت و دیتابیس
curl.exe -L -f -o "%SCRIPT%" "%RAW%/make_review.py"
if errorlevel 1 goto fail_download
if exist "%DB%" goto db_ready
curl.exe -L -f -o "%DB%" "https://raw.githubusercontent.com/danmillman008-hub/konkur/arena/a078c27d-konkur/data/konkur_questions.db"
if errorlevel 1 goto fail_download
:db_ready
echo دیتابیس: %DB%

echo.
echo [4/5] ساخت نمونه و رندر صفحه‌ها از PDF
"%PY%" "%SCRIPT%" --db "%DB%" --pdf-root "%PDFROOT%" --out "%OUT%" --n 50
if errorlevel 1 goto fail

echo.
echo [5/5] باز کردن صفحه‌ی بازبینی
start "" "%OUT%\review.html"
echo بازبینی را انجام دهید، سپس دکمه‌ی «ذخیره CSV» را بزنید و فایل review_results.csv را برای من بفرستید.
goto end

:nopython
echo.
echo پایتون پیدا نشد. Python 3.11 یا 3.12 را از python.org نصب کنید و گزینه‌ی Add python.exe to PATH را فعال کنید.
goto fail

:fail_download
echo.
echo دریافت فایل از GitHub ناموفق بود. اتصال اینترنت را بررسی کنید.
goto fail

:fail
echo.
echo اجرا متوقف شد. متن بالا را برای پشتیبانی بفرستید.

:end
echo.
pause
endlocal
