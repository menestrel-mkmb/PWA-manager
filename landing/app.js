(() => {
  const acts = Array.from(document.querySelectorAll("[data-act]"));
  if (!acts.length) return;

  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  if (reduceMotion.matches || !("IntersectionObserver" in window)) return;

  acts.forEach((act) => act.classList.add("is-armed"));

  const observer = new IntersectionObserver(
    (entries, currentObserver) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        entry.target.classList.add("is-seen");
        currentObserver.unobserve(entry.target);
      }
    },
    { threshold: 0.3 },
  );

  acts.forEach((act) => observer.observe(act));

  reduceMotion.addEventListener?.("change", (event) => {
    if (!event.matches) return;
    observer.disconnect();
    acts.forEach((act) => {
      act.classList.remove("is-armed");
      act.classList.add("is-seen");
    });
  });
})();
