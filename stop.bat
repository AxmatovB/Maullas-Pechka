@echo off
rem Полная остановка Maullas Pechka: выключает нагрев и закрывает сервер.
chcp 65001 >nul
title Maullas Pechka
cd /d "%~dp0"
python -m pechka --stop
timeout /t 2 >nul
