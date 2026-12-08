@echo off
chcp 65001 >nul
title SOXLB emir defteri toplayici
cd /d "%~dp0"
set SYMBOL=%1
if "%SYMBOL%"=="" set SYMBOL=SOXLBUSDT

if exist venv\Scripts\python.exe goto run
echo Ilk kurulum yapiliyor (bir kez)...
set PY=
where py >nul 2>nul && set PY=py -3
if "%PY%"=="" where python >nul 2>nul && set PY=python
if "%PY%"=="" goto nopython
%PY% -m venv venv
if errorlevel 1 goto nopython
venv\Scripts\python.exe -m pip install --disable-pip-version-check -q -r requirements-collector.txt
if errorlevel 1 (echo Paket kurulumu basarisiz. Internet baglantinizi kontrol edin. & pause & exit /b 1)

:run
echo Toplayici calisiyor: %SYMBOL%  (durdurmak icin bu pencereyi kapatin)
echo Veriler: %~dp0data\%SYMBOL%
:loop
venv\Scripts\python.exe collector.py --symbol %SYMBOL%
echo Toplayici durdu. 10 sn sonra yeniden baslatiliyor...
timeout /t 10 /nobreak >nul
goto loop

:nopython
echo Python bulunamadi.
echo https://www.python.org/downloads/ adresinden Python 3 kurun ve kurulumda "Add python.exe to PATH" kutusunu isaretleyin.
pause
