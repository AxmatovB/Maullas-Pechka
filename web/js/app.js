"use strict";
// Логика интерфейса: опрос сервера, отрисовка показаний, управление и графики.
const $ = (id) => document.getElementById(id);
const RANGE_IDS = ["cpu_level", "gpu_level", "gpu_limit", "cpu_limit", "timer_min"];
const UNITS = { cpu_level: "%", gpu_level: "%", gpu_limit: "°C", cpu_limit: "°C", timer_min: " мин" };

let state = null;
let holdUntil = 0;      // пока пользователь двигает ползунок, не перезаписываем его
const history = { temp: [], watt: [] };   // последние 300 секунд для графиков

// ---------- всё в одном окне ----------
// Если окно меньше 1100x660, весь интерфейс пропорционально уменьшается.
function fit() {
  const scale = Math.min(1, innerWidth / 1100, innerHeight / 660);
  Object.assign($("app").style, {
    width: innerWidth / scale + "px", height: innerHeight / scale + "px", transform: `scale(${scale})` });
}
addEventListener("resize", () => { fit(); drawCharts(); });
fit();

// ---------- API ----------
// Заголовок X-Pechka обязателен: без него сервер отклоняет команды.
async function api(path, body) {
  const options = { headers: { "X-Pechka": "1" }, signal: AbortSignal.timeout(8000) };
  if (body !== undefined) Object.assign(options, { method: "POST", body: JSON.stringify(body) });
  const res = await fetch("/api/" + path, options);
  if (!res.ok) throw new Error(res.status);
  return res.json();
}

async function send(path, body = {}) {
  try { render(await api(path, body), false); } catch { $("offline").hidden = false; }
}

// Опрос раз в секунду. Три неудачи подряд -> сервер считается остановленным.
let busy = false, misses = 0;
async function poll() {
  if (busy) return;
  busy = true;
  try {
    render(await api("status"), true);
    misses = 0;
    $("offline").hidden = true;
  } catch {
    if (++misses >= 3) { $("offline").hidden = false; Background.setHeat(0); }
  } finally { busy = false; }
}

// Таймер в Web Worker: в скрытой вкладке обычный таймер может срабатывать раз в минуту,
// и тогда сервер решил бы, что браузер закрыт, и выключил нагрев.
const ticker = new Worker(URL.createObjectURL(
  new Blob(["setInterval(() => postMessage(0), 1000)"], { type: "text/javascript" })));
ticker.onmessage = poll;

// ---------- отрисовка ----------
// Вспомогательные функции: число с единицей, производительность, время, полоска.
const fmt = (v, unit = "", digits = 0) => v == null ? "–" : v.toFixed(digits) + unit;
const flops = (g) => g >= 1000 ? fmt(g / 1000, " TFLOPS", 2) : fmt(g, " GFLOPS");
const clock = (s) => (s >= 3600 ? Math.floor(s / 3600) + ":" : "") +
  String(Math.floor(s / 60) % 60).padStart(2, "0") + ":" + String(s % 60).padStart(2, "0");
const bar = (el, ratio) => el.style.width = 100 * Math.max(0, Math.min(1, ratio || 0)) + "%";

// s: ответ /api/status; record: добавлять ли точку в графики
function render(s, record) {
  if (!s.cpu) return;
  const previous = state;
  state = s;
  const { cpu, gpu, ram, settings: set } = s;
  const g = gpu.sensors[0] || {};

  $("gpuName").textContent = gpu.devices.length
    ? gpu.devices.map((d) => `${d.name} · ${d.units} вычисл. блоков`).join(" + ")
    : "Видеокарта с OpenCL не найдена";
  $("gpuName").title = $("gpuName").textContent;
  $("gpuTemp").textContent = fmt(gpu.temp);
  bar($("gpuBar"), gpu.temp / set.gpu_limit);
  $("gpuLoad").textContent = fmt(g.load, "%");
  $("gpuPower").textContent = fmt(g.power, " Вт", 1);
  $("gpuClock").textContent = fmt(g.clock, " МГц");
  $("gpuFan").textContent = fmt(g.fan, "%");
  $("gpuMem").textContent = g.mem_total ? `${(g.mem_used / 1024).toFixed(1)} / ${(g.mem_total / 1024).toFixed(0)} ГБ` : "–";
  $("gpuFlops").textContent = flops(gpu.gflops);
  $("gpuNote").textContent =
    gpu.temp == null ? `Нет датчика температуры: мощность GPU ограничена ${gpu.cap_without_sensor}%. Следите за картой.`
    : s.heating && gpu.throttle < 1 && set.gpu_on ? `Близко к пределу: мощность снижена до ${Math.round(gpu.throttle * 100)}%.` : "";

  $("cpuName").textContent = `${cpu.name} · ${cpu.threads} потоков`;
  $("cpuName").title = $("cpuName").textContent;
  const hasTemp = cpu.temp != null;
  $("cpuMain").textContent = fmt(hasTemp ? cpu.temp : cpu.load);
  $("cpuUnit").textContent = hasTemp ? "°C" : "% загрузки";
  bar($("cpuBar"), hasTemp ? cpu.temp / set.cpu_limit : cpu.load / 100);
  if ($("cores").children.length !== cpu.cores.length)
    $("cores").replaceChildren(...cpu.cores.map(() => document.createElement("i")));
  cpu.cores.forEach((v, i) => {
    $("cores").children[i].style.setProperty("--v", v + "%");
    $("cores").children[i].title = `Поток ${i + 1}: ${v}%`;
  });
  $("cpuLoad").textContent = fmt(cpu.load, "%");
  $("cpuPower").textContent = "~" + fmt(cpu.watt_est, " Вт");
  $("cpuFlops").textContent = flops(cpu.gflops);
  $("ram").textContent = `${ram.used_gb} / ${ram.total_gb} ГБ`;
  $("cpuNote").textContent = hasTemp ? ""
    : "Для температуры: LibreHardwareMonitor → Options → Remote Web Server → Run.";

  $("watts").textContent = s.total_watt;
  $("energy").textContent = s.energy_wh.toFixed(2) + " Вт·ч";
  $("elapsed").textContent = s.heating ? clock(s.elapsed) : "–";
  $("remaining").textContent = s.heating ? clock(s.remaining) : "–";
  $("ignite").textContent = s.heating ? "Выключить нагрев" : "Включить нагрев";
  $("ignite").classList.toggle("on", s.heating);
  $("banner").hidden = !s.message;
  $("banner").textContent = s.message;

  // Состояние определяет цвет акцента, фон и звуковые предупреждения
  const nearLimit = gpu.temp != null && set.gpu_on && gpu.temp >= set.gpu_limit - 6;
  const mood = !s.heating ? "cold" : nearLimit ? "hot" : "warm";
  // Звук только в момент изменения: новое сообщение или приближение к пределу
  if (previous && s.message && s.message !== previous.message) Sound.alert();
  else if (previous && mood === "hot" && document.body.dataset.mood !== "hot") Sound.warn();
  document.body.dataset.mood = mood;
  $("status").textContent = { cold: "Выключено", warm: "Идёт нагрев", hot: "Близко к пределу" }[mood];
  Background.setHeat(s.heating ? Math.max(.6, Math.min(1, s.total_watt / 190)) : 0);

  if (Date.now() > holdUntil) {
    for (const id of RANGE_IDS) { $(id).value = set[id]; showOutput(id); }
    $("cpu_on").checked = set.cpu_on;
    $("gpu_on").checked = set.gpu_on;
    markMode();
  }
  $("gpu_on").disabled = !gpu.devices.length;

  if (record) {
    for (const [key, value] of [["temp", gpu.temp], ["watt", s.total_watt]]) {
      history[key].push(value);
      if (history[key].length > 300) history[key].shift();
    }
  }
  drawCharts();
}

// ---------- управление ----------
function showOutput(id) {
  document.querySelector(`output[for="${id}"]`).textContent = $(id).value + UNITS[id];
}
// Подсветить режим, если оба ползунка стоят на его значении
function markMode() {
  for (const b of $("modes").children)
    b.setAttribute("aria-pressed", b.dataset.level === $("cpu_level").value && b.dataset.level === $("gpu_level").value);
}
for (const id of RANGE_IDS) {
  $(id).addEventListener("input", () => {
    holdUntil = Date.now() + 2000; showOutput(id); markMode();
    const { value, min, max } = $(id);
    Sound.slide((value - min) / (max - min));
  });
  $(id).addEventListener("change", () => send("settings", { [id]: Number($(id).value) }));
}
for (const id of ["cpu_on", "gpu_on"])
  $(id).addEventListener("change", () => {
    holdUntil = 0;
    Sound.toggle($(id).checked);
    send("settings", { [id]: $(id).checked });
  });
$("modes").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  holdUntil = 0;
  const level = Number(b.dataset.level);
  Sound.mode(level);
  send("settings", { cpu_level: level, gpu_level: level });
});
$("ignite").addEventListener("click", () => {
  const on = state && state.heating;
  if (on) Sound.stop(); else Sound.start();
  send(on ? "stop" : "start");
});

function showSound() {
  $("soundToggle").textContent = "Звук: " + (Sound.enabled ? "вкл" : "выкл");
  $("soundToggle").setAttribute("aria-pressed", Sound.enabled);
}
$("soundToggle").addEventListener("click", () => { Sound.setEnabled(!Sound.enabled); showSound(); });
showSound();
// Первое нажатие разрешает звук, чтобы потом были слышны и предупреждения
addEventListener("pointerdown", () => Sound.unlock(), { once: true });
// Лёгкий щелчок при нажатии на пустое место
addEventListener("click", (e) => { if (!e.target.closest("button, input, label")) Sound.click(); });

// ---------- графики ----------
function drawCharts() {
  if (!state) return;
  drawChart($("tempChart"), history.temp, 20, 90, "°C", state.settings.gpu_limit);
  drawChart($("wattChart"), history.watt, 0, 250, " Вт");
}

// Линейный график на canvas без библиотек. limit: пунктирная линия предела.
function drawChart(canvas, data, min, max, unit, limit) {
  const ratio = devicePixelRatio || 1, w = canvas.clientWidth, h = canvas.clientHeight;
  canvas.width = w * ratio; canvas.height = h * ratio;
  const c = canvas.getContext("2d");
  c.scale(ratio, ratio);
  const accent = getComputedStyle(document.body).getPropertyValue("--accent");
  const top = Math.max(max, ...data.filter((v) => v != null));
  const left = 28, right = 52, y = (v) => h - 6 - (v - min) / (top - min) * (h - 14);
  const x = (i) => left + (i + 300 - data.length) / 299 * (w - left - right);
  c.font = "11px Segoe UI, sans-serif"; c.fillStyle = "#a9afbd"; c.strokeStyle = "rgba(255,255,255,.08)";
  for (let i = 0; i <= 2; i++) {
    const v = min + (top - min) * i / 2;
    c.beginPath(); c.moveTo(left, y(v)); c.lineTo(w, y(v)); c.stroke();
    c.fillText(Math.round(v), 0, y(v) + 4);
  }
  if (limit) {
    c.setLineDash([3, 4]); c.strokeStyle = "rgba(255,255,255,.45)";
    c.beginPath(); c.moveTo(left, y(limit)); c.lineTo(w, y(limit)); c.stroke();
    c.setLineDash([]);
    c.fillText("предел", left + 4, y(limit) - 4);
  }
  const points = data.map((v, i) => v == null ? null : [x(i), y(v)]).filter(Boolean);
  if (!points.length) return;
  c.strokeStyle = accent; c.lineWidth = 1.5; c.lineJoin = "round";
  c.beginPath(); points.forEach((p, i) => i ? c.lineTo(...p) : c.moveTo(...p)); c.stroke();
  const last = points.at(-1);
  c.fillStyle = accent;
  c.beginPath(); c.arc(...last, 2.5, 0, 7); c.fill();
  c.fillStyle = "#eef0f4"; c.font = "600 11px Segoe UI, sans-serif";
  if (data.at(-1) != null) c.fillText(Math.round(data.at(-1)) + unit, last[0] + 8, last[1] + 4);
}

poll();
