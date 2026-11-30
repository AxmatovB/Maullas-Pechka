"""Нагрузка на процессор: отдельный процесс на каждый логический поток."""
import ctypes
import hashlib
import multiprocessing as mp
import os
import time

from . import config


def _lower_priority():
    """Приоритет «ниже обычного»: компьютером можно пользоваться во время нагрева."""
    k32 = ctypes.windll.kernel32
    k32.GetCurrentProcess.restype = ctypes.c_void_p
    k32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    k32.SetPriorityClass(k32.GetCurrentProcess(), 0x4000)     # BELOW_NORMAL_PRIORITY_CLASS


def _make_job():
    """Вернуть (функцию-порцию работы, сколько GFLOP она выполняет).

    Умножение матриц в numpy использует AVX/FMA и греет процессор заметно
    сильнее обычного цикла. Без numpy используется запасной вариант на SHA-256.
    """
    try:
        import numpy as np
    except ImportError:
        return (lambda: hashlib.pbkdf2_hmac("sha256", b"maullas", b"pechka", 2000)), 0.0
    n = config.CPU_MATRIX
    rng = np.random.default_rng()
    a = rng.random((n, n), dtype=np.float32)
    b = rng.random((n, n), dtype=np.float32)
    out = np.empty_like(a)      # результат пишем в готовый массив, без выделений памяти
    return (lambda: np.matmul(a, b, out=out)), 2 * n ** 3 / 1e9


def _worker(level, stop, gflop):
    """Цикл одного процесса: часть периода работаем, остаток спим (скважность)."""
    _lower_priority()
    job, cost = _make_job()
    parent = mp.parent_process()
    while not stop.is_set() and parent.is_alive():      # сервер умер -> выходим
        start = time.perf_counter()
        busy_until = start + config.CPU_PERIOD * level.value
        done = 0
        while time.perf_counter() < busy_until:
            job()
            done += 1
        gflop.value += done * cost
        rest = config.CPU_PERIOD - (time.perf_counter() - start)
        if rest > 0.001:
            time.sleep(rest)


class CpuHeater:
    """Управляет всеми процессами нагрузки CPU."""

    def __init__(self):
        self.threads = config.CPU_WORKERS or os.cpu_count() or 4
        self._procs = []
        self._counters = []
        self._level = mp.Value("d", 0.0, lock=False)    # общая для всех доля мощности
        self._stop = None
        self._last = (time.monotonic(), 0.0)
        # Каждый процесс должен использовать один поток BLAS, иначе потоки
        # будут мешать друг другу. Переменные наследуются дочерними процессами.
        for var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
            os.environ[var] = "1"

    @property
    def running(self):
        return bool(self._procs)

    def alive(self):
        return sum(p.is_alive() for p in self._procs)

    def set_level(self, fraction):
        self._level.value = max(0.0, min(1.0, fraction))

    def start(self):
        """Запустить процессы. Повторный вызов ничего не делает."""
        if self._procs:
            return
        self._stop = mp.Event()
        self._counters = [mp.Value("d", 0.0, lock=False) for _ in range(self.threads)]
        self._last = (time.monotonic(), 0.0)
        for counter in self._counters:
            p = mp.Process(target=_worker, args=(self._level, self._stop, counter), daemon=True)
            p.start()
            self._procs.append(p)

    def stop(self):
        if not self._procs:
            return
        self._level.value = 0.0
        self._stop.set()
        for p in self._procs:
            p.join(timeout=1.5)
            if p.is_alive():
                p.terminate()       # не вышел сам - завершаем принудительно
        self._procs, self._counters = [], []

    def gflops(self):
        """Средняя производительность с прошлого вызова."""
        now, total = time.monotonic(), sum(c.value for c in self._counters)
        then, before = self._last
        self._last = (now, total)
        return max(0.0, (total - before) / max(now - then, 1e-3))
