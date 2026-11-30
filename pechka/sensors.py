"""Датчики: GPU (nvidia-smi), загрузка потоков CPU, ОЗУ, температура CPU."""
import ctypes as C
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request

NO_WINDOW = 0x08000000      # CREATE_NO_WINDOW: чтобы не мигало окно консоли

# Что спрашиваем у nvidia-smi и под какими именами сохраняем
GPU_FIELDS = ("name", "temperature.gpu", "utilization.gpu", "power.draw", "power.limit",
              "fan.speed", "clocks.current.sm", "memory.used", "memory.total")
GPU_KEYS = ("name", "temp", "load", "power", "power_limit", "fan", "clock", "mem_used", "mem_total")


def _number(text):
    try:
        return float(text)
    except ValueError:
        return None     # "[N/A]" и подобное


def read_gpus():
    """Показания всех карт NVIDIA. Пустой список, если nvidia-smi нет."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return []
    try:
        out = subprocess.run(
            [exe, "--query-gpu=" + ",".join(GPU_FIELDS), "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=4, creationflags=NO_WINDOW, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    gpus = []
    for line in out.strip().splitlines():
        cells = [c.strip() for c in line.split(",")]
        if len(cells) != len(GPU_KEYS):
            continue
        row = {k: _number(v) for k, v in zip(GPU_KEYS[1:], cells[1:])}
        row["name"] = cells[0]
        gpus.append(row)
    return gpus


class _CoreTimes(C.Structure):
    """SYSTEM_PROCESSOR_PERFORMANCE_INFORMATION из ntdll."""
    _fields_ = [("idle", C.c_int64), ("kernel", C.c_int64), ("user", C.c_int64),
                ("dpc", C.c_int64), ("interrupt", C.c_int64), ("count", C.c_uint32)]


class CoreLoad:
    """Загрузка каждого логического потока в процентах.

    Ограничение: Windows отдаёт так не более 64 потоков (одна группа процессоров).
    """

    def __init__(self):
        self.n = os.cpu_count() or 1
        self._prev = self._sample()

    def _sample(self):
        arr = (_CoreTimes * self.n)()
        C.windll.ntdll.NtQuerySystemInformation(8, arr, C.sizeof(arr), None)
        return [(c.idle, c.kernel + c.user) for c in arr]   # kernel уже включает idle

    def read(self):
        """Загрузка за время с прошлого вызова."""
        now = self._sample()
        loads = []
        for (i0, t0), (i1, t1) in zip(self._prev, now):
            total = t1 - t0
            loads.append(round(max(0.0, min(100.0, 100 * (1 - (i1 - i0) / total)))) if total else 0)
        self._prev = now
        return loads


class _MemStatus(C.Structure):
    """MEMORYSTATUSEX из kernel32."""
    _fields_ = [("length", C.c_uint32), ("load", C.c_uint32)] + [
        (n, C.c_uint64) for n in ("total", "avail", "tp", "ap", "tv", "av", "ax")]


def read_ram():
    m = _MemStatus()
    m.length = C.sizeof(m)
    C.windll.kernel32.GlobalMemoryStatusEx(C.byref(m))
    return {"load": m.load, "used_gb": round((m.total - m.avail) / 2**30, 1),
            "total_gb": round(m.total / 2**30, 1)}


def cpu_name():
    """Название процессора из реестра."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            return winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
    except OSError:
        return "CPU"


def _walk(node):
    """Обход дерева датчиков LibreHardwareMonitor."""
    yield node
    for child in node.get("Children", []):
        yield from _walk(child)


class CpuTemp(threading.Thread):
    """Температура CPU из веб-сервера LibreHardwareMonitor (если он включён).

    Встроенное значение Windows «thermal zone» на многих настольных ПК
    фиктивное (всегда около 28 °C), поэтому намеренно не используется.
    """
    URL = "http://127.0.0.1:8085/data.json"

    def __init__(self):
        super().__init__(daemon=True)
        self.value = None       # None = датчика нет
        self.start()

    def run(self):
        # Отдельный поток: отказ соединения не тормозит цикл защиты
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        while True:
            try:
                with opener.open(self.URL, timeout=2) as resp:
                    self.value = self._parse(json.load(resp))
                time.sleep(1)
            except Exception:
                self.value = None
                time.sleep(8)

    @staticmethod
    def _parse(tree):
        temps = {}
        for node in _walk(tree):
            sid = str(node.get("SensorId", "")).lower()
            # "Distance to TjMax" - это запас до перегрева, а не температура
            if "cpu" in sid and "/temperature/" in sid and "distance" not in node.get("Text", "").lower():
                match = re.search(r"-?\d+(?:[.,]\d+)?", str(node.get("Value", "")))
                if match:
                    temps[node.get("Text", sid)] = float(match.group().replace(",", "."))
        if not temps:
            return None
        return temps.get("CPU Package", max(temps.values()))
