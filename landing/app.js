(() => {
  const STORAGE_KEY = "pwm.theme";
  const THEME_COLORS = { dark: "#2E3440", light: "#ECEFF4" };
  const VALID = new Set(["system", "dark", "light"]);
  const media = window.matchMedia?.("(prefers-color-scheme: dark)");
  const root = document.documentElement;
  const themeMeta = document.querySelector('meta[name="theme-color"]');
  const themeButtons = Array.from(document.querySelectorAll("[data-theme-value]"));

  function readPreference() {
    try {
      const saved = localStorage.getItem(STORAGE_KEY);
      if (VALID.has(saved)) return saved;
    } catch {
      // storage bloqueado: usa o sistema
    }
    return "system";
  }

  let preference = readPreference();

  function applyTheme() {
    const resolved = preference === "system"
      ? (media?.matches ? "dark" : "light")
      : preference;
    root.setAttribute("data-theme", resolved);
    if (themeMeta) themeMeta.setAttribute("content", THEME_COLORS[resolved]);
    for (const button of themeButtons) {
      const active = button.dataset.themeValue === preference;
      button.setAttribute("aria-pressed", active ? "true" : "false");
      button.classList.toggle("pwm-theme-btn--active", active);
    }
  }

  function setPreference(value) {
    if (!VALID.has(value)) return;
    preference = value;
    try {
      localStorage.setItem(STORAGE_KEY, value);
    } catch {
      // preferência vale só para esta sessão
    }
    applyTheme();
  }

  if (themeButtons.length) {
    const group = themeButtons[0].closest(".pwm-theme-switch");
    for (const button of themeButtons) {
      button.addEventListener("click", () => setPreference(button.dataset.themeValue));
    }
    if (group) group.hidden = false;
  }

  applyTheme();

  const onSchemeChange = () => {
    if (preference === "system") applyTheme();
  };
  if (media?.addEventListener) {
    media.addEventListener("change", onSchemeChange);
  } else if (media?.addListener) {
    media.addListener(onSchemeChange);
  }
})();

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
