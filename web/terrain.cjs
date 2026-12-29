// Render the hero artwork locally when its geometry changes. Only two WebP files ship.
const { chromium } = require("playwright-core");
const fs = require("node:fs");
const path = require("node:path");

function paint(small) {
  const { sin, exp, pow } = Math;
  const bump = (x) => exp(-x * x);
  const clamp = (x) => Math.max(0, Math.min(1, x));
  const mix = (x, y, u) => x + (y - x) * u;
  const wave = (x, z) => {
    const offset = sin(x * 9 - z * 5.3) * 0.013 + sin(x * 23 + z * 6.5) * 0.006;
    const y = z + offset;
    const p = x + sin(y * 8 + x * 12) * 0.009;
    const summit =
      0.59 *
      bump((p - 0.775 - 0.066 * (y - 0.24)) / 0.111) *
      bump((y - 0.24) / 0.206);
    const ridge =
      0.38 *
      bump((p - 0.628 + 0.13 * (y - 0.37)) / 0.093) *
      bump((y - 0.37) / 0.24);
    const far = 0.39 * bump((p - 1.02) / 0.128) * bump((y - 0.08) / 0.19);
    const ledge =
      0.38 *
      bump((p - 0.94 + 0.12 * (y - 0.54)) / 0.142) *
      bump((y - 0.54) / 0.24);
    const base =
      0.8 +
      0.357 * y -
      0.138 * sin(x * 5.7 - 2.19 * y + 2.9) * bump((p - 0.87) / 0.35);
    const rise = summit + ridge + far + ledge;
    const erosion =
      sin(p * 22 + y * 10 + 2 * sin(p * 7 - y * 8)) * 0.041 +
      sin(p * 40 - y * 18) * 0.017 +
      sin(p * 76 + sin(p * 10) * 3 + y * 25) * 0.007 +
      sin(p * 129 + y * 17) * 0.003;
    return (
      base -
      rise +
      erosion * (rise * 1.4 + 0.14) -
      0.07 * bump((p - 0.42 + y * 0.14) / 0.174) * bump((y - 0.72) / 0.22)
    );
  };
  function draw() {
    let seed = 6584343;
    const rand = () => {
      seed = (Math.imul(1664525, seed) + 1013904223) >>> 0;
      return seed / 4294967296;
    };
    const w = small ? 560 : 1520,
      h = small ? 432 : 780;
    const ratio = small ? 1.75 : 1.55;
    const canvas = document.createElement("canvas");
    canvas.width = w * ratio;
    canvas.height = h * ratio;
    const ctx = canvas.getContext("2d");
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    const left = small ? 0.497 : 0,
      span = small ? 0.547 : 1;
    const screen = (x) => ((x - left) / span) * w,
      height = (y) => (small ? (y - 0.06) * h * 0.97 : y * h);
    const halo = ctx.createRadialGradient(
      screen(0.77),
      h * 0.42,
      0,
      screen(0.77),
      h * 0.42,
      Math.max(w * 0.39, h * 0.69),
    );
    halo.addColorStop(0, "rgba(88,164,133,.18)");
    halo.addColorStop(1, "rgba(8,24,22,0)");
    ctx.fillStyle = halo;
    ctx.fillRect(0, 0, w, h);
    for (let i = 0; i < (w * h) / 470; i++) {
      const x = rand() * w,
        y = rand() * h,
        s = rand();
      ctx.fillStyle = "rgba(196,248,224," + (0.08 + pow(s, 4) * 0.45) + ")";
      ctx.fillRect(x, y, s + 0.25, s + 0.25);
    }
    ctx.lineWidth = 1;
    for (let i = 0; i < 9; i++) {
      const x = Math.round(screen(0.48 + i * 0.073)) + 0.5;
      ctx.strokeStyle = "rgba(137,215,183,.082)";
      ctx.setLineDash([1, 5]);
      ctx.beginPath();
      ctx.moveTo(x, 24);
      ctx.lineTo(x, h);
      ctx.stroke();
      ctx.setLineDash([]);
      for (let j = 0; j < 6; j++) {
        const y = Math.round((0.083 + j * 0.165) * h) + 0.5;
        ctx.strokeStyle = "rgba(180,225,194,.36)";
        ctx.beginPath();
        ctx.moveTo(x - 3, y);
        ctx.lineTo(x + 3, y);
        ctx.moveTo(x, y - 3);
        ctx.lineTo(x, y + 3);
        ctx.stroke();
      }
    }
    // Consecutive profiles occlude each other. Slope controls the reflected light.
    const slices = small ? 116 : 186,
      cols = Math.round(w / 2.25);
    const field = [];
    for (let i = 0; i <= slices; i++) {
      const z = i / slices,
        points = [];
      for (let j = 0; j <= cols; j++)
        points.push(height(wave(left + (span * j) / cols, z)));
      field.push(points);
    }
    for (let i = 0; i < slices; i++) {
      const z = i / slices,
        row = field[i],
        next = field[i + 1];
      const profile = new Path2D();
      for (let j = 0; j <= cols; j++) {
        const x = (w * j) / cols;
        if (j === 0) profile.moveTo(x, row[j]);
        else profile.lineTo(x, row[j]);
      }
      const fill = new Path2D(profile);
      fill.lineTo(w, h + 2);
      fill.lineTo(0, h + 2);
      fill.closePath();
      ctx.fillStyle = "#0a1e1a";
      ctx.fill(fill);
      const tone = ctx.createLinearGradient(0, 0, w, 0);
      for (let j = 0; j <= cols; j += 6) {
        const dy = ((next[j] - row[j]) * slices) / h;
        const dx =
          ((row[Math.min(cols, j + 2)] - row[Math.max(0, j - 2)]) * cols) /
          (4 * h * span);
        const lit = clamp(
          0.24 +
            (-dx * 0.11 + dy * 0.12) +
            0.18 * sin((j / cols) * 13 + z * 15),
        );
        const peak = clamp(0.16 + (1 - row[j] / h) * 0.79 + lit * 0.4);
        const a =
          clamp(0.15 + lit * 0.65 + peak * 0.3) *
          (0.41 + 0.59 * bump((z - 0.32) / 0.5));
        const light = clamp(peak * lit + 0.14 + (0.5 - rand()) * 0.05);
        tone.addColorStop(
          j / cols,
          "rgba(" +
            Math.round(mix(30, 206, light)) +
            "," +
            Math.round(mix(101, 255, light)) +
            "," +
            Math.round(mix(94, 216, light)) +
            "," +
            a +
            ")",
        );
      }
      ctx.strokeStyle = tone;
      ctx.lineWidth = i % 9 === 0 ? 1.21 : 0.83;
      ctx.stroke(profile);
      if (i % 3 === 0) {
        ctx.fillStyle = "rgba(203,255,225,.43)";
        for (let j = 0; j < cols; j += 9) {
          const radius = rand() * 0.75 + 0.35;
          ctx.fillRect((w * j) / cols, row[j], radius, radius);
        }
      }
    }
    for (let i = 0; i < (w * h) / 46; i++) {
      const x = rand() * w,
        y = rand() * h;
      ctx.fillStyle =
        rand() < 0.45 ? "rgba(206,248,199,.09)" : "rgba(0,0,0,.14)";
      ctx.fillRect(x, y, 0.8, 0.8);
    }
    const fade = ctx.createLinearGradient(0, 0, w, 0);
    if (!small) {
      fade.addColorStop(0, "#081513");
      fade.addColorStop(0.22, "#081513ef");
      fade.addColorStop(0.39, "#081513b3");
      fade.addColorStop(0.56, "#08151300");
      ctx.fillStyle = fade;
      ctx.fillRect(0, 0, w, h);
    }
    const shade = ctx.createLinearGradient(0, 0, 0, h);
    shade.addColorStop(0, "#081513");
    shade.addColorStop(0.17, "#08151300");
    shade.addColorStop(0.7, "#08151300");
    shade.addColorStop(1, "#081513f5");
    ctx.fillStyle = shade;
    ctx.fillRect(0, 0, w, h);

    const positions = [
      [0.613, 0.425],
      [0.77, 0.292],
      [0.92, 0.571],
    ].map(([x, z]) => [(x - left) / span, height(wave(x, z)) / h]);
    return { image: canvas.toDataURL("image/webp", 0.885), positions };
  }
  return draw();
}
async function render() {
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  try {
    const page = await browser.newPage({ offline: true });
    for (const small of [false, true]) {
      const file = small ? "summit-small.webp" : "summit.webp";
      const result = await page.evaluate(paint, small);
      fs.writeFileSync(
        path.resolve(__dirname, "../site/static/", file),
        Buffer.from(result.image.split(",")[1], "base64"),
      );
      console.log(file, "marker positions", result.positions);
    }
  } finally {
    await browser.close();
  }
}
render().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
