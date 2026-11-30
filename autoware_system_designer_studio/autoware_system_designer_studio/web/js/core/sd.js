// Shared page core: the SD namespace every studio page script attaches to,
// a page-wide event bus, and the persisted theme preference.
(function () {
  const SD = window.SD || {};
  const bus = new EventTarget();

  // Page-wide events: "themechange" today; panels and overlays add their own.
  SD.on = function (type, handler) {
    const listener = (event) => handler(event.detail);
    bus.addEventListener(type, listener);
    return () => bus.removeEventListener(type, listener);
  };

  SD.emit = function (type, detail) {
    bus.dispatchEvent(new CustomEvent(type, { detail }));
  };

  // Preference storage that tolerates browsers refusing localStorage.
  SD.storage = {
    get(key) {
      try {
        return localStorage.getItem(key);
      } catch (error) {
        return null;
      }
    },
    set(key, value) {
      try {
        localStorage.setItem(key, value);
      } catch (error) {
        // The preference lasts for this page only.
      }
    },
    remove(key) {
      try {
        localStorage.removeItem(key);
      } catch (error) {
        // Nothing was stored.
      }
    },
  };

  // Preference naming the system shown last, by id; the site opens on it.
  SD.LAST_SYSTEM_KEY = "workbench.lastSystem";

  // Style shared by every page: light or dark. The system setting applies,
  // and is tracked live, while no differing choice is stored.
  const THEME_KEY = "theme";
  const SWITCH_ID = "style-switch";
  const systemDark = window.matchMedia?.("(prefers-color-scheme: dark)");

  function systemTheme() {
    return systemDark?.matches ? "dark" : "light";
  }

  function current() {
    return document.documentElement.getAttribute("data-theme") || "light";
  }

  function apply(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    document
      .querySelectorAll(`#${SWITCH_ID} button`)
      .forEach((button) =>
        button.classList.toggle("active", button.dataset.value === theme),
      );
  }

  function show(theme) {
    if (theme === current()) return;
    apply(theme);
    SD.emit("themechange", { theme });
  }

  // A choice equal to the system setting is stored as no choice.
  function select(theme) {
    if (theme === systemTheme()) SD.storage.remove(THEME_KEY);
    else SD.storage.set(THEME_KEY, theme);
    show(theme);
  }

  function toggle() {
    select(current() === "dark" ? "light" : "dark");
  }

  // Applies the style and wires the page's style switch, when present.
  function init() {
    apply(SD.storage.get(THEME_KEY) || systemTheme());
    document
      .querySelectorAll(`#${SWITCH_ID} button`)
      .forEach((button) =>
        button.addEventListener("click", () => select(button.dataset.value)),
      );
    systemDark?.addEventListener("change", () => {
      if (!SD.storage.get(THEME_KEY)) show(systemTheme());
    });
  }

  SD.theme = { init, apply, select, toggle, current };
  window.SD = SD;
})();
