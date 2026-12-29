"use strict";
(() => {
  const scene = document.querySelector(".landscape");
  const hero = scene.closest(".hero");
  const canvas = scene.querySelector("canvas");
  const toggle = document.getElementById("motion");
  const still = matchMedia("(prefers-reduced-motion: reduce)");
  const phone = matchMedia("(max-width: 850px)");
  let paused = still.matches,
    visible = false,
    artist,
    frame = 0,
    previous = 0,
    time = 0;
  const pins = [...scene.querySelectorAll(".pin")];
  let current = -1;
  let x = -1,
    y = -1,
    targetX = -1,
    targetY = -1;
  function activate(index) {
    if (current === index) return;
    current = index;
    pins.forEach((pin, i) => pin.classList.toggle("spotlight", index === i));
  }
  function resize() {
    if (!artist) return;
    artist.resize(scene.clientWidth, scene.clientHeight, phone.matches);
    artist.draw(time, x, y);
  }
  function start() {
    if (artist !== undefined) return;
    try {
      artist = createRelief(canvas);
      if (!artist) return;
      resize();
      scene.classList.add("rendered");
    } catch {
      artist = null;
    }
  }
  function tick(now) {
    frame = requestAnimationFrame(tick);
    if (now - previous < 31) return;
    time += Math.min(60, now - previous) / 1000;
    previous = now;
    if (artist) {
      x += (targetX - x) * 0.16;
      y += (targetY - y) * 0.16;
      artist.draw(time, x, y);
    }
    activate(Math.floor((time + 1.2) / 4.6) % 3);
  }
  function sync() {
    cancelAnimationFrame(frame);
    const play = visible && !paused && !document.hidden;
    hero.classList.toggle("outside", !visible || document.hidden);
    hero.classList.toggle("paused", paused);
    if (!play) {
      if (paused) {
        scene.style.transform = "";
        activate(-1);
      }
      return;
    }
    start();
    previous = performance.now();
    frame = requestAnimationFrame(tick);
  }
  function label() {
    const title = paused ? "Play animation" : "Pause animation";
    toggle.title = title;
    toggle.setAttribute("aria-label", title);
    toggle
      .querySelector("path")
      .setAttribute("d", paused ? "M6 4v12l10-6Z" : "M7 5v10m6-10v10");
  }
  toggle.addEventListener("click", () => {
    paused = !paused;
    label();
    sync();
  });
  still.addEventListener("change", () => {
    paused = still.matches;
    label();
    sync();
  });
  document.addEventListener("visibilitychange", sync);
  hero.addEventListener("pointermove", (e) => {
    if (paused || phone.matches || e.pointerType !== "mouse") return;
    const r = hero.getBoundingClientRect();
    targetX = (e.clientX - r.left) / r.width;
    targetY = (e.clientY - r.top) / r.height;
    if (x < 0) {
      x = targetX;
      y = targetY;
    }
    scene.style.transform =
      "translate3d(" +
      (0.5 - targetX) * 11 +
      "px," +
      (0.5 - targetY) * 14 +
      "px,0) scale(1.016)";
  });
  hero.addEventListener("pointerleave", () => {
    scene.style.transform = "";
    targetX = x = -1;
    targetY = y = -1;
  });
  canvas.addEventListener("webglcontextlost", () => {
    scene.classList.remove("rendered");
    artist = null;
  });
  label();
  new ResizeObserver(resize).observe(scene);
  new IntersectionObserver(([entry]) => {
    visible = entry.isIntersecting;
    sync();
  }).observe(hero);
})();
