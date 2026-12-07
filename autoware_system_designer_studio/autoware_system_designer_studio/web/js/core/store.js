// Workbench selection shared by the top bar, the rail panels and the canvas.
// Every key mirrors a URL parameter, so a link reopens the same view. A held
// key stays at its value until released. A navigation adds a browser history
// entry, and the browser's back and forward restore the selection of the
// entry they land on.
(function () {
  const SD = window.SD;
  const state = {};
  const urlKeys = new Set();
  // key -> { fallback, accept }, as declared.
  const declared = new Map();
  const heldKeys = new Set();

  function readUrl(key) {
    return new URLSearchParams(window.location.search).get(key);
  }

  function writeUrl() {
    const url = new URL(window.location.href);
    urlKeys.forEach((key) => {
      const value = state[key];
      if (value) url.searchParams.set(key, value);
      else url.searchParams.delete(key);
    });
    history.replaceState(null, "", url.toString());
  }

  // Declares a key; the URL value wins over the default when it passes `accept`.
  function define(key, fallback, accept = () => true) {
    declared.set(key, { fallback, accept });
    state[key] = urlValue(key);
    urlKeys.add(key);
  }

  function urlValue(key) {
    const { fallback, accept } = declared.get(key);
    const fromUrl = readUrl(key);
    return fromUrl !== null && accept(fromUrl) ? fromUrl : fallback;
  }

  function get(key) {
    return state[key];
  }

  // Emits "selection" with the changed key; unchanged values emit nothing.
  // A held key takes no value.
  function set(key, value) {
    if (state[key] === value || heldKeys.has(key)) return;
    const previous = state[key];
    state[key] = value;
    writeUrl();
    SD.emit("selection", { key, value, previous });
  }

  // Sets the keys of `changes` in order as one step of the browser history,
  // for a user action; selection handlers, which also run within a
  // navigation or a history step, use `set`.
  function navigate(changes) {
    const from = window.location.href;
    Object.entries(changes).forEach(([key, value]) => set(key, value));
    const to = window.location.href;
    if (to === from) return;
    history.replaceState(null, "", from);
    history.pushState(null, "", to);
  }

  // Takes the selection of the URL a history step landed on, key by key in
  // declaration order; held keys stay.
  function restore() {
    const landed = [...urlKeys].map((key) => [key, urlValue(key)]);
    landed.forEach(([key, value]) => set(key, value));
    writeUrl();
  }

  // Sets `key` to `value` and holds it there until `release`.
  function hold(key, value) {
    heldKeys.delete(key);
    set(key, value);
    heldKeys.add(key);
  }

  function release(key) {
    heldKeys.delete(key);
  }

  function held(key) {
    return heldKeys.has(key);
  }

  function onChange(key, handler) {
    return SD.on("selection", (change) => {
      if (change.key === key) handler(change.value, change.previous);
    });
  }

  window.addEventListener?.("popstate", restore);

  SD.store = {
    define,
    get,
    set,
    navigate,
    hold,
    release,
    held,
    onChange,
    syncUrl: writeUrl,
  };
})();
