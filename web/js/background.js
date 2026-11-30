"use strict";
// Анимированный dither-фон: поле течения -> матрица Байера 8x8 -> 4 цвета.
// Рисуется в уменьшенном размере и растягивается, поэтому почти не тратит ресурсы.
const Background = (() => {
  const CELL = 3;   // размер одной точки узора в пикселях экрана
  const canvas = document.getElementById("bg");
  const gl = canvas.getContext("webgl", { antialias: false, powerPreference: "low-power" });
  let target = 0, heat = 0;

  const api = { setHeat: (value) => { target = value; } };
  if (!gl) return api;

  // Шейдеры: один треугольник на весь экран, цвет считается для каждого пикселя
  const VERTEX = "attribute vec2 p; void main() { gl_Position = vec4(p, 0.0, 1.0); }";
  const FRAGMENT = `
    precision highp float;
    uniform vec2 res;
    uniform float time, heat;

    // упорядоченный дизеринг по матрице Байера
    float bayer2(vec2 a) { a = floor(a); return fract(a.x / 2.0 + a.y * a.y * 0.75); }
    float bayer4(vec2 a) { return bayer2(0.5 * a) * 0.25 + bayer2(a); }
    float bayer8(vec2 a) { return bayer4(0.5 * a) * 0.25 + bayer2(a); }

    // плавный шум
    float hash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
    float noise(vec2 p) {
      vec2 i = floor(p), f = fract(p);
      f = f * f * (3.0 - 2.0 * f);
      return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x),
                 mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), f.x), f.y);
    }

    vec3 ramp(float level, vec3 a, vec3 b, vec3 c, vec3 d) {
      return level < 0.5 ? a : level < 1.5 ? b : level < 2.5 ? c : d;
    }

    void main() {
      vec2 uv = gl_FragCoord.xy / res.y;
      float t = time * 0.06;
      vec2 p = vec2(uv.x * 0.8 + uv.y * 0.6, uv.y * 0.8 - uv.x * 0.6) * vec2(1.3, 3.2);
      vec2 warp = vec2(noise(p * 0.9 + t), noise(p * 0.9 - t + 7.3));
      float v = noise(p + warp * 1.8 - vec2(t * 2.2, 0.0)) * 0.72 + noise(p * 2.7 + warp - t) * 0.28;
      v = clamp((v - 0.5) * 1.75 + 0.42, 0.0, 1.0);

      // квантование в 4 уровня; cold и hot - холодная и горячая палитры
      float level = floor(v * 3.0 + bayer8(gl_FragCoord.xy));
      vec3 cold = ramp(level, vec3(.027, .035, .059), vec3(.055, .090, .165), vec3(.102, .188, .345), vec3(.208, .376, .620));
      vec3 hot  = ramp(level, vec3(.047, .031, .031), vec3(.145, .063, .043), vec3(.353, .137, .063), vec3(.737, .322, .118));
      gl_FragColor = vec4(mix(cold, hot, heat), 1.0);
    }`;

  function shader(type, source) {
    const s = gl.createShader(type);
    gl.shaderSource(s, source);
    gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) console.error(gl.getShaderInfoLog(s));
    return s;
  }
  const program = gl.createProgram();
  gl.attachShader(program, shader(gl.VERTEX_SHADER, VERTEX));
  gl.attachShader(program, shader(gl.FRAGMENT_SHADER, FRAGMENT));
  gl.linkProgram(program);
  gl.useProgram(program);

  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  const position = gl.getAttribLocation(program, "p");
  gl.enableVertexAttribArray(position);
  gl.vertexAttribPointer(position, 2, gl.FLOAT, false, 0, 0);
  const uni = (name) => gl.getUniformLocation(program, name);
  const uRes = uni("res"), uTime = uni("time"), uHeat = uni("heat");

  // heat плавно догоняет target: цвет меняется постепенно
  function resize() {
    canvas.width = Math.ceil(innerWidth / CELL);
    canvas.height = Math.ceil(innerHeight / CELL);
    gl.viewport(0, 0, canvas.width, canvas.height);
    draw(performance.now());
  }
  function draw(now) {
    heat += (target - heat) * 0.04;
    gl.uniform2f(uRes, canvas.width, canvas.height);
    gl.uniform1f(uTime, now / 1000);
    gl.uniform1f(uHeat, heat);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }

  addEventListener("resize", resize);
  resize();
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) {
    setInterval(() => { heat = target; draw(0); }, 1000);
  } else {
    let last = 0;
    requestAnimationFrame(function loop(now) {
      if (now - last > 40) { draw(now); last = now; }   // ~25 кадров/с достаточно
      requestAnimationFrame(loop);
    });
  }
  return api;
})();
