@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem Показ на этом компьютере: демо-база, адрес виден только отсюда.
if not exist static\vendor\xlsx.full.min.js (python tools\fetch_vendor.py || py tools\fetch_vendor.py)
echo Запускаю Умный склад. Откройте в браузере http://localhost:8000
python server.py --demo
if errorlevel 1 py server.py --demo
pause
