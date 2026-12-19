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

(() => {
  const buttons = Array.from(document.querySelectorAll("[data-copy-target]"));
  if (!buttons.length) return;

  const status = document.getElementById("copy-status");
  const announcer = (message) => {
    if (!status) return;
    status.textContent = "";
    window.setTimeout(() => {
      status.textContent = message;
    }, 30);
  };

  const fallbackCopy = (text) => {
    const field = document.createElement("textarea");
    field.value = text;
    field.setAttribute("readonly", "");
    field.style.position = "fixed";
    field.style.opacity = "0";
    document.body.appendChild(field);
    field.select();
    let copied = false;
    try {
      copied = document.execCommand("copy");
    } catch {
      copied = false;
    }
    field.remove();
    return copied;
  };

  const copyText = async (text) => {
    if (navigator.clipboard?.writeText) {
      try {
        await navigator.clipboard.writeText(text);
        return true;
      } catch {
        // segue para o fallback quando a permissão de clipboard é negada
      }
    }
    return fallbackCopy(text);
  };

  buttons.forEach((button) => {
    button.hidden = false;
    let resetTimer;

    button.addEventListener("click", async () => {
      const target = document.getElementById(button.dataset.copyTarget);
      if (!target) return;

      const copied = await copyText(target.textContent.trim());
      if (!copied) {
        announcer("Não foi possível copiar. Selecione o texto e copie manualmente.");
        return;
      }

      const label = button.querySelector("[data-copy-label]");
      const original = label ? label.textContent : "";
      button.dataset.copied = "true";
      if (label) label.textContent = "Copiado";
      announcer("Copiado para a área de transferência.");

      window.clearTimeout(resetTimer);
      resetTimer = window.setTimeout(() => {
        delete button.dataset.copied;
        if (label) label.textContent = original;
      }, 2200);
    });
  });
})();
