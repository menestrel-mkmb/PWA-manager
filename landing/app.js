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
  const STORAGE_KEY = "pwm.locale";
  const VALID = new Set(["system", "en-US", "pt-BR"]);
  const root = document.documentElement;
  const currentLocale = root.getAttribute("data-locale");
  const otherHref = root.getAttribute("data-locale-alt");
  const group = document.querySelector(".pwm-locale-switch");
  const controls = Array.from(document.querySelectorAll("[data-locale-value]"));
  if (!group || !controls.length || !currentLocale) return;

  function systemLocale() {
    const list = navigator.languages?.length
      ? navigator.languages
      : [navigator.language || ""];
    for (const value of list) {
      const code = String(value || "").toLowerCase();
      if (code.startsWith("pt")) return "pt-BR";
      if (code.startsWith("en")) return "en-US";
    }
    return "en-US";
  }

  function readPreference() {
    try {
      const saved = localStorage.getItem(STORAGE_KEY);
      if (VALID.has(saved)) return saved;
    } catch {
      // storage bloqueado: segue o navegador
    }
    return "system";
  }

  const targetLocale = (preference) => (
    preference === "system" ? systemLocale() : preference
  );

  let preference = readPreference();

  function applyLocale() {
    for (const control of controls) {
      const active = control.dataset.localeValue === preference;
      control.classList.toggle("pwm-locale-btn--active", active);
      if (control.tagName === "BUTTON") {
        control.setAttribute("aria-pressed", active ? "true" : "false");
      }
    }
  }

  function savePreference(value) {
    if (!VALID.has(value)) return;
    preference = value;
    try {
      localStorage.setItem(STORAGE_KEY, value);
    } catch {
      // a escolha vale só para esta página
    }
    applyLocale();
  }

  for (const control of controls) {
    if (control.tagName === "BUTTON") {
      control.addEventListener("click", () => {
        savePreference(control.dataset.localeValue);
        if (targetLocale(preference) !== currentLocale && otherHref) {
          window.location.href = otherHref + window.location.hash;
        }
      });
      continue;
    }
    control.addEventListener("click", (event) => {
      if (event.button !== 0 || event.metaKey || event.ctrlKey
          || event.shiftKey || event.altKey) return;
      savePreference(control.dataset.localeValue);
    });
  }

  const systemButton = controls.find(
    (control) => control.tagName === "BUTTON"
      && control.dataset.localeValue === "system",
  );
  if (systemButton) systemButton.hidden = false;
  applyLocale();

  window.addEventListener("languagechange", () => {
    if (preference !== "system") return;
    if (systemLocale() !== currentLocale && otherHref) {
      window.location.replace(otherHref + window.location.hash);
    }
  });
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
        announcer(button.dataset.copyFail || "");
        return;
      }

      const label = button.querySelector("[data-copy-label]");
      const original = label ? label.textContent : "";
      button.dataset.copied = "true";
      if (label) label.textContent = button.dataset.copiedLabel || original;
      announcer(button.dataset.copyOk || "");

      window.clearTimeout(resetTimer);
      resetTimer = window.setTimeout(() => {
        delete button.dataset.copied;
        if (label) label.textContent = original;
      }, 2200);
    });
  });
})();
