@echo off
rem Запуск Maullas Pechka: проверяет Python и зависимости, стартует сервер без окна.
chcp 65001 >nul
title Maullas Pechka
rem Переходим в папку, где лежит этот файл
cd /d "%~dp0"

rem 1. Python должен быть установлен и добавлен в PATH
where pythonw >nul 2>nul
if errorlevel 1 (
    echo Python не найден. Установите его с https://www.python.org/downloads/
    echo и отметьте пункт "Add Python to PATH".
    pause
    exit /b 1
)

rem 2. Зависимости из requirements.txt (только при первом запуске)
python -c "import numpy" >nul 2>nul
if errorlevel 1 (
    echo Устанавливаются зависимости...
    python -m pip install -r requirements.txt
)

rem 3. pythonw запускает сервер без окна консоли; браузер откроется сам
start "" pythonw -m pechka
echo Печка запущена: http://127.0.0.1:8777
timeout /t 2 >nul
