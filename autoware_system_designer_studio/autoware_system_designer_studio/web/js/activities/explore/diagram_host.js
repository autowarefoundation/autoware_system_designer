// Explore: canvas hosting one diagram module at a time for the selected
// diagram and mode. The module reports the selected element through
// `inspector.show`, and a reload clears it through `inspector.reset`. A
// selected node or module is also recorded in the store under `entity`, a
// selected port's topic under `topic`, and
// `focus` selects the entity drawn with an id; `clearSelection`
// drops the module's selection and empties the inspector. A module that draws
// the hierarchy cut at a level is handed the level of each component from the
// store's `depth`, and the unlinked direct nodes to leave out. The label of
// the mode's window not yet recorded, set on the host, reaches the module
// shown, now and after each load; so does a measurement reload. A module
// that draws link loads is fed the bit rates of the mode's system
// measurement while `setLinkLoads` has them on, and one that marks the links on
// agnocast its link transports while `setLinkTransports` has them on; the
// structure it draws stays as exported. A module that filters fades what
// the text of `setFilter` does not match and reports what it keeps through
// `onFilter`; one that shows the flow of the selected links follows
// `setLinkFlow`.
// `saveImage` downloads the drawing of a module that exports one, and
// `onLoad` reports each finished load.
(function () {
  const SD = window.SD;
  const { element, loadingOverlay } = SD.widgets;
  const explore = (SD.activities.explore ||= {});

  // Highlight state a module may leave on nodes outside its own container.
  const HIGHLIGHT_CLASSES = ["highlighted", "port-highlighted"];

  function clearStaleHighlights() {
    HIGHLIGHT_CLASSES.forEach((className) => {
      document
        .querySelectorAll(`.${className}`)
        .forEach((node) => node.classList.remove(className));
    });
  }

  // Nodes and modules are the elements shared with the other activities.
  function isEntity(data) {
    return (
      (data?.entity_type === "node" || data?.entity_type === "module") &&
      typeof data.path === "string"
    );
  }

  // Topic name of a selected port, "" for any other element.
  function topicOf(data, type) {
    if (type !== "Port") return "";
    return data?.topic || "";
  }

  // Node path -> peripherals it is a gateway of, in the mode's structure.
  function gatewayIndex(structure) {
    const index = new Map();
    (structure?.peripherals || []).forEach((peripheral) => {
      (peripheral?.nodes || []).forEach((path) => {
        if (!index.has(path)) index.set(path, []);
        index.get(path).push(peripheral.name);
      });
    });
    return index;
  }

  // `openPeripheral(name)` shows a peripheral in the E/E view; `controls` is
  // the side-panel element a module puts its controls in.
  function diagramHost(
    main,
    inspector,
    config,
    store,
    openPeripheral,
    controls,
  ) {
    const container = element("div", "diagram-container");
    const loading = loadingOverlay("Loading...");
    main.classList.add("canvas-view");
    main.append(container, loading);
    let module = null;
    // Label of the mode's window not yet recorded, as last set; handed to every module loaded.
    let measuring = null;
    const loadListeners = [];
    let gateways = new Map();
    // Whether link loads are drawn.
    let loadsOn = false;
    let transportsOn = false;
    const linkLoadListeners = [];
    // Whether the selected links show their flow, the text of the filter, and
    // what the module shown keeps with it.
    let flowOn = false;
    let filterText = "";
    let filterMatches = null;
    const filterListeners = [];
    function reportFilter(matches) {
      filterMatches = matches;
      filterListeners.forEach((listener) => listener(matches));
    }

    function showLoading(text) {
      loading.hidden = !text;
      loading.querySelector(".diagram-loading-text").textContent = text || "";
    }

    // Settles once the overlay is painted, so a layout that holds the main
    // thread starts behind it; a hidden page settles by the timeout.
    const painted = () =>
      new Promise((resolve) => {
        requestAnimationFrame(() => setTimeout(resolve, 0));
        setTimeout(resolve, 100);
      });

    // Latest load; an earlier one leaves the overlay to it.
    let loadCount = 0;

    async function load() {
      const loadId = ++loadCount;
      const diagram = config.diagrams.find(
        (d) => d.type === store.get("diagram"),
      );
      const mode = store.get("mode");
      module?.destroy();
      module = null;
      reportFilter(null);
      // A module renders asynchronously, so each one gets its own canvas: the
      // switch detaches the previous canvas and a late render lands off-page.
      const canvas = element("div", "diagram-canvas");
      container.replaceChildren(canvas);
      clearStaleHighlights();
      inspector.reset();
      showLoading(`Loading ${diagram.label.toLowerCase()}...`);
      try {
        await painted();
        const structure = await SD.NamespaceTree.loadStructure(
          config.dataBase,
          mode,
        );
        gateways = gatewayIndex(structure);
        const { parseDepths, levelOf, defaultLevel, parseUnits, hiddenNodes } =
          explore.depthSelector;
        const depths = parseDepths(store.get("depth"));
        const shownUnits = parseUnits(store.get("unlinked"));
        await DiagramBase.loadScript(diagram.script);
        const ModuleClass = SD.diagrams.get(diagram.type);
        if (!ModuleClass)
          throw new Error(
            `Module class not found for diagram type: ${diagram.type}`,
          );
        module = new ModuleClass(canvas, {
          mode,
          deployment: config.deploymentName,
          dataBase: config.dataBase,
          latencyModes: config.latencyModes,
          subsystem: config.subsystem,
          // A system shows one of the components it declares as subsystems.
          componentSubsystems:
            config.kind === "subsystem"
              ? null
              : config.componentSubsystems?.[mode] || [],
          component: store.get("subsystem"),
          componentDepth: (component) =>
            levelOf(depths, component, defaultLevel(config)),
          hiddenIds: new Set(
            hiddenNodes(structure, shownUnits).map((node) =>
              String(node.unique_id),
            ),
          ),
          onInfoUpdate(data, type, entity) {
            const peripherals =
              (entity?.entity_type === "node" && gateways.get(entity.path)) ||
              [];
            inspector.show(data, type, peripherals);
            store.set("topic", topicOf(data, type));
            if (isEntity(entity))
              store.set("entity", SD.NamespaceTree.entityKey(entity));
            // A gateway node focuses its peripheral, which the E/E view keeps.
            if (peripherals.length) store.set("peripheral", peripherals[0]);
          },
          onOpenPeripheral: openPeripheral,
          // The store takes the depth limit the diagram asks for a component.
          onComponentDepth(component, level) {
            const next = parseDepths(store.get("depth"));
            next.set(component.name, level);
            store.set(
              "depth",
              explore.depthSelector.formatDepths(next, defaultLevel(config)),
            );
          },
          onFilter: (matches) => current === module && reportFilter(matches),
          controlsSlot: controls,
        });
        const current = module;
        current.setFlow?.(flowOn);
        current.setFilter?.(filterText);
        // Module on the canvas, for tooling.
        SD.diagrams.shown = current;
        applyMeasuring(current);
        // The overlay stays until the first layout is drawn.
        await current.ready;
        feedLoads().catch((error) => console.warn("link loads:", error));
      } catch (error) {
        console.error("Error loading diagram:", error);
        // A module that did not draw is dropped: the next change loads anew.
        if (loadId === loadCount) {
          module?.destroy();
          module = null;
        }
        container.replaceChildren(
          element(
            "div",
            "diagram-error",
            `Error loading diagram: ${error.message || "Unknown error occurred"}`,
          ),
        );
      } finally {
        if (loadId === loadCount) showLoading("");
      }
      loadListeners.forEach((listener) => listener());
    }

    // Draws the depths and the unlinked nodes of the store on the module
    // shown, in place. False when a later redraw took over or the drawing
    // failed, null when no module shown redraws in place: the caller loads.
    async function redraw() {
      const current = module;
      if (typeof current?.redraw !== "function") return null;
      const loadId = ++loadCount;
      showLoading("Updating...");
      try {
        await painted();
        const structure = await SD.NamespaceTree.loadStructure(
          config.dataBase,
          store.get("mode"),
        );
        const { parseDepths, levelOf, defaultLevel, parseUnits, hiddenNodes } =
          explore.depthSelector;
        const depths = parseDepths(store.get("depth"));
        return await current.redraw({
          componentDepth: (component) =>
            levelOf(depths, component, defaultLevel(config)),
          hiddenIds: new Set(
            hiddenNodes(structure, parseUnits(store.get("unlinked"))).map(
              (node) => String(node.unique_id),
            ),
          ),
        });
      } finally {
        if (loadId === loadCount) showLoading("");
      }
    }

    function canSaveImage() {
      return typeof module?.exportImage === "function";
    }

    // Downloads the whole drawing as `format`, named after the system, mode and diagram.
    async function saveImage(format) {
      if (!canSaveImage()) return;
      const target = module;
      await target.ready;
      const blob = await target.exportImage(format);
      const link = element("a");
      link.href = URL.createObjectURL(blob);
      link.download = `${[
        config.deploymentName,
        store.get("mode"),
        store.get("diagram"),
      ]
        .filter(Boolean)
        .join("_")}.${format}`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 0);
    }

    async function focus(id) {
      const current = module;
      if (typeof current?.focusEntity !== "function") return;
      await current.ready;
      if (current === module) current.focusEntity(id);
    }

    function clearSelection() {
      if (typeof module?.clearSelection === "function") module.clearSelection();
      inspector.reset();
    }

    function updateTheme() {
      if (typeof module?.updateTheme === "function") module.updateTheme();
    }

    // Hands the measuring label to `target` once it has drawn, if it shows one.
    async function applyMeasuring(target) {
      if (typeof target?.setMeasuring !== "function") return;
      await target.ready;
      if (target === module) target.setMeasuring(measuring);
    }

    function setMeasuring(label) {
      if (label === measuring) return;
      measuring = label;
      applyMeasuring(module).catch((error) =>
        console.warn("measuring:", error),
      );
    }

    // Reloads the mode's measurement on a module that shows one.
    async function reloadMeasurement() {
      const target = module;
      await feedLoads(true);
      if (typeof target?.reloadMeasurement !== "function") return;
      await target.ready;
      if (target === module) await target.reloadMeasurement();
    }

    // Hands the shown module the bit rates of the mode's system measurement,
    // or none while loads are off, and its link transports the same way, and
    // reports whether the module draws loads, whether the measurement holds
    // sizes, the links drawn and rated, and whether it holds links on agnocast;
    // `fresh` reads past the measurement held. A measurement that does not
    // load counts as none: the diagram is drawn from the structure alone.
    async function feedLoads(fresh = false) {
      const target = module;
      const supported = typeof target?.setLinkLoads === "function";
      const mode = store.get("mode");
      let measurement = null;
      if (supported && config.latencyModes.includes(mode)) {
        try {
          measurement = await window.LatencySource.loadBundled(
            mode,
            config.dataBase,
            { fresh },
          );
        } catch (error) {
          console.warn("link loads:", error);
        }
        if (target !== module) return;
      }
      const measured = !!measurement?.sizes.size;
      const rated = measured && loadsOn;
      const count = supported
        ? target.setLinkLoads(
            rated ? SD.linkLoad.outputBitrates(measurement) : null,
            rated ? SD.linkLoad.outputPeaks(measurement) : null,
          )
        : { drawn: 0, rated: 0 };
      const transports = measurement?.transports || [];
      const agnocast =
        typeof target?.setLinkTransports === "function" &&
        SD.linkTransport.hasAgnocast(transports);
      target?.setLinkTransports?.(
        agnocast && transportsOn ? SD.linkTransport.byTopic(transports) : null,
      );
      const flow = typeof target?.setFlow === "function";
      linkLoadListeners.forEach((listener) =>
        listener({ supported, measured, agnocast, flow, ...count }),
      );
    }

    // The diagrams fade what the shown debug level does not run, whether the
    // mode was built at it or a launch lowers it.
    function applyDebugLevel() {
      const level = SD.debugLevel?.effective();
      ["off", "local"].forEach((name) =>
        container.classList.toggle(`debug-level-${name}`, level === name),
      );
      module?.setDebugLevel?.(level);
    }
    ["mode", "debug"].forEach((key) => store.onChange(key, applyDebugLevel));
    applyDebugLevel();

    function setLinkLoads(on) {
      loadsOn = !!on;
      return feedLoads().catch((error) => console.warn("link loads:", error));
    }

    function setLinkTransports(on) {
      transportsOn = !!on;
      return feedLoads().catch((error) =>
        console.warn("link transports:", error),
      );
    }

    function setLinkFlow(on) {
      flowOn = !!on;
      module?.setFlow?.(flowOn);
    }

    // Fades what the words of `text` do not match on a module that filters.
    function setFilter(text) {
      filterText = String(text || "").trim();
      module?.setFilter?.(filterText);
    }

    return {
      load,
      redraw,
      focus,
      clearSelection,
      updateTheme,
      setMeasuring,
      reloadMeasurement,
      setLinkLoads,
      setLinkTransports,
      setLinkFlow,
      setFilter,
      onFilter: (listener) => filterListeners.push(listener),
      onLinkLoads: (listener) => linkLoadListeners.push(listener),
      canSaveImage,
      saveImage,
      onLoad: (listener) => loadListeners.push(listener),
    };
  }

  explore.diagramHost = diagramHost;
})();
