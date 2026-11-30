"""Мозг печки: состояние, цикл контроля и защита от перегрева."""
import threading
import time

from . import config, sensors
from .cpu_load import CpuHeater
from .gpu_load import GpuHeater


def throttle(temp, limit):
    """Коэффициент мощности от 1.0 до 0.0 в зависимости от температуры.

    Пока до предела дальше THROTTLE_BAND градусов, коэффициент равен 1.0.
    Затем он линейно падает и на пределе становится 0.0.
    Если датчика нет (temp is None), возвращается 1.0.
    """
    if temp is None:
        return 1.0
    return max(0.0, min(1.0, (limit - temp) / config.THROTTLE_BAND))


class Pechka:
    """Объединяет нагреватели и датчики. Все методы безопасны для потоков."""

    def __init__(self):
        self.lock = threading.RLock()
        self.cpu = CpuHeater()
        self.gpu = GpuHeater()
        self.cores = sensors.CoreLoad()
        self.cpu_temp = sensors.CpuTemp()
        self.cpu_name = sensors.cpu_name()

        self.settings = dict(config.DEFAULT_SETTINGS)
        self.settings["gpu_on"] &= bool(self.gpu.devices)

        self.heating = False
        self.started = 0.0
        self.last_seen = time.monotonic()   # когда браузер был на связи
        self.energy_wh = 0.0
        self.message = ""                   # сообщение, показываемое в интерфейсе
        self.snapshot = {}                  # последние показания для /api/status
        self._factors = (1.0, 1.0)          # коэффициенты защиты (CPU, GPU)
        self._has_gpu_temp = False          # читается ли температура GPU сейчас
        self._had_gpu_temp = False          # читалась ли она хоть раз
        self._gpu_blind = 0                 # сколько тактов подряд датчик молчит

    # ------------------------------------------------------------ управление
    def ignite(self):
        """Включить нагрев."""
        with self.lock:
            if not (self.settings["cpu_on"] or self.settings["gpu_on"]):
                self.message = "Включите нагрев CPU или GPU."
                return
            self.heating = True
            self.started = self.last_seen = time.monotonic()
            self.energy_wh, self.message, self._gpu_blind = 0.0, "", 0
            self._apply()

    def extinguish(self, reason=""):
        """Выключить нагрев. reason показывается пользователю."""
        with self.lock:
            self.heating = False
            self.cpu.stop()
            self.gpu.stop()
            if reason:
                self.message = reason

    def update(self, data):
        """Принять настройки из интерфейса. Всё лишнее и некорректное отбрасывается."""
        with self.lock:
            for key, value in data.items():
                if key in ("cpu_on", "gpu_on") and isinstance(value, bool):
                    self.settings[key] = value and (key == "cpu_on" or bool(self.gpu.devices))
                elif (key in config.SETTING_RANGES and isinstance(value, (int, float))
                      and value == value):          # value == value отсеивает NaN
                    low, high = config.SETTING_RANGES[key]
                    self.settings[key] = int(max(low, min(high, value)))
            if self.heating and not (self.settings["cpu_on"] or self.settings["gpu_on"]):
                self.extinguish()

    def _apply(self):
        """Передать нагревателям итоговую мощность с учётом защиты."""
        s = self.settings
        cpu_factor, gpu_factor = self._factors
        gpu_cap = 1.0 if self._has_gpu_temp else config.GPU_LEVEL_WITHOUT_SENSOR
        plan = (
            (self.cpu, s["cpu_on"], s["cpu_level"] / 100 * cpu_factor),
            (self.gpu, s["gpu_on"], min(s["gpu_level"] / 100, gpu_cap) * gpu_factor),
        )
        for heater, enabled, power in plan:
            if self.heating and enabled:
                heater.set_level(power)
                heater.start()
            else:
                heater.stop()

    # ------------------------------------------------------------ цикл контроля
    def tick(self, dt):
        """Один такт (раз в секунду): прочитать датчики, проверить защиту.

        dt: сколько секунд прошло с прошлого такта (для подсчёта энергии).
        """
        # Датчики читаются без блокировки: nvidia-smi работает заметное время
        gpus = sensors.read_gpus()
        loads = self.cores.read()
        cpu_load = sum(loads) / len(loads)
        cpu_temp = self.cpu_temp.value
        temps = [g["temp"] for g in gpus if g["temp"] is not None]
        gpu_temp = max(temps) if temps else None      # самая горячая карта

        cpu_watt = (config.CPU_IDLE_WATTS
                    + cpu_load / 100 * (config.CPU_MAX_WATTS - config.CPU_IDLE_WATTS))
        gpu_watt = sum(g["power"] or 0 for g in gpus)

        with self.lock:
            s = self.settings
            self._factors = (throttle(cpu_temp, s["cpu_limit"]), throttle(gpu_temp, s["gpu_limit"]))
            self._has_gpu_temp = gpu_temp is not None
            self._had_gpu_temp |= self._has_gpu_temp

            if self.heating:
                self.energy_wh += (cpu_watt + gpu_watt) * dt / 3600
                reason = self._emergency(cpu_temp, gpu_temp)
                if reason:
                    self.extinguish(reason)
                else:
                    self._apply()

            # Если процесс GPU сообщил об ошибке, отключаем GPU и показываем её
            errors = self.gpu.pop_errors()
            if errors:
                self.message = errors[0]
                self.settings["gpu_on"] = False
                self._apply()

            elapsed = time.monotonic() - self.started if self.heating else 0
            self.snapshot = {
                "heating": self.heating,
                "elapsed": int(elapsed),
                "remaining": int(max(0, s["timer_min"] * 60 - elapsed)) if self.heating else 0,
                "energy_wh": round(self.energy_wh, 2),
                "total_watt": round(cpu_watt + gpu_watt),
                "cpu": {
                    "name": self.cpu_name, "threads": self.cpu.threads, "cores": loads,
                    "load": round(cpu_load), "temp": cpu_temp, "watt_est": round(cpu_watt),
                    "gflops": round(self.cpu.gflops(), 1), "workers": self.cpu.alive(),
                    "throttle": round(self._factors[0], 2),
                },
                "gpu": {
                    "devices": self.gpu.devices, "sensors": gpus, "temp": gpu_temp,
                    "gflops": round(self.gpu.gflops(), 1), "workers": self.gpu.alive(),
                    "throttle": round(self._factors[1], 2),
                    "cap_without_sensor": round(config.GPU_LEVEL_WITHOUT_SENSOR * 100),
                },
                "ram": sensors.read_ram(),
            }

    def _emergency(self, cpu_temp, gpu_temp):
        """Причина немедленного выключения или пустая строка."""
        s = self.settings
        blind = self.gpu.running and self._had_gpu_temp and gpu_temp is None
        self._gpu_blind = self._gpu_blind + 1 if blind else 0

        if gpu_temp is not None and s["gpu_on"] and gpu_temp >= s["gpu_limit"] + config.HARD_MARGIN:
            return f"GPU нагрелся до {gpu_temp:.0f}°C: нагрев выключен для безопасности."
        if cpu_temp is not None and s["cpu_on"] and cpu_temp >= s["cpu_limit"] + config.HARD_MARGIN:
            return f"CPU нагрелся до {cpu_temp:.0f}°C: нагрев выключен для безопасности."
        if self._gpu_blind >= config.SENSOR_LOST_TICKS:
            return "Нет данных о температуре GPU: нагрев выключен."
        if time.monotonic() - self.started >= s["timer_min"] * 60:
            return "Таймер завершён: нагрев выключен."
        if time.monotonic() - self.last_seen > config.HEARTBEAT_TIMEOUT:
            return "Нет связи с браузером: нагрев выключен."
        return ""

    def status(self):
        """Всё, что нужно интерфейсу."""
        with self.lock:
            return {**self.snapshot, "heating": self.heating, "settings": dict(self.settings),
                    "message": self.message}

    def control_loop(self):
        """Бесконечный цикл контроля (запускается в отдельном потоке)."""
        last = time.monotonic()
        while True:
            now = time.monotonic()
            try:
                self.tick(now - last)
            except Exception as exc:
                # Цикл защиты не должен умирать: выключаем нагрев и продолжаем
                self.extinguish(f"Внутренняя ошибка: {exc}")
                print("tick:", repr(exc), flush=True)
            last = now
            time.sleep(max(0.2, 1.0 - (time.monotonic() - now)))
