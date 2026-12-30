// Each thread follows one case through the comparison. Repaint the glass only
// when the view or release changes. Animation frames just advance the pulses.
(() => {
  const canvas = document.getElementById("paths");
  const hero = canvas.closest(".hero");
  const toggle = document.getElementById("motion");
  const reduce = matchMedia("(prefers-reduced-motion: reduce)");
  const width = 730,
    height = 432;
  const ctx = canvas.getContext("2d");
  const layer = document.createElement("canvas");
  const plate = layer.getContext("2d");
  const stage = canvas.closest(".instrument");
  const mint = [119, 255, 204],
    amber = [255, 139, 85];
  const rgba = (c, a) => "rgba(" + c.join(",") + "," + a + ")";
  const mix = (a, b, t) => a + (b - a) * t;
  let dpr = 1,
    timer = 0,
    last = 0,
    elapsed = 0,
    visible = false,
    paused = reduce.matches;
  let fixed = stage.classList.contains("clean") ? 1 : 0,
    target = fixed,
    tweenStart = 0,
    startValue = fixed;
  let count = 12,
    passes = 9,
    paths = [];

  function halo(c, x, y, r, color, alpha, squash = 1) {
    c.save();
    c.translate(x, y);
    c.scale(1, squash);
    const g = c.createRadialGradient(0, 0, 0, 0, 0, r);
    g.addColorStop(0, rgba(color, alpha));
    g.addColorStop(0.24, rgba(color, alpha * 0.42));
    g.addColorStop(1, rgba(color, 0));
    c.fillStyle = g;
    c.fillRect(-r, -r, 2 * r, 2 * r);
    c.restore();
  }
  function mark(c, x, y, r, color) {
    c.beginPath();
    c.arc(x, y, r, 0, Math.PI * 2);
    c.fillStyle = color;
    c.fill();
  }
  function gradient(c, x1, y1, x2, y2, stops) {
    const g = c.createLinearGradient(x1, y1, x2, y2);
    stops.forEach(([t, col]) => g.addColorStop(t, col));
    return g;
  }
  function frame(c, x, y, alpha, index) {
    c.save();
    c.globalAlpha = alpha;
    c.transform(0.75, -0.425, 0, 1, x, y);
    const pane = (z, inset = 0) => {
      c.beginPath();
      c.roundRect(
        -80 + z + inset,
        -122 + z * 0.56 + inset,
        160 - 2 * inset,
        244 - 2 * inset,
        14,
      );
    };
    const edge = gradient(c, -72, -125, 80, 122, [
      [0, "#437069"],
      [0.2, "#f0fff6"],
      [0.28, "#5fe2c0"],
      [0.49, "#215043"],
      [0.69, "#61f7be"],
      [0.86, "#b2f9dc"],
      [1, "#235045"],
    ]);
    for (let i = 10; i > 0; i -= 1) {
      pane(i);
      c.lineWidth = 1.45;
      c.strokeStyle = i > 8 || i === 2 ? edge : "rgba(22,89,76,.4)";
      c.stroke();
    }
    pane(0);
    c.save();
    c.clip();
    c.fillStyle = gradient(c, -80, -128, 70, 108, [
      [0, "#77d7ba66"],
      [0.05, "#336d605e"],
      [0.27, "#0b312bee"],
      [0.53, "#25675d77"],
      [0.7, "#113d35bf"],
      [0.87, "#04201fd9"],
      [1, "#50ab9566"],
    ]);
    c.fillRect(-82, -126, 170, 254);
    c.fillStyle = gradient(c, -80, -120, 70, -55, [
      [0, "#effff675"],
      [0.1, "#e1ffff0e"],
      [0.12, "#d8ffec25"],
      [0.36, "#8dffcc04"],
      [0.4, "#d3ffeb35"],
      [0.96, "#10281f03"],
      [1, "#b4ffe63b"],
    ]);
    c.fillRect(-82, -125, 165, 250);
    for (let i = -72; i <= 72; i += 4) {
      for (let k = -114; k <= 114; k += 4) mark(c, i, k, 0.4, "#caffef39");
    }
    halo(c, 20, 2, 127, mint, 0.55, 0.66);
    c.restore();
    c.lineWidth = 1.65;
    c.strokeStyle = edge;
    pane(0);
    c.stroke();
    c.lineWidth = 0.65;
    c.strokeStyle = "#cffffb70";
    pane(0, 5);
    c.stroke();
    c.fillStyle = "#caffebb5";
    c.font = "11px 'Geist Mono', monospace";
    c.fillText("0" + (index + 1), -64, -90);
    for (let i = 0; i < 27; i++) {
      c.fillStyle = i % 5 ? "#bfffe54d" : "#dbffeba0";
      c.fillRect(-65, 50 + i * 2.1, i % 5 ? 5 : 10, 0.55);
    }
    c.restore();
  }
  function beam(i, side, t, fraction) {
    // Two smooth bundles leave the gate. On a repair the lower paths rejoin the upper ones.
    const index = i - (count - 1) / 2;
    if (side === 0) {
      const twist = Math.cos(Math.PI * t * 1.25);
      return [
        -6 + 272 * t,
        228 +
          41 * Math.sin(1.44 * Math.PI * t) -
          7 * t +
          index * (12 * twist + 1.7) +
          Math.sin(t * 3 + i * 0.43) * 8,
      ];
    }
    const fail = i >= passes;
    const spread = (i - (passes - 1) * 0.5) * 9;
    const y0 = 225 + index * 6.5;
    const end = mix(118 + spread, 155 + index * 8.4, fraction);
    const y1 = fail ? mix(313 + (i - passes) * 17, end, fraction) : end;
    const s = t * t * (3 - 2 * t);
    const wave =
      Math.sin(t * Math.PI * 2) * (fail ? mix(18, -16, fraction) : -16);
    return [
      335 + t * 414,
      mix(y0, y1, s) + wave + Math.sin(t * Math.PI) * index * 2.1,
    ];
  }
  function trace(c, i, side, color, fraction) {
    const points = [];
    const path = new Path2D();
    for (let j = 0; j <= 120; j++) {
      const pos = beam(i, side, j / 120, fraction);
      points.push(pos);
      if (!j) path.moveTo(...pos);
      else path.lineTo(...pos);
    }
    const light = gradient(
      c,
      points[0][0],
      0,
      points.at(-1)[0],
      0,
      side
        ? [
            [0, rgba(color, 0.98)],
            [0.28, rgba(color, 0.92)],
            [0.75, rgba(color, 0.83)],
            [1, rgba(color, 0)],
          ]
        : [
            [0, rgba(color, 0)],
            [0.36, rgba(color, 0.48)],
            [1, rgba(color, 1)],
          ],
    );
    c.strokeStyle = light;
    for (const [stroke, opacity] of [
      [12, 0.034],
      [5, 0.09],
      [1.25, 0.95],
    ]) {
      c.lineWidth = stroke;
      c.globalAlpha = opacity;
      c.stroke(path);
    }
    c.globalAlpha = 1;
    paths.push({ i, points, color, side });
  }
  function backdrop(fraction) {
    paths = [];
    const c = plate;
    c.setTransform(dpr, 0, 0, dpr, 0, 0);
    c.clearRect(0, 0, width, height);
    halo(c, 302, 207, 286, [53, 169, 144], 0.28);
    halo(c, 526, 141, 200, mint, 0.116, 0.56);
    halo(c, 531, 299, 169, amber, 0.16 * (1 - fraction), 0.53);
    for (let x = 47; x < 710; x += 14) {
      for (let y = 12; y < 421; y += 14) {
        const a =
          0.17 *
          Math.max(
            0,
            Math.min(1, x / 225, (730 - x) / 85, y / 100, (432 - y) / 84),
          );
        mark(c, x, y, 0.7, rgba([151, 215, 190], a));
      }
    }
    c.strokeStyle = "#aefbdd60";
    c.lineWidth = 0.9;
    for (const [x, y] of [
      [89, 82],
      [89, 348],
      [635, 40],
      [635, 390],
      [313, 390],
    ]) {
      c.beginPath();
      c.moveTo(x - 4, y);
      c.lineTo(x + 4, y);
      c.moveTo(x, y - 4);
      c.lineTo(x, y + 4);
      c.stroke();
    }
    c.setLineDash([2, 4]);
    c.strokeStyle = "#aefbdd36";
    c.beginPath();
    c.moveTo(40, 221);
    c.lineTo(697, 221);
    c.moveTo(304, 19);
    c.lineTo(304, 412);
    c.stroke();
    c.setLineDash([]);
    for (let i = 0; i < count; i++) trace(c, i, 0, mint, fraction);
    for (let j = 0; j < 3; j++)
      frame(c, 240 + 53 * j, 186 + 29 * j, 0.65 + 0.17 * j, j);
    c.save();
    c.globalCompositeOperation = "lighter";
    for (let i = 0; i < count; i++) {
      const entry = beam(i, 0, 1, fraction);
      const exit = beam(i, 1, 0, fraction);
      c.beginPath();
      c.moveTo(...entry);
      c.bezierCurveTo(entry[0] + 26, entry[1], exit[0] - 28, exit[1], ...exit);
      c.strokeStyle = rgba(mint, 0.24);
      c.lineWidth = 0.95;
      c.stroke();
    }
    halo(c, 325, 220, 139, mint, 0.23, 0.56);
    for (let i = 0; i < count; i++) {
      const color =
        i >= passes
          ? amber.map((v, k) => Math.round(mix(v, mint[k], fraction)))
          : mint;
      trace(c, i, 1, color, fraction);
      const [x, y] = beam(i, 1, 0, fraction);
      halo(c, x, y, 17, color, 0.82, 0.9);
      mark(c, x, y, 1.45, "#d7fff5");
    }
    halo(c, 334, 221, 86, [201, 255, 236], 0.44, 0.35);
    c.restore();
    // Small deterministic stars rather than frame-dependent visual noise.
    for (let i = 0; i < 110; i++) {
      const x = 109 + ((i * 271) % 500),
        y = 47 + ((i * 79) % 344);
      mark(c, x, y, i % 6 === 0 ? 1 : 0.55, rgba(mint, 0.2 + (i % 9) * 0.046));
    }
  }
  function paint() {
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(layer, 0, 0);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.save();
    ctx.globalCompositeOperation = "lighter";
    for (const { points, i, color, side } of paths) {
      const t =
        (elapsed * (0.00018 + (i % 4) * 0.00003) + i * 0.314 + side * 0.24) % 1;
      const head = Math.floor(t * 120);
      const [x, y] = points[head];
      const fade = Math.min(t * 8, 1, (1 - t) * 8);
      const length = Math.min(head, 13);
      if (!length) continue;
      ctx.beginPath();
      ctx.moveTo(...points[head - length]);
      for (let j = head - length + 1; j <= head; j++) ctx.lineTo(...points[j]);
      ctx.strokeStyle = gradient(ctx, points[head - length][0], 0, x, 0, [
        [0, rgba(color, 0)],
        [1, rgba(color, 0.89 * fade)],
      ]);
      ctx.lineWidth = i % 3 ? 1.5 : 2.7;
      ctx.stroke();
      halo(ctx, x, y, i % 3 ? 9 : 16, color, 0.82 * fade);
      mark(ctx, x, y, i % 3 ? 1.25 : 1.95, rgba([250, 255, 244], fade));
    }
    ctx.restore();
  }
  function flow(now) {
    timer = 0;
    if (!visible || paused || document.hidden) return;
    if (now - last >= 32) {
      elapsed += Math.min(now - last, 80);
      last = now;
      if (target !== fixed) {
        const t = Math.min(1, (now - tweenStart) / 530);
        fixed = t === 1 ? target : mix(startValue, target, t * t * (3 - 2 * t));
        backdrop(fixed);
      }
      paint();
    }
    timer = requestAnimationFrame(flow);
  }
  function update() {
    if (timer) cancelAnimationFrame(timer);
    timer = 0;
    hero.classList.toggle("paused", paused);
    const label = paused ? "Play animation" : "Pause animation";
    toggle.setAttribute("aria-label", label);
    toggle.title = label;
    toggle
      .querySelector("path")
      .setAttribute("d", paused ? "M6 4v12l10-6Z" : "M7 5v10m6-10v10");
    if (paused || !visible || document.hidden) {
      if (target !== fixed) {
        fixed = target;
        backdrop(fixed);
        paint();
      }
    } else timer = requestAnimationFrame(flow);
  }
  function resize() {
    dpr = Math.min(
      2,
      Math.max(1.4, (window.devicePixelRatio * canvas.clientWidth) / width),
    );
    canvas.width = layer.width = Math.round(width * dpr);
    canvas.height = layer.height = Math.round(height * dpr);
    backdrop(fixed);
    paint();
  }
  canvas.addEventListener("release", (e) => {
    count = e.detail.total;
    if (!e.detail.ok) passes = e.detail.passed;
    startValue = fixed;
    target = e.detail.ok ? 1 : 0;
    tweenStart = performance.now();
    update();
  });
  toggle.addEventListener("click", () => {
    paused = !paused;
    update();
  });
  reduce.addEventListener("change", () => {
    paused = reduce.matches;
    update();
  });
  document.addEventListener("visibilitychange", update);
  new IntersectionObserver(([entry]) => {
    visible = entry.isIntersecting;
    update();
  }).observe(hero);
  new ResizeObserver(resize).observe(canvas);
  document.fonts.ready.then(resize);
  resize();
  update();
})();
