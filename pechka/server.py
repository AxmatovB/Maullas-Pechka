"""Локальный HTTP-сервер: отдаёт интерфейс и принимает команды.

API:
    GET  /api/status     показания и настройки
    POST /api/start      включить нагрев
    POST /api/stop       выключить нагрев
    POST /api/settings   изменить настройки (JSON)
    POST /api/shutdown   полностью остановить сервер (использует stop.bat)

Все POST-запросы должны содержать заголовок "X-Pechka: 1".
"""
import json
import os
import subprocess
import threading
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import config
from .controller import Pechka

URL = f"http://{config.HOST}:{config.PORT}"

# Белый список файлов интерфейса: адрес -> (файл, тип).
# Отдаётся только то, что перечислено здесь.
STATIC = {
    "/": ("index.html", "text/html"),
    "/favicon.ico": ("favicon.ico", "image/x-icon"),
    "/css/style.css": ("css/style.css", "text/css"),
    "/js/app.js": ("js/app.js", "text/javascript"),
    "/js/background.js": ("js/background.js", "text/javascript"),
    "/js/sound.js": ("js/sound.js", "text/javascript"),
}


class Handler(BaseHTTPRequestHandler):
    """Обработчик запросов. app задаётся в serve()."""
    app: Pechka

    def log_message(self, *args):
        pass    # интерфейс опрашивает сервер каждую секунду, лог не нужен

    def _send(self, code, body, ctype="application/json"):
        if not ctype.startswith("image/"):
            ctype += "; charset=utf-8"
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, code=200):
        self._send(code, json.dumps(data).encode())

    def _trusted(self):
        # Защита от чужих сайтов: проверка Host закрывает DNS rebinding,
        # а нестандартный заголовок в POST закрывает CSRF.
        return self.headers.get("Host") in (f"{config.HOST}:{config.PORT}",
                                            f"localhost:{config.PORT}")

    def do_GET(self):
        if not self._trusted():
            return self._json({"error": "forbidden"}, 403)
        if self.path == "/api/status":
            if self.headers.get("X-Pechka"):
                self.app.last_seen = time.monotonic()   # браузер на связи
            return self._json(self.app.status())
        if self.path in STATIC:
            name, ctype = STATIC[self.path]
            return self._send(200, (config.WEB_DIR / name).read_bytes(), ctype)
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        if not self._trusted() or self.headers.get("X-Pechka") != "1":
            return self._json({"error": "forbidden"}, 403)
        try:
            length = min(int(self.headers.get("Content-Length", 0)), 4096)
            data = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(data, dict):
                raise ValueError("ожидался объект")
        except ValueError:
            return self._json({"error": "bad request"}, 400)

        app = self.app
        app.last_seen = time.monotonic()
        if self.path == "/api/start":
            app.ignite()
        elif self.path == "/api/stop":
            app.extinguish()
            app.message = ""
        elif self.path == "/api/settings":
            app.update(data)
        elif self.path == "/api/shutdown":
            app.extinguish()
            self._json({"ok": True})
            # shutdown() нельзя вызывать из потока самого запроса
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        else:
            return self._json({"error": "not found"}, 404)
        self._json(app.status())


def _request(path, post=False):
    """Запрос к уже работающему серверу (без системного прокси)."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(URL + path, data=b"{}" if post else None,
                                 headers={"X-Pechka": "1"} if post else {})
    with opener.open(req, timeout=3) as resp:
        return json.load(resp)


def is_running():
    try:
        return "settings" in _request("/api/status")
    except Exception:
        return False


def stop_running():
    """Остановить сервер: сначала вежливо, при неудаче принудительно."""
    try:
        _request("/api/shutdown", post=True)
        for _ in range(30):
            time.sleep(0.2)
            if not config.PID_FILE.exists():
                break
        print("Печка остановлена.")
    except Exception:
        print("Сервер не отвечает.")

    if config.PID_FILE.exists():
        pid = config.PID_FILE.read_text().strip()
        if pid.isdigit():
            # Номер процесса мог достаться другой программе,
            # поэтому перед завершением проверяем командную строку
            script = (f"$p = Get-CimInstance Win32_Process -Filter 'ProcessId={pid}'; "
                      f"if ($p.CommandLine -like '*-m pechka*') {{ taskkill /PID {pid} /T /F }}")
            subprocess.run(["powershell", "-NoProfile", "-Command", script], check=False)
        config.PID_FILE.unlink(missing_ok=True)


def serve(open_browser=True):
    """Запустить сервер. Если он уже работает, только открыть браузер."""
    if is_running():
        if open_browser:
            webbrowser.open(URL)
        return
    ThreadingHTTPServer.allow_reuse_address = False   # не даём двум серверам занять порт
    server = ThreadingHTTPServer((config.HOST, config.PORT), Handler)
    app = Handler.app = Pechka()
    app.tick(0)                                       # первые показания до первого запроса
    threading.Thread(target=app.control_loop, daemon=True).start()
    config.PID_FILE.write_text(str(os.getpid()))
    if open_browser:
        threading.Timer(0.5, webbrowser.open, [URL]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.extinguish()
        server.server_close()
        config.PID_FILE.unlink(missing_ok=True)
