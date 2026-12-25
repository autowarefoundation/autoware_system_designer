// ELK Canvas Module
// Shared canvas for the diagrams that lay out with ELK and draw their own SVG:
// layout metrics, viewport, text measurement and theme-derived colors.

(function () {
  const SVG_NS = "http://www.w3.org/2000/svg";
  const FIT_MARGIN = 40;
  const FIT_SCALE_CAP = 1;
  const MAX_ZOOM = 5;
  // Ratio between neighbouring steps of the modular scale of layer sizes.
  const SCALE_STEP_RATIO = 1.25;

  // Presentation an exported drawing carries on its own elements, in place of the page's stylesheets.
  const EXPORT_STYLE_PROPERTIES = [
    "display",
    "visibility",
    "opacity",
    "fill",
    "fill-opacity",
    "stroke",
    "stroke-opacity",
    "stroke-width",
    "stroke-dasharray",
    "stroke-linecap",
    "stroke-linejoin",
    "font-family",
    "font-size",
    "font-weight",
    "font-style",
    "letter-spacing",
    "text-anchor",
    "dominant-baseline",
  ];
  // Margin around an exported drawing, as a fraction of its longer side.
  const EXPORT_MARGIN_RATIO = 0.01;
  // Raster limits of an exported drawing: pixels per drawing unit, side and area in pixels.
  const EXPORT_MAX_SCALE = 4;
  const EXPORT_MAX_SIDE = 16000;
  const EXPORT_MAX_AREA = 1.2e8;

  // Trigger semantics carried by shape: the type of a process event is what
  // decides how many of its triggers have to fire before it does; a queue is
  // the slotted buffer between a filling chain and its readers.
  const TYPE_SHAPES = {
    and: "and",
    or: "or",
    periodic: "clock",
    once: "tag",
    queue: "queue",
  };

  // Laid-out graphs keyed by a digest of the layout input and the engine
  // build: held for the page, and stored across visits, up to
  // LAYOUT_CACHE_SIZE entries each, the least recently used dropped first.
  // Only a graph of LAYOUT_CACHE_MIN_ELEMENTS boxes, ports and links or more
  // is kept. Without a digest or a store the layout runs every time.
  const LAYOUT_CACHE_DB = "asd-layout-cache";
  const LAYOUT_CACHE_STORE = "layouts";
  const LAYOUT_CACHE_SIZE = 120;
  const LAYOUT_CACHE_MIN_ELEMENTS = 50;
  // Engines that lay out side by side at most, one processor left to the page.
  const LAYOUT_POOL_SIZE = 4;
  const pageLayouts = new Map();
  let layoutStore = null;

  function openLayoutStore() {
    layoutStore ||= new Promise((resolve) => {
      try {
        const request = indexedDB.open(LAYOUT_CACHE_DB, 1);
        request.onupgradeneeded = () =>
          request.result
            .createObjectStore(LAYOUT_CACHE_STORE)
            .createIndex("used", "used");
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => resolve(null);
      } catch {
        resolve(null);
      }
    });
    return layoutStore;
  }

  function storeRequest(db, mode, run) {
    return new Promise((resolve) => {
      try {
        const tx = db.transaction(LAYOUT_CACHE_STORE, mode);
        const request = run(tx.objectStore(LAYOUT_CACHE_STORE));
        tx.oncomplete = () => resolve(request?.result ?? null);
        tx.onerror = tx.onabort = () => resolve(null);
      } catch {
        resolve(null);
      }
    });
  }

  async function layoutDigest(text) {
    if (!globalThis.crypto?.subtle) return null;
    const hash = await crypto.subtle.digest(
      "SHA-256",
      new TextEncoder().encode(text),
    );
    return Array.from(new Uint8Array(hash), (b) =>
      b.toString(16).padStart(2, "0"),
    ).join("");
  }

  async function storedLayout(key) {
    const db = await openLayoutStore();
    if (!db) return null;
    const entry = await storeRequest(db, "readonly", (store) => store.get(key));
    if (entry)
      storeRequest(db, "readwrite", (store) =>
        store.put({ ...entry, used: Date.now() }, key),
      );
    return entry?.graph ?? null;
  }

  async function storeLayout(key, graph) {
    const db = await openLayoutStore();
    if (!db) return;
    await storeRequest(db, "readwrite", (store) =>
      store.put({ graph, used: Date.now() }, key),
    );
    storeRequest(db, "readonly", (store) =>
      store.index("used").getAllKeys(),
    ).then((keys) => {
      const stale = (keys || []).slice(
        0,
        Math.max(0, (keys || []).length - LAYOUT_CACHE_SIZE),
      );
      if (stale.length)
        storeRequest(db, "readwrite", (store) =>
          stale.forEach((k) => store.delete(k)),
        );
    });
  }

  const graphElements = (node) =>
    1 +
    (node.ports?.length || 0) +
    (node.edges?.length || 0) +
    (node.children || []).reduce((sum, child) => sum + graphElements(child), 0);

  // Boxes one level of a graph may hold for NETWORK_SIMPLEX node placement,
  // whose run time and call depth climb steeply with the size of the level.
  const LEVEL_PLACEMENT_LIMIT = 500;

  const busiestLevel = (node) =>
    Math.max(
      node.children?.length || 0,
      ...(node.children || []).map(busiestLevel),
    );

  // Layout engine answering a repeated input from the cache, with a copy the
  // caller owns. `spare` is the engine long layouts run on, or null, and
  // `pool` lays several graphs out side by side.
  function cachedEngine(engine, build, spare, pool) {
    const keyOf = (graph, options) =>
      graphElements(graph) < LAYOUT_CACHE_MIN_ELEMENTS
        ? null
        : layoutDigest(JSON.stringify([build, graph, options ?? null]));
    const held = async (key) =>
      pageLayouts.get(key) ?? (await storedLayout(key));
    const keep = (key, laid) => {
      pageLayouts.delete(key);
      pageLayouts.set(key, laid);
      if (pageLayouts.size > LAYOUT_CACHE_SIZE)
        pageLayouts.delete(pageLayouts.keys().next().value);
      return structuredClone(laid);
    };
    const store = (key, laid) => {
      storeLayout(key, laid);
      return keep(key, laid);
    };
    const layout = async (graph, options) => {
      const key = await keyOf(graph, options);
      if (!key) return engine.layout(graph, options);
      const laid = await held(key);
      return laid
        ? keep(key, laid)
        : store(key, await engine.layout(structuredClone(graph), options));
    };

    return {
      layout,

      // Lays out each [graph, options, fallback] of `jobs` as `layout` does,
      // the ones not held side by side. A graph the options fail on is laid
      // out with the `fallback` options, when given.
      async layoutEach(jobs) {
        const keys = await Promise.all(
          jobs.map(([graph, options]) => keyOf(graph, options)),
        );
        const found = await Promise.all(keys.map((key) => key && held(key)));
        const missing = jobs.flatMap((job, index) =>
          found[index] ? [] : [index],
        );
        const laid = await pool.each(
          missing.map((index) => [
            structuredClone(jobs[index][0]),
            jobs[index][1],
            jobs[index][2],
          ]),
        );
        missing.forEach((index, at) => {
          found[index] = laid[at];
          if (keys[index]) storeLayout(keys[index], laid[at]);
        });
        return found.map((graph, index) =>
          keys[index] ? keep(keys[index], graph) : graph,
        );
      },

      // Lays out as `layout` does, for a layout that may take long. One that
      // is not held runs on the spare engine and ends unfinished when `signal`
      // aborts, rejecting with the signal's reason. `draftOptions` lay the
      // same graph out meanwhile, and `onDraft` gets that layout if it is the
      // first done.
      async layoutLong(graph, options, { signal, draftOptions, onDraft } = {}) {
        if (!spare) return layout(graph, options);
        const key = await keyOf(graph, options);
        const laid = key && (await held(key));
        if (laid) return keep(key, laid);
        signal?.throwIfAborted();

        let settled = false;
        const final = spare
          .layout(structuredClone(graph), options, signal)
          .finally(() => {
            settled = true;
          });
        if (onDraft)
          layout(graph, draftOptions)
            .then((drafted) => {
              if (!settled && !signal?.aborted) onDraft(drafted);
            })
            .catch(() => {});
        const result = await final;
        return key ? store(key, result) : result;
      },
    };
  }

  // Time a layout worker has for its script to load and for its first layout
  // to be answered before the layout falls back to the page thread.
  const WORKER_PROBE_MS = 10000;
  let sharedEngine = null;
  let workerScript = null;

  // Object URL of the verified worker script; null when it is unavailable.
  function workerScriptUrl() {
    workerScript ||= fetch(DiagramBase.CDN.elkWorker, {
      integrity: DiagramBase.CDN.elkWorkerIntegrity,
      signal: AbortSignal.timeout(WORKER_PROBE_MS),
    })
      .then(async (response) =>
        response.ok
          ? URL.createObjectURL(
              new Blob([await response.text()], { type: "text/javascript" }),
            )
          : null,
      )
      .catch(() => null);
    return workerScript;
  }

  // Engine laying out on a worker thread of its own, so the page stays live
  // through a long layout; null when the worker script or the worker is
  // unavailable.
  async function workerEngine(Elk) {
    let engine = null;
    let timer;
    try {
      const url = await workerScriptUrl();
      if (!url) return null;
      let unanswer;
      const unanswered = new Promise((resolve) => {
        unanswer = () => resolve(false);
      });
      timer = setTimeout(unanswer, WORKER_PROBE_MS);
      engine = new Elk({
        workerFactory: () => {
          const worker = new Worker(url);
          worker.addEventListener("error", unanswer);
          return worker;
        },
      });
      const answered = await Promise.race([
        engine.layout({ id: "probe", children: [] }).then(() => true),
        unanswered,
      ]);
      if (answered) return engine;
    } catch {
      // Falls through to the page-thread engine.
    } finally {
      clearTimeout(timer);
    }
    engine?.terminateWorker?.();
    return null;
  }

  // Engine on a worker of its own for layouts that may be dropped. A layout
  // whose `signal` aborts rejects with the signal's reason and its worker ends
  // with it; a new worker takes the layouts still wanted. Without a worker the
  // layouts run on `fallback` to their end.
  function droppableEngine(Elk, fallback) {
    let worker = null;
    const jobs = new Set();

    const start = (job) => {
      const on = (worker ||= workerEngine(Elk));
      on.then((engine) =>
        on === worker && jobs.has(job)
          ? (engine || fallback).layout(job.graph, job.options)
          : new Promise(() => {}),
      ).then(job.resolve, job.reject);
    };
    const drop = (job) => {
      if (!jobs.delete(job)) return;
      job.reject(job.signal.reason);
      const ended = worker;
      worker = null;
      ended?.then((engine) => engine?.terminateWorker());
      jobs.forEach(start);
    };

    return {
      layout(graph, options, signal) {
        let job;
        const onAbort = () => drop(job);
        return new Promise((resolve, reject) => {
          job = { graph, options, signal, resolve, reject };
          jobs.add(job);
          signal?.addEventListener("abort", onAbort, { once: true });
          start(job);
        }).finally(() => {
          jobs.delete(job);
          signal?.removeEventListener("abort", onAbort);
        });
      },
    };
  }

  // Engines laying graphs out side by side: `first`, and with `workers` more
  // on workers of their own, started when a graph would wait, up to the
  // processors the page leaves free. A worker that does not start leaves its
  // graphs to `first`.
  function enginePool(Elk, first, workers) {
    const engines = [Promise.resolve(first)];
    const size = workers
      ? Math.max(
          1,
          Math.min(LAYOUT_POOL_SIZE, (navigator.hardwareConcurrency || 2) - 1),
        )
      : 1;
    return {
      // Layouts of the [graph, options, fallback] of `jobs`, in their order.
      async each(jobs) {
        const results = new Array(jobs.length);
        let next = 0;
        const lane = async (ready) => {
          const engine = (await ready) || first;
          while (next < jobs.length) {
            const index = next;
            next += 1;
            const [graph, options, fallback] = jobs[index];
            results[index] = fallback
              ? await engine
                  .layout(structuredClone(graph), options)
                  .catch(() => engine.layout(graph, fallback))
              : await engine.layout(graph, options);
          }
        };
        const lanes = Math.min(size, jobs.length);
        while (engines.length < lanes) engines.push(workerEngine(Elk));
        await Promise.all(engines.slice(0, lanes).map(lane));
        return results;
      },
    };
  }

  // One engine for every diagram of the page. Long layouts get a worker of
  // their own, and graphs laid out side by side workers of theirs, only next
  // to a worker engine.
  function layoutEngine(Elk) {
    sharedEngine ||= workerEngine(Elk)
      .then((engine) => {
        const first = engine || new Elk();
        return cachedEngine(
          first,
          DiagramBase.CDN.elk,
          engine && droppableEngine(Elk, engine),
          enginePool(Elk, first, !!engine),
        );
      })
      .catch((error) => {
        sharedEngine = null;
        throw error;
      });
    return sharedEngine;
  }

  class ElkCanvas extends DiagramBase {
    static SVG_NS = SVG_NS;
    static TYPE_SHAPES = TYPE_SHAPES;

    // Whether every level of `graph` is within what NETWORK_SIMPLEX node
    // placement takes.
    static fitsCompactPlacement(graph) {
      return busiestLevel(graph) <= LEVEL_PLACEMENT_LIMIT;
    }

    // Count of the boxes, ports and links of `graph`.
    static graphElements(graph) {
      return graphElements(graph);
    }

    constructor(container, options = {}) {
      super(container, options);

      this.elk = null;
      // Highest scale step drawn.
      this.maxStep = 0;
      this.zoomLayer = null;
      this.currentSvgRoot = null;
      this.graphBBox = null;
      this.transform = { x: 0, y: 0, k: 1 };
      this.isDragging = false;
      this.hasDragged = false;
      this.dragStartRaw = null;
      this.startPoint = { x: 0, y: 0 };
      this.colorPresets = null;
      this.styleDefaults = null;
    }

    // ── Layout engine ───────────────────────────────────────────────────────────

    async initElk() {
      await DiagramBase.ensureLibrary("ELK", DiagramBase.CDN.elk);
      if (typeof ELK === "undefined") {
        throw new Error("ELK library failed to load");
      }

      // The bundle exposes the constructor directly or under a module wrapper.
      const elkConstructor =
        typeof ELK === "function" ? ELK : ELK.default || ELK.ELK || ELK.Elk;
      if (typeof elkConstructor !== "function") {
        throw new Error("ELK library loaded but constructor not found");
      }

      try {
        this.elk = await layoutEngine(elkConstructor);
      } catch (e) {
        throw new Error("Failed to create ELK instance: " + e.message);
      }
      return this.elk;
    }

    // ── Styling / metrics ───────────────────────────────────────────────────────

    // Sizes sit on a modular scale: a step multiplies every metric by one ratio.
    getLayerScale(step) {
      return Math.pow(SCALE_STEP_RATIO, step);
    }

    // Step of the modular scale nearest to `scale`.
    scaleStepOf(scale) {
      return Math.round(Math.log(scale) / Math.log(SCALE_STEP_RATIO));
    }

    getLayerStyle(step) {
      const s = this.getLayerScale(step);
      return {
        nodeWidth: Math.round(120 * s),
        nodeBaseH: Math.round(44 * s),
        portSize: Math.round(5 * s),
        portSpacing: Math.round(2.5 * s),
        nodeSpacing: Math.round(5 * s),
        edgeNodeSpacing: Math.round(1 * s),
        edgeNodeBetweenLayers: Math.round(1 * s),
        edgeEdgeSpacing: Math.round(1 * s),
        edgeEdgeBetweenLayers: Math.round(1 * s),
        elkPadding: Math.round(20 * s),
        fontSize: Math.round(8 * s),
        nsSize: Math.round(5 * s),
        cornerR: Math.max(1, Math.round(2 * s)),
        borderW: (1.5 * s).toFixed(1),
        edgeW: (0.3 * s).toFixed(1),
        portLabelFontSz: Math.round(5 * s),
        portLabelOffset: Math.round(3 * s),
        badgeH: Math.round(8 * s),
        badgePad: Math.round(3 * s),
        badgeCharW: Math.round(3 * s),
        badgeFontSz: Math.round(4 * s),
        arrowW: (2 * s).toFixed(1),
        arrowH: (1.4 * s).toFixed(1),
      };
    }

    _computeThemeStyles() {
      const newFontFamily =
        getComputedStyle(this.container).fontFamily || "sans-serif";
      if (newFontFamily !== this._measureFontFamily) {
        this._measureFontFamily = newFontFamily;
        this._textMeasureCache?.clear();
      }

      const cs = getComputedStyle(document.documentElement);

      this.colorPresets = {
        default: {
          name: "default",
          edge: cs.getPropertyValue("--highlight").trim() || "#0d6efd",
          port: cs.getPropertyValue("--highlight").trim() || "#0d6efd",
        },
        red: { name: "red", edge: "#dc3545", port: "#dc3545" },
        green: { name: "green", edge: "#28a745", port: "#28a745" },
        orange: { name: "orange", edge: "#fd7e14", port: "#fd7e14" },
        purple: { name: "purple", edge: "#6f42c1", port: "#6f42c1" },
        teal: { name: "teal", edge: "#20c997", port: "#20c997" },
      };

      this.styleDefaults = {
        dark: {
          bg: cs.getPropertyValue("--bg-secondary").trim() || "#2d2d2d",
          nodeBg: cs.getPropertyValue("--bg-secondary").trim() || "#2d2d2d",
          stroke: cs.getPropertyValue("--text-muted").trim() || "#666",
          text: cs.getPropertyValue("--text-primary").trim() || "#e9ecef",
          rootBg: "#1e1e1e",
        },
        light: {
          bg: cs.getPropertyValue("--bg-secondary").trim() || "#ffffff",
          nodeBg: cs.getPropertyValue("--bg-secondary").trim() || "#ffffff",
          stroke: "#333",
          text: cs.getPropertyValue("--text-primary").trim() || "#333",
          rootBg: "#f5f5f5",
        },
      };
    }

    themed(visGuide, key, fallback) {
      const guide = visGuide || {};
      if (this.isDarkMode()) {
        return guide[`dark_${key}`] || guide[key] || fallback;
      }
      return guide[key] || fallback;
    }

    // ── Canvas ──────────────────────────────────────────────────────────────────

    // svgRoot > defs + g#zoom-layer; the zoom layer carries the whole drawing and
    // is the only element the viewport transform touches.
    createCanvas() {
      this.container.innerHTML = "";

      const svgRoot = document.createElementNS(SVG_NS, "svg");
      svgRoot.setAttribute("width", "100%");
      svgRoot.setAttribute("height", "100%");
      svgRoot.style.width = "100%";
      svgRoot.style.height = "100%";
      svgRoot.style.cursor = "grab";

      const layer = document.createElementNS(SVG_NS, "g");
      layer.id = "zoom-layer";
      svgRoot.appendChild(layer);
      this.container.appendChild(svgRoot);

      this.setupZoomPan(svgRoot, layer);
      this.updateTransform(layer);
      this._computeThemeStyles();

      const cs = getComputedStyle(document.documentElement);
      const arrowColor = this.isDarkMode()
        ? cs.getPropertyValue("--text-muted").trim() || "#6c757d"
        : cs.getPropertyValue("--border-hover").trim() || "#adb5bd";
      svgRoot.insertBefore(this._buildArrowDefs(arrowColor), layer);

      this.currentSvgRoot = svgRoot;
      return { svgRoot, layer };
    }

    // Ids of drawn elements come from the exported data, so they are resolved
    // inside this canvas.
    elementById(id) {
      return id && this.currentSvgRoot
        ? this.currentSvgRoot.querySelector(`#${CSS.escape(id)}`)
        : null;
    }

    _buildArrowDefs(arrowColor) {
      const defs = document.createElementNS(SVG_NS, "defs");
      const maxStep = this.maxStep || 0;

      const markup = Array.from({ length: maxStep + 1 }, (_, d) => {
        const { arrowW: mw, arrowH: mh } = this.getLayerStyle(d);
        const rx = mw;
        const ry = +(mh / 2).toFixed(2);
        const coloredMarkers = Object.keys(this.colorPresets)
          .map(
            (preset) =>
              `<marker id="arrowhead-highlighted-${preset}-step-${d}" markerWidth="${mw}" markerHeight="${mh}" refX="${rx}" refY="${ry}" orient="auto" markerUnits="userSpaceOnUse">` +
              `<polygon points="0 0, ${mw} ${ry}, 0 ${mh}" fill="${this.colorPresets[preset].edge}" /></marker>`,
          )
          .join("");
        return (
          `<marker id="arrowhead-step-${d}" markerWidth="${mw}" markerHeight="${mh}" refX="${rx}" refY="${ry}" orient="auto" markerUnits="userSpaceOnUse">` +
          `<polygon points="0 0, ${mw} ${ry}, 0 ${mh}" fill="${arrowColor}" /></marker>` +
          coloredMarkers
        );
      }).join("");

      // Scaled by the line width, which the topic star keeps constant on screen.
      const globalMarkers = Object.keys(this.colorPresets)
        .map(
          (preset) =>
            `<marker id="arrowhead-global-${preset}" markerWidth="4" markerHeight="3" refX="4" refY="1.5" orient="auto" markerUnits="strokeWidth">` +
            `<polygon points="0 0, 4 1.5, 0 3" fill="${this.colorPresets[preset].edge}" /></marker>`,
        )
        .join("");

      defs.innerHTML = markup + globalMarkers;
      return defs;
    }

    // ── Event glyphs ────────────────────────────────────────────────────────────

    // Port events are the boundary of a node: the chevron points the way the
    // message travels, so an input and an output read the same on either side.
    buildPortGlyph(kind, w, h) {
      const glyph = document.createElementNS(SVG_NS, "polygon");
      glyph.setAttribute("points", `0,0 ${w},${h / 2} 0,${h}`);
      glyph.classList.add("logic-event", `logic-event-${kind}`);
      return glyph;
    }

    // Process-event outlines: `and` closes on a single arc, `or` on a concave
    // back, a clock is a pill, `once` a tag and a queue a box cut into slots;
    // every other type is a plain box.
    buildTypeShape(type, w, h, style) {
      const shape = TYPE_SHAPES[type];
      if (shape === "queue") {
        const path = document.createElementNS(SVG_NS, "path");
        path.setAttribute(
          "d",
          `M0,0 H${w} V${h} H0 Z M${w / 3},0 V${h} M${(2 * w) / 3},0 V${h}`,
        );
        return path;
      }
      if (shape === "and") {
        const path = document.createElementNS(SVG_NS, "path");
        path.setAttribute(
          "d",
          `M0,0 L${w * 0.55},0 C${w},0 ${w},${h} ${w * 0.55},${h} L0,${h} Z`,
        );
        return path;
      }
      if (shape === "or") {
        const path = document.createElementNS(SVG_NS, "path");
        path.setAttribute(
          "d",
          `M0,0 C${w * 0.3},${h * 0.3} ${w * 0.3},${h * 0.7} 0,${h} ` +
            `C${w * 0.55},${h} ${w * 0.85},${h * 0.8} ${w},${h / 2} ` +
            `C${w * 0.85},${h * 0.2} ${w * 0.55},0 0,0 Z`,
        );
        return path;
      }
      if (shape === "tag") {
        const path = document.createElementNS(SVG_NS, "path");
        path.setAttribute(
          "d",
          `M0,0 L${w - h * 0.45},0 L${w},${h / 2} L${w - h * 0.45},${h} L0,${h} Z`,
        );
        return path;
      }
      const rect = document.createElementNS(SVG_NS, "rect");
      rect.setAttribute("width", w);
      rect.setAttribute("height", h);
      rect.setAttribute("rx", shape === "clock" ? h / 2 : style.cornerR);
      return rect;
    }

    // ── Text utilities ──────────────────────────────────────────────────────────

    measureTextWidth(text, fontSize) {
      if (!this._measureCtx) {
        this._measureCtx = document.createElement("canvas").getContext("2d");
        this._textMeasureCache = new Map();
        this._measureFontFamily = null;
      }
      if (!this._measureFontFamily) {
        this._measureFontFamily =
          getComputedStyle(this.container).fontFamily || "sans-serif";
      }
      const key = `${fontSize}|${text}`;
      if (this._textMeasureCache.has(key))
        return this._textMeasureCache.get(key);
      const font = `${fontSize}px ${this._measureFontFamily}`;
      if (this._measureCtx.font !== font) this._measureCtx.font = font;
      const width = this._measureCtx.measureText(text).width;
      this._textMeasureCache.set(key, width);
      return width;
    }

    _truncateSVGText(textEl, text, maxWidth, fontSize) {
      textEl.textContent = this.truncatedText(text, maxWidth, fontSize);
    }

    // `text` cut to `maxWidth` at `fontSize`, an ellipsis standing for the cut.
    truncatedText(text, maxWidth, fontSize) {
      if (this.measureTextWidth(text, fontSize) <= maxWidth) return text;
      let lo = 0,
        hi = text.length - 1;
      while (lo < hi) {
        const mid = Math.ceil((lo + hi) / 2);
        if (
          this.measureTextWidth(text.slice(0, mid) + "…", fontSize) <= maxWidth
        ) {
          lo = mid;
        } else {
          hi = mid - 1;
        }
      }
      return lo > 0 ? text.slice(0, lo) + "…" : "…";
    }

    // ── Image export ────────────────────────────────────────────────────────────

    // First opaque background behind the canvas.
    _canvasBackground() {
      for (let node = this.container; node; node = node.parentElement) {
        const color = getComputedStyle(node).backgroundColor;
        if (color && color !== "transparent" && !/, 0\)$/.test(color))
          return color;
      }
      return this.isDarkMode() ? "#000" : "#fff";
    }

    // Copy of the drawn `element` whose elements carry their presentation.
    styledCopy(element) {
      const copy = element.cloneNode(true);
      const sources = [element, ...element.querySelectorAll("*")];
      [copy, ...copy.querySelectorAll("*")].forEach((target, i) => {
        const computed = getComputedStyle(sources[i]);
        EXPORT_STYLE_PROPERTIES.forEach((name) => {
          const value = computed.getPropertyValue(name);
          if (value) target.style.setProperty(name, value);
        });
      });
      return copy;
    }

    // The whole drawing as a standalone SVG document in drawing units, whatever
    // the viewport shows; null before the first render.
    exportSvg() {
      const root = this.currentSvgRoot;
      const layer = this.zoomLayer;
      if (!root || !layer) return null;
      const bbox = layer.getBBox();
      if (!bbox.width || !bbox.height) return null;

      const copy = this.styledCopy(root);

      const margin = Math.max(bbox.width, bbox.height) * EXPORT_MARGIN_RATIO;
      const x = bbox.x - margin;
      const y = bbox.y - margin;
      const width = bbox.width + margin * 2;
      const height = bbox.height + margin * 2;
      copy.querySelector("#zoom-layer").removeAttribute("transform");
      copy.setAttribute("xmlns", SVG_NS);
      copy.setAttribute("viewBox", `${x} ${y} ${width} ${height}`);
      copy.setAttribute("width", width);
      copy.setAttribute("height", height);
      copy.removeAttribute("style");

      const background = document.createElementNS(SVG_NS, "rect");
      background.setAttribute("x", x);
      background.setAttribute("y", y);
      background.setAttribute("width", width);
      background.setAttribute("height", height);
      background.setAttribute("fill", this._canvasBackground());
      copy.insertBefore(background, copy.firstChild);

      return {
        text: new XMLSerializer().serializeToString(copy),
        width,
        height,
      };
    }

    // The whole drawing as an image blob, "svg" or "png"; the raster takes the
    // largest scale within the export limits.
    async exportImage(format) {
      const drawing = this.exportSvg();
      if (!drawing) throw new Error("no drawing to export");
      const svgBlob = new Blob([drawing.text], {
        type: "image/svg+xml;charset=utf-8",
      });
      if (format === "svg") return svgBlob;

      const scale = Math.min(
        EXPORT_MAX_SCALE,
        EXPORT_MAX_SIDE / Math.max(drawing.width, drawing.height),
        Math.sqrt(EXPORT_MAX_AREA / (drawing.width * drawing.height)),
      );
      const url = URL.createObjectURL(svgBlob);
      try {
        const image = new Image();
        image.src = url;
        await image.decode();
        const canvas = document.createElement("canvas");
        canvas.width = Math.max(1, Math.round(drawing.width * scale));
        canvas.height = Math.max(1, Math.round(drawing.height * scale));
        canvas
          .getContext("2d")
          .drawImage(image, 0, 0, canvas.width, canvas.height);
        const blob = await new Promise((resolve) =>
          canvas.toBlob(resolve, "image/png"),
        );
        if (!blob) throw new Error("the drawing is too large to rasterize");
        return blob;
      } finally {
        URL.revokeObjectURL(url);
      }
    }

    // ── Viewport / navigation ───────────────────────────────────────────────────

    setupZoomPan(svgRoot, svg) {
      this.releaseDragHandlers();
      this.zoomLayer = svg;

      svgRoot.addEventListener("wheel", (e) => this.onWheel(e, svgRoot));

      svgRoot.addEventListener("mousedown", (e) => {
        this.isDragging = true;
        this.hasDragged = false;
        this.dragStartRaw = { x: e.clientX, y: e.clientY };
        svgRoot.style.cursor = "grabbing";
        this.startPoint = {
          x: e.clientX - this.transform.x,
          y: e.clientY - this.transform.y,
        };
      });

      this._mouseMoveHandler = (e) => {
        if (!this.isDragging) return;
        e.preventDefault();
        const dx = e.clientX - this.dragStartRaw.x;
        const dy = e.clientY - this.dragStartRaw.y;
        if (dx * dx + dy * dy > 25) this.hasDragged = true;
        this.transform.x = e.clientX - this.startPoint.x;
        this.transform.y = e.clientY - this.startPoint.y;
        this.updateTransform(svg);
      };
      window.addEventListener("mousemove", this._mouseMoveHandler);

      this._mouseUpHandler = () => {
        this.isDragging = false;
        svgRoot.style.cursor = "grab";
      };
      window.addEventListener("mouseup", this._mouseUpHandler);
    }

    releaseDragHandlers() {
      if (this._mouseMoveHandler) {
        window.removeEventListener("mousemove", this._mouseMoveHandler);
        this._mouseMoveHandler = null;
      }
      if (this._mouseUpHandler) {
        window.removeEventListener("mouseup", this._mouseUpHandler);
        this._mouseUpHandler = null;
      }
    }

    destroy() {
      this.releaseDragHandlers();
      super.destroy();
    }

    // The wheel gesture: a uniform zoom anchored on the pointer, so the drawing
    // under it stays under it. Diagrams with another navigation override this.
    onWheel(e, svgRoot) {
      e.preventDefault();
      const zoomIntensity = 0.1;
      const delta = e.deltaY > 0 ? -zoomIntensity : zoomIntensity;
      const rect = svgRoot.getBoundingClientRect();
      this.zoomAt(1 + delta, e.clientX - rect.left, e.clientY - rect.top);
    }

    // Zooms by `factor` within the zoom limits, the viewport point
    // (anchorX, anchorY) staying on the same spot of the drawing.
    zoomAt(factor, anchorX, anchorY) {
      const oldScale = this.transform.k;
      const newScale = Math.min(
        Math.max(oldScale * factor, this.getMinZoom()),
        MAX_ZOOM,
      );
      const scaleRatio = newScale / oldScale;
      this.transform.x = anchorX - (anchorX - this.transform.x) * scaleRatio;
      this.transform.y = anchorY - (anchorY - this.transform.y) * scaleRatio;
      this.transform.k = newScale;
      this.updateTransform();
    }

    updateTransform(svg) {
      const layer = svg || this.zoomLayer;
      if (!layer) return;
      layer.setAttribute(
        "transform",
        `translate(${this.transform.x},${this.transform.y}) scale(${this.transform.k})`,
      );
      this.onTransform();
    }

    // Hook for overlays drawn in screen-constant units.
    onTransform() {}

    fitToScreen() {
      const svg = this.zoomLayer || this.container.querySelector("#zoom-layer");
      if (!svg) return;

      const bbox = svg.getBBox();
      if (bbox.width === 0 || bbox.height === 0) return;

      this.graphBBox = bbox;
      const containerRect = this.container.getBoundingClientRect();
      this.transform.k = this.getMinZoom();
      this.transform.x =
        (containerRect.width - bbox.width * this.transform.k) / 2 -
        bbox.x * this.transform.k;
      this.transform.y =
        (containerRect.height - bbox.height * this.transform.k) / 2 -
        bbox.y * this.transform.k;
      this.updateTransform(svg);
    }

    // Zoom-out floor: the scale that fits the whole graph in the viewport, so the
    // initial view is also the widest one. Derived from the live container size,
    // so it follows window resizes; the graph bbox is fixed by the layout.
    getMinZoom() {
      const bbox = this.graphBBox;
      if (!bbox?.width || !bbox?.height) return FIT_SCALE_CAP;
      const rect = this.container.getBoundingClientRect();
      const fit = Math.min(
        (rect.width - FIT_MARGIN) / bbox.width,
        (rect.height - FIT_MARGIN) / bbox.height,
      );
      return Math.min(fit, FIT_SCALE_CAP);
    }
  }

  window.ElkCanvas = ElkCanvas;
})();
