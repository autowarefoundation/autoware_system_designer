// Unit tests for the workbench selection store, on a stub window.
// Run with: node --test test/js/*.test.js

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const CORE_DIR = path.join(
  __dirname,
  "..",
  "..",
  "autoware_system_designer_studio",
  "web",
  "js",
  "core",
);

// Loads sd.js and store.js against a page at `search`; returns SD, the URLs
// written, the history entries with the index of the shown one, and `go`,
// which steps through them as the browser's back and forward do.
function loadStore(search) {
  const written = [];
  const page = "http://studio.test/systems/pkg/sys/index.html";
  const entries = [`${page}${search}`];
  const shown = { index: 0 };
  let onPopState = () => {};
  const show = (url) => {
    const parsed = new URL(url);
    global.window.location = { search: parsed.search, href: parsed.href };
  };
  global.window = {
    addEventListener: (type, handler) => {
      if (type === "popstate") onPopState = handler;
    },
  };
  show(entries[0]);
  global.history = {
    replaceState: (_state, _title, url) => {
      written.push(url);
      entries[shown.index] = url;
      show(url);
    },
    pushState: (_state, _title, url) => {
      entries.splice(shown.index + 1, entries.length, url);
      shown.index += 1;
      show(url);
    },
  };
  const go = (delta) => {
    shown.index += delta;
    show(entries[shown.index]);
    onPopState();
  };
  delete require.cache[path.join(CORE_DIR, "sd.js")];
  delete require.cache[path.join(CORE_DIR, "store.js")];
  require(path.join(CORE_DIR, "sd.js"));
  require(path.join(CORE_DIR, "store.js"));
  return { SD: global.window.SD, written, entries, shown, go };
}

const params = (url) => Object.fromEntries(new URL(url).searchParams);

test("define takes the URL value when accepted and the fallback otherwise", () => {
  const { SD } = loadStore("?mode=Planning&diagram=bogus");
  SD.store.define("mode", "Runtime", (v) =>
    ["Runtime", "Planning"].includes(v),
  );
  SD.store.define("diagram", "node_diagram", (v) => v === "node_diagram");
  SD.store.define("unit", "");
  assert.equal(SD.store.get("mode"), "Planning");
  assert.equal(SD.store.get("diagram"), "node_diagram");
  assert.equal(SD.store.get("unit"), "");
});

test("set writes every defined key to the URL and emits the change once", () => {
  const { SD, written } = loadStore("");
  SD.store.define("mode", "Runtime");
  SD.store.define("job", "");
  const changes = [];
  SD.store.onChange("job", (value, previous) =>
    changes.push([value, previous]),
  );
  SD.store.set("job", "j1");
  SD.store.set("job", "j1");
  SD.store.set("job", "");
  assert.deepEqual(changes, [
    ["j1", ""],
    ["", "j1"],
  ]);
  assert.deepEqual(
    written.map((url) => new URL(url).search),
    ["?mode=Runtime&job=j1", "?mode=Runtime"],
  );
});

test("syncUrl drops URL keys that were not defined and keeps the rest", () => {
  const { SD, written } = loadStore("?activity=build&mode=Runtime");
  SD.store.define("mode", "Runtime");
  SD.store.syncUrl();
  assert.equal(new URL(written.at(-1)).search, "?activity=build&mode=Runtime");
});

test("a held key keeps its value until released", () => {
  const { SD } = loadStore("");
  SD.store.define("mode", "Runtime");
  const changes = [];
  SD.store.onChange("mode", (value) => changes.push(value));
  SD.store.hold("mode", "Planning");
  SD.store.set("mode", "Runtime");
  assert.equal(SD.store.get("mode"), "Planning");
  assert.equal(SD.store.held("mode"), true);
  SD.store.hold("mode", "Other");
  SD.store.release("mode");
  SD.store.set("mode", "Runtime");
  assert.deepEqual(changes, ["Planning", "Other", "Runtime"]);
});

test("a navigation is one history entry that back and forward restore", () => {
  const { SD, entries, shown, go } = loadStore("?activity=explore");
  SD.store.define("activity", "explore", (v) =>
    ["explore", "launch"].includes(v),
  );
  SD.store.define("view", "control");
  SD.store.define("entity", "");
  SD.store.syncUrl();
  const changes = [];
  SD.on("selection", (change) => changes.push([change.key, change.value]));

  SD.store.set("entity", "/a");
  assert.equal(entries.length, 1);
  SD.store.navigate({ view: "topics", activity: "launch" });
  assert.equal(entries.length, 2);
  assert.deepEqual(params(entries[0]), {
    activity: "explore",
    view: "control",
    entity: "/a",
  });
  SD.store.navigate({ view: "topics", activity: "launch" });
  assert.equal(entries.length, 2);

  changes.length = 0;
  go(-1);
  assert.equal(SD.store.get("activity"), "explore");
  assert.equal(SD.store.get("view"), "control");
  assert.deepEqual(changes, [
    ["activity", "explore"],
    ["view", "control"],
  ]);
  go(1);
  assert.equal(SD.store.get("activity"), "launch");
  assert.equal(SD.store.get("view"), "topics");
  assert.equal(shown.index, 1);
  assert.equal(entries.length, 2);
});

test("a history step leaves a held key and an unaccepted value aside", () => {
  const { SD, entries, go } = loadStore("");
  SD.store.define("mode", "Runtime", (v) =>
    ["Runtime", "Planning"].includes(v),
  );
  SD.store.define("activity", "explore");
  SD.store.syncUrl();
  SD.store.navigate({ mode: "Planning", activity: "launch" });
  SD.store.hold("mode", "Planning");
  go(-1);
  assert.equal(SD.store.get("mode"), "Planning");
  assert.equal(SD.store.get("activity"), "explore");
  assert.equal(params(entries[0]).mode, "Planning");
});
