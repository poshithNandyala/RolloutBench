// Keep the inspection points and their paths on the same moving surface.
(() => {
  const scene = document.querySelector(".landscape");
  const hero = scene.parentElement;
  const button = document.querySelector("#motion");
  const still = matchMedia("(prefers-reduced-motion: reduce)");
  let paused = still.matches;
  const setMotion = () => {
    hero.classList.toggle("paused", paused);
    const label = paused ? "Play animation" : "Pause animation";
    button.title = label;
    button.setAttribute("aria-label", label);
    button
      .querySelector("path")
      .setAttribute("d", paused ? "M6 4v12l10-6Z" : "M7 5v10m6-10v10");
    if (paused) scene.style.transform = "";
  };
  button.addEventListener("click", () => {
    paused = !paused;
    setMotion();
  });
  still.addEventListener("change", () => {
    paused = still.matches;
    setMotion();
  });
  setMotion();
  hero.addEventListener("pointermove", (e) => {
    if (paused || e.pointerType !== "mouse" || innerWidth < 851) return;
    const r = hero.getBoundingClientRect();
    const x = (0.5 - (e.clientX - r.left) / r.width) * 10;
    const y = (0.5 - (e.clientY - r.top) / r.height) * 14;
    scene.style.transform =
      "translate3d(" + x + "px," + y + "px,0) scale(1.02)";
  });
  hero.addEventListener("pointerleave", () => {
    scene.style.transform = "";
  });
  new IntersectionObserver(([entry]) =>
    hero.classList.toggle("outside", !entry.isIntersecting),
  ).observe(hero);
})();
