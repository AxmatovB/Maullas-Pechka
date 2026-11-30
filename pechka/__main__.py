"""Точка входа.

    python -m pechka                запустить сервер и открыть браузер
    python -m pechka --no-browser   запустить без открытия браузера
    python -m pechka --stop         остановить работающий сервер
"""
import multiprocessing as mp
import sys

from . import config
from .server import serve, stop_running


def main():
    if "--stop" in sys.argv:
        stop_running()
        return
    if sys.stdout is None:
        # Запуск через pythonw: консоли нет, поэтому пишем в лог-файл
        sys.stdout = sys.stderr = open(config.LOG_FILE, "a", encoding="utf-8", buffering=1)
    serve(open_browser="--no-browser" not in sys.argv)


# Проверка обязательна: дочерние процессы Windows заново импортируют модули
if __name__ == "__main__":
    mp.freeze_support()
    main()
