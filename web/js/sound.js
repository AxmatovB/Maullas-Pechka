"use strict";
// Звуки интерфейса: без аудиофайлов, синтезируются через WebAudio.
const Sound = (() => {
  let ctx = null, out = null, lastTick = 0;
  let enabled = localStorage.getItem("sound") !== "off";

  // Браузер разрешает звук только после действия пользователя
  function ready() {
    if (!enabled) return false;
    if (!ctx) {
      ctx = new AudioContext();
      out = ctx.createGain();
      out.gain.value = .7;
      out.connect(ctx.destination);
    }
    if (ctx.state === "suspended" && ctx.resume) ctx.resume().catch(() => {});
    return true;
  }

  // Одна нота: скользит от freq к to, мягко начинается и затухает
  function tone(freq, { to = freq, at = 0, length = .12, type = "sine", volume = .3 } = {}) {
    const t = ctx.currentTime + at, osc = ctx.createOscillator(), gain = ctx.createGain();
    osc.type = type;
    osc.frequency.setValueAtTime(freq, t);
    osc.frequency.exponentialRampToValueAtTime(to, t + length);
    gain.gain.setValueAtTime(.0001, t);
    gain.gain.exponentialRampToValueAtTime(volume, t + .008);
    gain.gain.exponentialRampToValueAtTime(.0001, t + length);
    osc.connect(gain).connect(out);
    osc.start(t);
    osc.stop(t + length + .02);
  }

  // Шум через фильтр: эффект «разгорелось» / «погасло»
  function whoosh(from, to, length, volume) {
    const t = ctx.currentTime, buffer = ctx.createBuffer(1, Math.ceil(ctx.sampleRate * length), ctx.sampleRate);
    const data = buffer.getChannelData(0);
    for (let i = 0; i < data.length; i++) data[i] = Math.random() * 2 - 1;
    const src = ctx.createBufferSource(), filter = ctx.createBiquadFilter(), gain = ctx.createGain();
    src.buffer = buffer;
    filter.type = "lowpass";
    filter.frequency.setValueAtTime(from, t);
    filter.frequency.exponentialRampToValueAtTime(to, t + length);
    gain.gain.setValueAtTime(.0001, t);
    gain.gain.exponentialRampToValueAtTime(volume, t + length * .3);
    gain.gain.exponentialRampToValueAtTime(.0001, t + length);
    src.connect(filter).connect(gain).connect(out);
    src.start(t);
  }

  const sounds = {
    // Режимы: чем выше уровень, тем больше нот, выше и резче
    mode(level) {
      if (level <= 30) tone(330, { length: .22 });
      else if (level <= 60) [392, 523].forEach((f, i) => tone(f, { at: i * .08, length: .16 }));
      else if (level <= 85) [440, 554, 740].forEach((f, i) => tone(f, { at: i * .07, length: .14, type: "triangle" }));
      else {
        [523, 659, 784, 1047].forEach((f, i) => tone(f, { at: i * .06, length: .16, type: "square", volume: .13 }));
        tone(70, { to: 45, length: .55, type: "sawtooth", volume: .25 });
      }
    },
    // Ползунок: чем больше значение, тем выше щелчок (ratio 0..1)
    slide(ratio) {
      if (performance.now() - lastTick < 45) return;
      lastTick = performance.now();
      tone(260 + ratio * 900, { length: .045, type: "triangle", volume: .18 });
    },
    toggle(on) {
      tone(on ? 480 : 720, { to: on ? 720 : 480, length: .09 });
    },
    // Включение и выключение нагрева
    start() {
      whoosh(200, 3200, .9, .35);
      tone(110, { to: 440, length: .7, type: "triangle" });
      tone(660, { at: .55, length: .3, volume: .2 });
    },
    stop() {
      whoosh(2400, 120, .7, .25);
      tone(440, { to: 90, length: .6, type: "triangle" });
    },
    // Приближение к пределу температуры
    warn() {
      [0, .18].forEach((at) => tone(880, { at, length: .12, type: "square", volume: .14 }));
    },
    // Сервер сам выключил нагрев или сообщил об ошибке
    alert() {
      [784, 587, 392].forEach((f, i) => tone(f, { at: i * .16, length: .22, type: "triangle" }));
    },
    // Обычное нажатие
    click() {
      tone(900, { to: 600, length: .04, volume: .2 });
    },
  };

  // Публичный интерфейс; выбор «вкл/выкл» запоминается в браузере
  const api = {
    get enabled() { return enabled; },
    setEnabled(value) {
      enabled = value;
      localStorage.setItem("sound", value ? "on" : "off");
      if (value) api.click();
    },
    unlock: () => { ready(); },
  };
  for (const [name, play] of Object.entries(sounds))
    api[name] = (arg) => { if (ready()) play(arg); };
  return api;
})();
