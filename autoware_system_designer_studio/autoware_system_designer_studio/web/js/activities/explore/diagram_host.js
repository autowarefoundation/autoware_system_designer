// Explore: canvas hosting one diagram module at a time for the selected
// diagram and mode. The module reports the selected element through
// `inspector.show`, and a reload clears it through `inspector.reset`. A
// selected node or module is also recorded in the store under `entity`, a
// selected port's topic under `topic`, and
// `focusKey` locates the store's entity on the diagram; `clearSelection`
// drops the module's selection and empties the inspector. A module that draws
// the hierarchy cut at a level is handed the level of each component from the
// store's `depth`, and the unlinked direct nodes to leave out. Live member
// states set on the host reach the module shown, now and after each load,
// where the module draws them; a measurement reload reaches it the same way.
// `saveImage` downloads the drawing of a module that exports one, and
// `onLoad` reports each finished load.
(function () {
  const SD = window.SD;
  const { element } = SD.widgets;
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
    const topic = data?.topic;
    const parts = Array.isArray(topic) ? topic : String(topic || "").split("/");
    const name = parts.filter(Boolean).join("/");
    return name ? `/${name}` : "";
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

  // `openPeripheral(name)` shows a peripheral in the E/E view.
  function diagramHost(main, inspector, config, store, openPeripheral) {
    const container = element("div", "diagram-container");
    const loading = element("div", "diagram-loading");
    loading.append(
      element("div", "spinner"),
      element("div", "diagram-loading-text", "Loading..."),
    );
    main.classList.add("canvas-view");
    main.append(container, loading);
    let module = null;
    // Member path -> live state, as last set; applied to every module loaded.
    let liveStates = null;
    const loadListeners = [];
    let gateways = new Map();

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
        });
        const current = module;
        applyLiveStates(current);
        // The overlay stays until the first layout is drawn.
        await current.ready;
      } catch (error) {
        console.error("Error loading diagram:", error);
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

    // Locates the entity with `key` in the mode's structure; false when it has none.
    async function focusKey(key) {
      const data = await SD.NamespaceTree.loadStructure(
        config.dataBase,
        store.get("mode"),
      );
      const entity = SD.NamespaceTree.entities(data).find(
        (e) => SD.NamespaceTree.entityKey(e) === key,
      );
      if (!entity) return false;
      await focus(String(entity.unique_id));
      return true;
    }

    function clearSelection() {
      if (typeof module?.clearSelection === "function") module.clearSelection();
      inspector.reset();
    }

    function updateTheme() {
      if (typeof module?.updateTheme === "function") module.updateTheme();
    }

    // Hands the live states to `target` once it has drawn, if it draws them.
    async function applyLiveStates(target) {
      if (!liveStates || typeof target?.setLiveStates !== "function") return;
      await target.ready;
      if (target === module) target.setLiveStates(liveStates);
    }

    function drawsLiveStates() {
      return typeof module?.setLiveStates === "function";
    }

    function setLiveStates(states) {
      liveStates = states;
      applyLiveStates(module).catch((error) =>
        console.warn("live states:", error),
      );
    }

    // Reloads the mode's measurement on a module that shows one.
    async function reloadMeasurement() {
      const target = module;
      if (typeof target?.reloadMeasurement !== "function") return;
      await target.ready;
      if (target === module) await target.reloadMeasurement();
    }

    return {
      load,
      focus,
      focusKey,
      clearSelection,
      updateTheme,
      drawsLiveStates,
      setLiveStates,
      reloadMeasurement,
      canSaveImage,
      saveImage,
      onLoad: (listener) => loadListeners.push(listener),
    };
  }

  explore.diagramHost = diagramHost;
})();
