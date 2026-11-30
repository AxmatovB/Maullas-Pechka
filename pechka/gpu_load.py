"""Нагрузка на видеокарту через OpenCL (ctypes, без внешних библиотек).

Каждая видеокарта обслуживается отдельным процессом: если драйвер упадёт,
сервер и его защита продолжат работать.
"""
import ctypes as C
import multiprocessing as mp
import time

from . import config

# Короткие имена типов OpenCL
cl_int, cl_uint, cl_ulong, size_t, ptr = C.c_int32, C.c_uint32, C.c_uint64, C.c_size_t, C.c_void_p

# Константы из заголовка CL/cl.h
DEVICE_TYPE_GPU = 4
INFO_COMPUTE_UNITS, INFO_MAX_WG = 0x1002, 0x1004
INFO_GLOBAL_MEM, INFO_NAME, INFO_VENDOR = 0x101F, 0x102B, 0x102C
MEM_READ_WRITE, MEM_COPY_HOST = 1, 32
BUILD_LOG = 0x1183

# Операций с плавающей точкой за одну итерацию цикла в ядре
FLOPS_PER_ITER = 48

# Программа, выполняющаяся на видеокарте: цепочки умножений-сложений (FMA)
# плюс обращения к видеопамяти, чтобы нагрузить и вычислительные блоки, и шину.
#
# Как устроено ядро:
#   * коэффициенты меньше 1 не дают значениям уйти в бесконечность;
#   * каждые 64 итерации идёт чтение из видеопамяти;
#   * результат записывается в буфер, чтобы компилятор не выкинул расчёт.
# Внутри самой строки допустимы только символы ASCII (это bytes).
KERNEL = b"""
__kernel void burn(__global float4* buf, const uint iters, const uint mask) {
    uint i = get_global_id(0);
    float4 a = buf[i & mask] + (float4)(0.11f, 0.23f, 0.37f, 0.41f);
    float4 b = a.yzwx * 0.7f + 0.13f;
    float4 c = a.zwxy * 0.5f + 0.29f;
    float4 d = a.wxyz * 0.3f + 0.17f;
    for (uint k = 0; k < iters; k++) {
        a = fma(a, (float4)(0.52f), b * 0.47f) + 0.011f;
        b = fma(b, (float4)(0.51f), c * 0.48f) + 0.013f;
        c = fma(c, (float4)(0.53f), d * 0.46f) + 0.017f;
        d = fma(d, (float4)(0.50f), a * 0.49f) + 0.019f;
        if ((k & 63) == 0)
            a += buf[(i * 7919u + k * 104729u) & mask] * 0.001f;
    }
    float4 s = a + b + c + d;
    buf[i & mask] = s - floor(s);
}
"""


def _load():
    """Загрузить OpenCL.dll и описать сигнатуры функций (важно для 64 бит)."""
    cl = C.WinDLL("OpenCL.dll")

    def sig(name, restype, *argtypes):
        f = getattr(cl, name)
        f.restype, f.argtypes = restype, list(argtypes)

    P = C.POINTER
    sig("clGetPlatformIDs", cl_int, cl_uint, P(ptr), P(cl_uint))
    sig("clGetDeviceIDs", cl_int, ptr, cl_ulong, cl_uint, P(ptr), P(cl_uint))
    sig("clGetDeviceInfo", cl_int, ptr, cl_uint, size_t, ptr, P(size_t))
    sig("clCreateContext", ptr, ptr, cl_uint, P(ptr), ptr, ptr, P(cl_int))
    sig("clCreateCommandQueue", ptr, ptr, ptr, cl_ulong, P(cl_int))
    sig("clCreateProgramWithSource", ptr, ptr, cl_uint, P(C.c_char_p), P(size_t), P(cl_int))
    sig("clBuildProgram", cl_int, ptr, cl_uint, P(ptr), C.c_char_p, ptr, ptr)
    sig("clGetProgramBuildInfo", cl_int, ptr, ptr, cl_uint, size_t, ptr, P(size_t))
    sig("clCreateKernel", ptr, ptr, C.c_char_p, P(cl_int))
    sig("clCreateBuffer", ptr, ptr, cl_ulong, size_t, ptr, P(cl_int))
    sig("clSetKernelArg", cl_int, ptr, cl_uint, size_t, ptr)
    sig("clEnqueueNDRangeKernel", cl_int, ptr, ptr, cl_uint, P(size_t), P(size_t),
        P(size_t), cl_uint, ptr, ptr)
    sig("clFinish", cl_int, ptr)
    return cl


def _check(code, what):
    """OpenCL возвращает 0 при успехе, иначе код ошибки."""
    if code != 0:
        raise RuntimeError(f"Ошибка OpenCL {code} ({what})")


def _info_str(cl, dev, key):
    buf = C.create_string_buffer(512)
    _check(cl.clGetDeviceInfo(dev, key, 512, buf, None), "device info")
    return buf.value.decode(errors="replace").strip()


def _info_num(cl, dev, key, kind):
    val = kind()
    _check(cl.clGetDeviceInfo(dev, key, C.sizeof(val), C.byref(val), None), "device info")
    return val.value


def _enumerate(cl):
    """Все видеокарты на всех платформах OpenCL: [(дескриптор, описание)]."""
    count = cl_uint()
    if cl.clGetPlatformIDs(0, None, C.byref(count)) != 0 or not count.value:
        return []
    platforms = (ptr * count.value)()
    cl.clGetPlatformIDs(count.value, platforms, None)
    found, seen = [], {}
    for pi, platform in enumerate(platforms):
        n = cl_uint()
        if cl.clGetDeviceIDs(platform, DEVICE_TYPE_GPU, 0, None, C.byref(n)) != 0 or not n.value:
            continue
        devices = (ptr * n.value)()
        cl.clGetDeviceIDs(platform, DEVICE_TYPE_GPU, n.value, devices, None)
        for dev in devices:
            name = _info_str(cl, dev, INFO_NAME)
            # Одна и та же карта может быть видна на двух платформах: берём один раз.
            # Две одинаковые карты лежат на одной платформе и берутся обе.
            if seen.setdefault(name, pi) != pi:
                continue
            found.append((dev, {
                "name": name,
                "vendor": _info_str(cl, dev, INFO_VENDOR),
                "units": _info_num(cl, dev, INFO_COMPUTE_UNITS, cl_uint),
                "max_wg": _info_num(cl, dev, INFO_MAX_WG, size_t),
                "memory_mb": _info_num(cl, dev, INFO_GLOBAL_MEM, cl_ulong) // (1 << 20),
            }))
    return found


def detect():
    """Список описаний видеокарт. Пустой, если OpenCL недоступен."""
    try:
        return [info for _, info in _enumerate(_load())]
    except (OSError, RuntimeError, AttributeError):
        return []


def _build(cl, index):
    """Подготовить для карты контекст, очередь, ядро и буфер."""
    dev, info = _enumerate(cl)[index]
    err = cl_int()
    devs = (ptr * 1)(dev)
    ctx = cl.clCreateContext(None, 1, devs, None, None, C.byref(err))
    _check(err.value, "context")
    queue = cl.clCreateCommandQueue(ctx, dev, 0, C.byref(err))
    _check(err.value, "queue")
    src = (C.c_char_p * 1)(KERNEL)
    program = cl.clCreateProgramWithSource(ctx, 1, src, None, C.byref(err))
    _check(err.value, "program")
    if cl.clBuildProgram(program, 1, devs, b"-cl-mad-enable", None, None) != 0:
        log = C.create_string_buffer(8192)
        cl.clGetProgramBuildInfo(program, dev, BUILD_LOG, 8192, log, None)
        raise RuntimeError("Ядро OpenCL не собралось: " + log.value.decode(errors="replace")[:400])
    kernel = cl.clCreateKernel(program, b"burn", C.byref(err))
    _check(err.value, "kernel")

    # Размер буфера: степень двойки, не больше восьмой части видеопамяти
    size = config.GPU_MAX_BUFFER_MB << 20
    while size > (info["memory_mb"] << 20) // 8 and size > (4 << 20):
        size //= 2
    zeros = (C.c_char * size)()
    buf = cl.clCreateBuffer(ctx, MEM_READ_WRITE | MEM_COPY_HOST, size, zeros, C.byref(err))
    _check(err.value, "buffer")
    return info, queue, kernel, buf, size // 16     # 16 байт = один float4


def _worker(index, level, stop, gflop, errors):
    """Процесс нагрузки одной видеокарты.

    level  доля мощности 0..1 (меняется сервером на ходу)
    stop   событие остановки
    gflop  счётчик выполненной работы
    errors очередь сообщений об ошибках
    """
    try:
        cl = _load()
        info, queue, kernel, buf, items_in_buf = _build(cl, index)
        # Чтобы были заняты все вычислительные блоки, работы даём с большим запасом
        global_size = size_t(max(1, info["units"]) * config.GPU_ITEMS_PER_UNIT)
        iters, mask = cl_uint(64), cl_uint(items_in_buf - 1)    # начинаем с малого
        buf_ref = ptr(buf)
        _check(cl.clSetKernelArg(kernel, 0, C.sizeof(buf_ref), C.byref(buf_ref)), "arg buf")
        _check(cl.clSetKernelArg(kernel, 2, C.sizeof(mask), C.byref(mask)), "arg mask")
        parent = mp.parent_process()
        while not stop.is_set() and parent.is_alive():     # сервер умер -> выходим
            duty = level.value
            if duty < 0.01:
                time.sleep(0.1)
                continue
            _check(cl.clSetKernelArg(kernel, 1, C.sizeof(iters), C.byref(iters)), "arg iters")
            start = time.perf_counter()
            _check(cl.clEnqueueNDRangeKernel(queue, kernel, 1, None, C.byref(global_size),
                                             None, 0, None, None), "enqueue")
            _check(cl.clFinish(queue), "finish")
            took = max(time.perf_counter() - start, 1e-4)
            gflop.value += global_size.value * iters.value * FLOPS_PER_ITER / 1e9
            # Автонастройка: порция должна длиться около GPU_TARGET_BATCH.
            # Короткие порции не дают сработать защите Windows (TDR, 2 секунды).
            scale = max(0.5, min(1.5, config.GPU_TARGET_BATCH / took))
            iters.value = max(16, min(200_000, int(iters.value * scale)))
            # Мощность ниже 100% достигается паузами между порциями
            if duty < 0.995:
                time.sleep(min(0.5, took * (1 - duty) / duty))
    except Exception as exc:        # ошибка должна быть видна в интерфейсе
        errors.put(f"GPU {index}: {exc}")


class GpuHeater:
    """Управляет процессами нагрузки всех найденных видеокарт."""

    def __init__(self):
        self.devices = detect()
        self._procs = []
        self._counters = []
        self._level = mp.Value("d", 0.0, lock=False)
        self._stop = None
        self._errors = mp.Queue()
        self._last = (time.monotonic(), 0.0)

    @property
    def running(self):
        return bool(self._procs)

    def alive(self):
        return sum(p.is_alive() for p in self._procs)

    def set_level(self, fraction):
        self._level.value = max(0.0, min(1.0, fraction))

    def start(self):
        """Запустить по процессу на карту. Повторный вызов ничего не делает."""
        if self._procs or not self.devices:
            return
        self._stop = mp.Event()
        self._counters = [mp.Value("d", 0.0, lock=False) for _ in self.devices]
        self._last = (time.monotonic(), 0.0)
        for i, counter in enumerate(self._counters):
            p = mp.Process(target=_worker,
                           args=(i, self._level, self._stop, counter, self._errors), daemon=True)
            p.start()
            self._procs.append(p)

    def stop(self):
        if not self._procs:
            return
        self._level.value = 0.0
        self._stop.set()
        for p in self._procs:
            p.join(timeout=2.0)
            if p.is_alive():
                p.terminate()       # не вышел сам - завершаем принудительно
        self._procs, self._counters = [], []

    def pop_errors(self):
        out = []
        while not self._errors.empty():
            out.append(self._errors.get())
        return out

    def gflops(self):
        """Средняя производительность с прошлого вызова."""
        now, total = time.monotonic(), sum(c.value for c in self._counters)
        then, before = self._last
        self._last = (now, total)
        return max(0.0, (total - before) / max(now - then, 1e-3))
