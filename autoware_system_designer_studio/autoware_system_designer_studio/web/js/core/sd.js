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

  // Display text of a communication domain: "main (1)" with an identifier,
  // "main" without one.
  SD.domainLabel = (name, id) =>
    Number.isInteger(id) ? `${name} (${id})` : name || "";

  // Display text of a byte count in B, KB or MB; "" without one.
  SD.sizeLabel = (bytes) => {
    if (bytes === null || bytes === undefined) return "";
    if (bytes >= 1048576) return `${(bytes / 1048576).toFixed(1)} MB`;
    if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${Math.round(bytes)} B`;
  };

  // Preference naming the system shown last, by id; the site opens on it.
  SD.LAST_SYSTEM_KEY = "workbench.lastSystem";

  // Style shared by every page: light, dark, or system. System shows the
  // browser's colour scheme, tracked live, and holds while nothing is stored.
  const THEME_KEY = "theme";
  const SWITCH_ID = "style-switch";
  const SYSTEM = "system";
  const systemDark = window.matchMedia?.("(prefers-color-scheme: dark)");

  function systemTheme() {
    return systemDark?.matches ? "dark" : "light";
  }

  // The selected style: "light", "dark" or "system".
  function choice() {
    const stored = SD.storage.get(THEME_KEY);
    return stored === "light" || stored === "dark" ? stored : SYSTEM;
  }

  // The theme on screen: "light" or "dark".
  function current() {
    return document.documentElement.getAttribute("data-theme") || "light";
  }

  function apply(theme) {
    document.documentElement.setAttribute("data-theme", theme);
  }

  function mark() {
    const selected = choice();
    document
      .querySelectorAll(`#${SWITCH_ID} button`)
      .forEach((button) =>
        button.classList.toggle("active", button.dataset.value === selected),
      );
  }

  function refresh() {
    const selected = choice();
    const theme = selected === SYSTEM ? systemTheme() : selected;
    const changed = theme !== current();
    apply(theme);
    mark();
    if (changed) SD.emit("themechange", { theme });
  }

  function select(style) {
    if (style === SYSTEM) SD.storage.remove(THEME_KEY);
    else SD.storage.set(THEME_KEY, style);
    refresh();
  }

  // Applies the style and wires the page's style switch, when present.
  function init() {
    refresh();
    document
      .querySelectorAll(`#${SWITCH_ID} button`)
      .forEach((button) =>
        button.addEventListener("click", () => select(button.dataset.value)),
      );
    systemDark?.addEventListener("change", refresh);
  }

  SD.theme = { init, apply, select, current, choice };
  window.SD = SD;
})();
