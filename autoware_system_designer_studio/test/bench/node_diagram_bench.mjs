// Measures the node diagram of served or packed studio pages in headless
// Chrome, each page in its own column: the time to the first drawing with and
// without the layout cache, the frame time over a scripted zoom and pan, the
// cost of restyling every link, and the size of the page.
//
//   node node_diagram_bench.mjs [LABEL=]<system page URL>... [--mode MODE]
//     [--closed] [--json FILE] [--shots DIR] [--prepare SCRIPT]
//
// Several pages compare builds of the studio. A page that draws the diagram
// as SVG elements is measured through them. Every component is opened to its
// nodes unless --closed is given; --shots writes a screenshot of each page at
// three zooms into an existing directory, and --prepare runs a script in the
// page before the measurement. Chrome runs without a frame rate limit, so a
// frame time is the time the page needs for one frame.

import { spawn } from "node:child_process";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { parseArgs } from "node:util";

const CHROME = process.env.CHROME || "google-chrome";
const VIEWPORT = [1600, 1000];
const READY_TIMEOUT_MS = 600000;
// Point of the drawing the screenshots centre on, as shares of its width and height.
const SHOT_AT = [0.5, 0.5];

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function launchChrome() {
  const profile = await mkdtemp(join(tmpdir(), "node-diagram-bench-"));
  const chrome = spawn(
    CHROME,
    [
      "--headless=new",
      "--remote-debugging-port=0",
      `--user-data-dir=${profile}`,
      `--window-size=${VIEWPORT.join(",")}`,
      "--disable-frame-rate-limit",
      "--disable-gpu-vsync",
      "--enable-precise-memory-info",
      "--ignore-gpu-blocklist",
      "--enable-gpu",
      "--no-first-run",
      "about:blank",
    ],
    { stdio: "ignore" },
  );
  let port = null;
  for (let attempt = 0; attempt < 100 && !port; attempt += 1) {
    await sleep(100);
    try {
      port = (await readFile(join(profile, "DevToolsActivePort"), "utf8"))
        .split("\n")[0]
        .trim();
    } catch {
      // Chrome has not written its port yet.
    }
  }
  if (!port) throw new Error("Chrome did not start");
  const close = async () => {
    chrome.kill();
    await sleep(300);
    await rm(profile, { recursive: true, force: true }).catch(() => {});
  };
  return { port, close };
}

// Session with the first page of the browser.
async function connect(port) {
  const targets = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
  const page = targets.find((target) => target.type === "page");
  const socket = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    socket.addEventListener("open", resolve);
    socket.addEventListener("error", reject);
  });
  let nextId = 0;
  const pending = new Map();
  socket.addEventListener("message", (event) => {
    const message = JSON.parse(event.data);
    const waiter = pending.get(message.id);
    if (!waiter) return;
    pending.delete(message.id);
    if (message.error) waiter.reject(new Error(message.error.message));
    else waiter.resolve(message.result);
  });
  const send = (method, params = {}) =>
    new Promise((resolve, reject) => {
      nextId += 1;
      pending.set(nextId, { resolve, reject });
      socket.send(JSON.stringify({ id: nextId, method, params }));
    });
  const evaluate = async (expression) => {
    const { result, exceptionDetails } = await send("Runtime.evaluate", {
      expression,
      awaitPromise: true,
      returnByValue: true,
    });
    if (exceptionDetails)
      throw new Error(
        exceptionDetails.exception?.description || exceptionDetails.text,
      );
    return result.value;
  };
  return { send, evaluate, close: () => socket.close() };
}

// Loads `url` and waits for the diagram on its canvas to be drawn; returns
// the milliseconds from the navigation to the drawing and the module's own
// timings.
async function open(session, url) {
  await session.send("Page.navigate", { url: "about:blank" });
  await sleep(300);
  await session.send("Page.navigate", { url });
  const deadline = Date.now() + READY_TIMEOUT_MS;
  for (;;) {
    await sleep(20);
    const state = await session
      .evaluate(
        `(async () => {
          if (document.querySelector(".diagram-error"))
            return { error: document.querySelector(".diagram-error").textContent };
          const module = window.SD?.diagrams?.shown;
          if (!module || location.href === "about:blank") return null;
          await module.ready;
          if (!module.currentGraph) return null;
          await new Promise((resolve) => requestAnimationFrame(resolve));
          await new Promise((resolve) => requestAnimationFrame(resolve));
          return { drawn: performance.now(), timings: { ...module.timings } };
        })()`,
      )
      .catch(() => null);
    if (state?.error) throw new Error(state.error);
    if (state) return state;
    if (Date.now() > deadline) throw new Error(`no diagram drawn at ${url}`);
  }
}

// Runs in the page: the view script and the restyle rounds on the shown module.
async function measureInPage() {
  const module = window.SD.diagrams.shown;
  const frame = () => new Promise((resolve) => requestAnimationFrame(resolve));
  const summary = (values) => {
    if (!values.length) return null;
    const sorted = [...values].sort((a, b) => a - b);
    const at = (share) =>
      sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * share))];
    const round = (value) => Math.round(value * 100) / 100;
    return {
      median: round(at(0.5)),
      p95: round(at(0.95)),
      max: round(sorted[sorted.length - 1]),
    };
  };

  const view = module.container.getBoundingClientRect();
  const bounds = module.graphBBox;
  const fit = module.getMinZoom();
  const near = 1.5;
  const middle = Math.sqrt(fit * near);
  const centreX = bounds.x + bounds.width / 2;
  const centreY = bounds.y + bounds.height / 2;
  const at = (k, x, y) => ({
    k,
    x: view.width / 2 - x * k,
    y: view.height / 2 - y * k,
  });
  const steps = (count, viewAt) =>
    Array.from({ length: count }, (_, i) => viewAt(i / (count - 1)));
  const across = (k, count) =>
    steps(count, (t) =>
      at(k, bounds.x + bounds.width * (0.1 + 0.8 * t), centreY),
    );
  const phases = {
    overview: steps(90, (t) =>
      at(fit, centreX + (Math.sin(t * Math.PI * 4) * 100) / fit, centreY),
    ),
    zoom: [
      ...steps(120, (t) => at(fit * (near / fit) ** t, centreX, centreY)),
      ...steps(120, (t) => at(near * (fit / near) ** t, centreX, centreY)),
    ],
    middle: across(middle, 180),
    near: across(near, 240),
  };

  const show = async (target) => {
    module.transform = { ...target };
    module.updateTransform();
    return frame();
  };

  const frames = {};
  const draws = {};
  let most = 0;
  for (const [name, views] of Object.entries(phases)) {
    const intervals = [];
    const drawn = [];
    let last = await show(views[0]);
    for (const target of views) {
      const now = await show(target);
      intervals.push(now - last);
      last = now;
      if (module.scene) {
        drawn.push(module.timings.frame);
        most = Math.max(most, module.timings.marks);
      }
    }
    frames[name] = summary(intervals);
    draws[name] = summary(drawn);
  }

  // The same views drawn one after the other, each waited for until it is
  // rasterized; last, since reading a canvas back may move it off the GPU.
  const rasters = {};
  const rasterized = () => {
    for (const [name, views] of Object.entries(phases)) {
      const spans = [];
      for (const target of views) {
        module.transform = { ...target };
        const started = performance.now();
        module.drawScene();
        module.sceneRenderer.finish();
        spans.push(performance.now() - started);
      }
      rasters[name] = summary(spans);
    }
  };

  // Every link takes a new width and colour per round, at the middle zoom.
  await show(at(middle, centreX, centreY));
  const shades = ["#e29bbf", "#bb5ca8", "#7a3596", "#351766"];
  const paths = module.scene
    ? null
    : [...module.container.querySelectorAll(".edge-path")];
  const count = module.scene ? module.scene.links.length : paths.length;
  const plain = paths?.map((path) => path.getAttribute("stroke-width"));
  const applied = [];
  const settled = [];
  let last = await frame();
  for (let round = 0; round < 40; round += 1) {
    const started = performance.now();
    for (let index = 0; index < count; index += 1) {
      const pick = (index * 7 + round * 13) % 16;
      if (module.scene) {
        const link = module.scene.links[index];
        module.scene.styleLink(
          index,
          link.baseWidth * (1 + pick / 4),
          shades[pick % 4],
        );
      } else {
        const path = paths[index];
        path.setAttribute(
          "stroke-width",
          parseFloat(path.getAttribute("stroke-width") || 1) *
            (pick % 2 ? 1.25 : 0.8),
        );
        path.style.stroke = shades[pick % 4];
      }
    }
    if (module.scene) module.updateTransform();
    else module.zoomLayer.setAttribute("data-round", round);
    applied.push(performance.now() - started);
    const now = await frame();
    settled.push(now - last);
    last = now;
  }

  for (let index = 0; index < count; index += 1) {
    if (module.scene) module.scene.styleLink(index, null, null);
    else {
      paths[index].setAttribute("stroke-width", plain[index]);
      paths[index].style.stroke = "";
    }
  }
  if (module.sceneRenderer?.finish) rasterized();

  await show(at(fit, centreX, centreY));
  return {
    viewport: [Math.round(view.width), Math.round(view.height)],
    zoom: { fit, middle, near },
    links: count,
    marks: module.scene
      ? {
          boxes: module.scene.boxes.length,
          links: module.scene.links.length,
          ports: module.scene.ports.length,
          texts: module.scene.texts.length,
          mostDrawn: most,
        }
      : null,
    elements: module.container.querySelectorAll("*").length,
    frames,
    draws,
    rasters,
    restyle: { apply: summary(applied), frame: summary(settled) },
  };
}

async function pageSize(session) {
  await session.send("HeapProfiler.collectGarbage");
  const { metrics } = await session.send("Performance.getMetrics");
  const value = (name) => metrics.find((m) => m.name === name)?.value ?? null;
  return {
    heapMB: Math.round((value("JSHeapUsedSize") / 1048576) * 10) / 10,
    domNodes: value("Nodes"),
  };
}

async function measure(base, { mode, closed, shots, prepare }, label) {
  const chrome = await launchChrome();
  try {
    const session = await connect(chrome.port);
    await session.send("Page.enable");
    await session.send("Performance.enable");

    const url = new URL(base);
    if (mode) url.searchParams.set("mode", mode);
    if (!closed) {
      // Component names come from the structure, which the page loads first.
      await open(session, url.toString());
      const names = await session.evaluate(
        `window.SD.diagrams.shown.structureRoot.children
          .filter((child) => child.children?.length)
          .map((child) => child.name)`,
      );
      url.searchParams.set(
        "depth",
        names.map((name) => `${name}:99`).join(","),
      );
    }
    const cold = await open(session, url.toString());
    const warm = await open(session, url.toString());
    const gpu = await session.evaluate(
      `(() => {
        const gl = document.createElement("canvas").getContext("webgl2");
        const info = gl?.getExtension("WEBGL_debug_renderer_info");
        return info ? gl.getParameter(info.UNMASKED_RENDERER_WEBGL) : "none";
      })()`,
    );
    if (prepare) await session.evaluate(prepare);
    const run = await session.evaluate(`(${measureInPage.toString()})()`);
    const size = await pageSize(session);
    if (shots) {
      for (const zoom of ["fit", "middle", "near"]) {
        await session.evaluate(
          `(async () => {
            const module = window.SD.diagrams.shown;
            const view = module.container.getBoundingClientRect();
            const bounds = module.graphBBox;
            const k = ${JSON.stringify(run.zoom)}.${zoom};
            module.transform = {
              k,
              x: view.width / 2 - (bounds.x + bounds.width * ${SHOT_AT[0]}) * k,
              y: view.height / 2 - (bounds.y + bounds.height * ${SHOT_AT[1]}) * k,
            };
            module.updateTransform();
            await new Promise((resolve) => requestAnimationFrame(resolve));
            await new Promise((resolve) => requestAnimationFrame(resolve));
          })()`,
        );
        await sleep(300);
        const { data } = await session.send("Page.captureScreenshot");
        await writeFile(
          join(shots, `${label}_${zoom}.png`),
          Buffer.from(data, "base64"),
        );
      }
    }
    session.close();
    return { label, url: base, gpu, cold, warm, ...run, ...size };
  } finally {
    await chrome.close();
  }
}

const ms = (value) => (value === null || value === undefined ? "-" : value);

function report(results) {
  const rows = [
    ["first drawing, no cache (ms)", (r) => Math.round(r.cold.drawn)],
    ["first drawing, cached (ms)", (r) => Math.round(r.warm.drawn)],
    [
      "  layout, cached (ms)",
      (r) => r.warm.timings.layout && Math.round(r.warm.timings.layout),
    ],
    [
      "  draw after layout (ms)",
      (r) => r.warm.timings.render && Math.round(r.warm.timings.render),
    ],
    ["DOM nodes of the page", (r) => r.domNodes],
    ["JS heap (MB)", (r) => r.heapMB],
    ["most marks in a frame", (r) => r.marks?.mostDrawn],
    ...["overview", "zoom", "middle", "near"].flatMap((phase) => [
      [`${phase}: frame median (ms)`, (r) => r.frames[phase].median],
      [`${phase}: frame p95 (ms)`, (r) => r.frames[phase].p95],
      [`${phase}: draw call median (ms)`, (r) => r.draws[phase]?.median],
      [`${phase}: rasterized median (ms)`, (r) => r.rasters[phase]?.median],
      [`${phase}: rasterized p95 (ms)`, (r) => r.rasters[phase]?.p95],
    ]),
    ["restyle links: apply median (ms)", (r) => r.restyle.apply.median],
    ["restyle links: frame median (ms)", (r) => r.restyle.frame.median],
    ["restyle links: frame p95 (ms)", (r) => r.restyle.frame.p95],
  ];
  const width = Math.max(...rows.map(([label]) => label.length));
  const lines = [
    `${"".padEnd(width)}  ${results.map((r) => r.label.padStart(9)).join("")}`,
    ...rows.map(
      ([label, valueOf]) =>
        `${label.padEnd(width)}  ${results
          .map((r) => String(ms(valueOf(r))).padStart(9))
          .join("")}`,
    ),
  ];
  return lines.join("\n");
}

const { values, positionals } = parseArgs({
  allowPositionals: true,
  options: {
    mode: { type: "string" },
    closed: { type: "boolean", default: false },
    json: { type: "string" },
    shots: { type: "string" },
    prepare: { type: "string" },
  },
});
if (!positionals.length) {
  console.error(
    "usage: node node_diagram_bench.mjs [LABEL=]<system page URL>... [...]",
  );
  process.exit(2);
}

const results = [];
for (const [index, page] of positionals.entries()) {
  const named = /^([\w-]+)=(.+)$/.exec(page);
  const label = named ? named[1] : `page${index + 1}`;
  process.stderr.write(`${label}...\n`);
  results.push(await measure(named ? named[2] : page, values, label));
}
const first = results[0];
console.log(
  `${results.map((r) => `${r.label}: ${r.url}`).join("\n")}\n` +
    `GPU: ${first.gpu}\nviewport ${first.viewport.join("x")}, ` +
    `${first.links} links, zoom fit ${first.zoom.fit.toFixed(3)}`,
);
console.log(report(results));
if (values.json) await writeFile(values.json, JSON.stringify(results, null, 2));
