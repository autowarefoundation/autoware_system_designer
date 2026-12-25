// Explore activity: the diagrams as rail items, entity search, component
// list beside the diagram canvas and image download on it, with the inspector
// showing the selected element. Search is offered for diagrams that locate
// entities, the component list with its depth meters for diagrams that draw
// the hierarchy cut at a level; the two share the side panel's height by a
// draggable divider. The controls of the diagram shown, when it has any, sit
// above them. The switches of what the diagram draws on its links sit in the
// foot. The subsystems view of a system
// lists the components the mode declares as subsystems, per compute unit, and
// shows the selected one. With a daemon, the mode's measurement follows the
// launches that record it.
(function () {
  const SD = window.SD;
  const { element, section } = SD.widgets;
  const { diagramHost, entitySearch, depthSelector, measureFollow } =
    SD.activities.explore;

  // Inspector view: the selected element's info cards, or, when nothing is selected, the
  // shown system's with its definition file and a prompt.
  // A gateway node gets a card of its peripherals, each opening in the E/E view.
  function inspectorView(slot, config, openPeripheral) {
    const empty = element(
      "p",
      "panel-empty",
      "Select an element on the diagram.",
    );
    const infoPanel = element("div", "info-panel");
    slot.append(empty, infoPanel);
    function showSystem() {
      empty.hidden = false;
      SD.InfoPanel.render(
        infoPanel,
        {
          system: config.deploymentName,
          package: config.packageName,
          kind: config.kind,
          source_file: config.systemDefinitionFile,
        },
        "System",
      );
    }
    showSystem();
    return {
      reset: showSystem,
      show(data, type, peripherals = []) {
        empty.hidden = true;
        SD.InfoPanel.render(infoPanel, data, type);
        if (!peripherals.length) return;
        const card = element("div", "info-card");
        card.appendChild(element("div", "info-title", "Gateway of"));
        peripherals.forEach((name) => {
          const button = element("button", "link-button", name);
          button.type = "button";
          button.title = "Open the peripheral in the E/E view";
          button.addEventListener("click", () => openPeripheral(name));
          const row = element("div", "info-row");
          row.append(element("span", "info-label", "Peripheral"), button);
          card.appendChild(row);
        });
        infoPanel.appendChild(card);
      },
    };
  }

  const IMAGE_ICON = "M10 3v9m-4-4l4 4 4-4M4 16h12";

  // Image download of the shown diagram's whole drawing: an icon in the
  // corner of the canvas whose menu lists the image formats, shown while the
  // diagram exports one. The menu closes on a pick, a press outside it and
  // Escape; a failed download is reported in it.
  function imageSaver(host) {
    const box = element("div", "image-save");
    const toggle = element("button", "image-save-toggle");
    toggle.type = "button";
    toggle.title = "Save the whole diagram as an image";
    toggle.setAttribute("aria-label", toggle.title);
    toggle.setAttribute("aria-haspopup", "menu");
    toggle.appendChild(SD.workbench.svgIcon(IMAGE_ICON));
    const menu = element("div", "image-save-menu");
    menu.setAttribute("role", "menu");
    const note = element("p", "panel-banner-error");
    const open = (on) => {
      menu.hidden = !on;
      toggle.setAttribute("aria-expanded", String(on));
      if (!on) note.hidden = true;
    };
    const buttons = ["png", "svg"].map((format) => {
      const button = element("button", "image-save-item", format.toUpperCase());
      button.type = "button";
      button.setAttribute("role", "menuitem");
      button.addEventListener("click", async () => {
        enable(false);
        note.hidden = true;
        try {
          await host.saveImage(format);
          open(false);
        } catch (error) {
          console.error("explore image:", error);
          note.textContent = `Image not saved: ${error.message}`;
          note.hidden = false;
        } finally {
          enable(true);
        }
      });
      menu.appendChild(button);
      return button;
    });
    function enable(on) {
      buttons.forEach((button) => (button.disabled = !on));
    }
    menu.appendChild(note);
    box.append(menu, toggle);
    box.hidden = true;
    open(false);
    toggle.addEventListener("click", () => open(menu.hidden));
    document.addEventListener("pointerdown", (event) => {
      if (!box.contains(event.target)) open(false);
    });
    document.addEventListener(
      "keydown",
      (event) => {
        if (event.key !== "Escape" || menu.hidden) return;
        event.preventDefault();
        open(false);
      },
      true,
    );
    host.onLoad(() => {
      open(false);
      box.hidden = !host.canSaveImage();
    });
    return box;
  }

  // Switches of what the diagram draws on its links: the loads a system
  // measurement gives them, offered while the mode's measurement holds
  // message sizes, the transports it saw, offered while it holds links on
  // agnocast, and the flow along the selected links, on a diagram that shows
  // it. A switch not offered is grayed out, its tooltip saying why. The
  // diagram draws the legend of the loads and the transports.
  function linkOptions(host, store) {
    const NOT_DRAWN = "Not drawn by this diagram";
    // A switch stores "1" or "0" where it leaves the state `usual` it has
    // with nothing stored.
    const check = (key, label, title, apply, usual = false) => {
      const on = () => (store.get(key) ? store.get(key) === "1" : usual);
      const toggle = document.createElement("input");
      toggle.type = "checkbox";
      toggle.checked = on();
      const node = element("label", "panel-check");
      node.append(toggle, label);
      node.title = title;
      toggle.addEventListener("change", () =>
        store.set(
          key,
          toggle.checked === usual ? "" : toggle.checked ? "1" : "0",
        ),
      );
      store.onChange(key, () => {
        toggle.checked = on();
        apply(toggle.checked);
      });
      node.on = on;
      // Grays the switch out with `reason` as its tooltip, or offers it.
      node.offer = (reason) => {
        toggle.disabled = !!reason;
        node.classList.toggle("disabled", !!reason);
        node.title = reason || title;
      };
      node.offer(NOT_DRAWN);
      return node;
    };
    const loads = check(
      "loads",
      "Loads",
      "Draws each link at the width and shade of the bit rate the mode's newest system measurement gives it",
      host.setLinkLoads,
    );
    const transports = check(
      "transports",
      "Agnocast",
      "Marks the links the mode's newest system measurement saw on agnocast",
      host.setLinkTransports,
    );
    const flow = check(
      "flow",
      "Flow",
      "Moves marks along the selected links towards their ends",
      host.setLinkFlow,
      !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches,
    );
    const row = element("div", "link-options");
    row.append(loads, transports, flow);
    const group = section("Links", row);
    host.onLinkLoads((state) => {
      loads.offer(
        !state.supported
          ? NOT_DRAWN
          : !state.measured &&
              "The mode has no system measurement with message sizes",
      );
      transports.offer(
        !state.supported
          ? NOT_DRAWN
          : !state.agnocast &&
              "The mode's system measurement holds no link on agnocast",
      );
      flow.offer(!state.flow && NOT_DRAWN);
    });
    host.setLinkLoads(loads.on());
    host.setLinkTransports(transports.on());
    host.setLinkFlow(flow.on());
    return group;
  }

  const SUBSYSTEMS_VIEW = "subsystem_interface";

  // Component subsystems of the store's mode grouped by compute unit, units and
  // components in declaration order; a click stores the component as
  // `subsystem`. Without a stored one the first of the mode is marked.
  function subsystemSelector(config, store) {
    const body = element("div", "subsystem-selector");
    function render() {
      const records = config.componentSubsystems?.[store.get("mode")] || [];
      const selected =
        records.find((record) => record.name === store.get("subsystem")) ||
        records[0];
      body.replaceChildren();
      if (!records.length) {
        body.appendChild(
          element(
            "p",
            "panel-empty",
            "No component of this mode is a subsystem.",
          ),
        );
        return;
      }
      const units = new Map();
      records.forEach((record) => {
        if (!units.has(record.compute_unit)) units.set(record.compute_unit, []);
        units.get(record.compute_unit).push(record);
      });
      // Units in the order the system declares them; one it does not declare comes last.
      const declared = (config.computeUnits || []).map((unit) => unit.name);
      const rank = (unit) =>
        declared.includes(unit) ? declared.indexOf(unit) : declared.length;
      const ordered = [...units].sort(([a], [b]) => rank(a) - rank(b));
      ordered.forEach(([unit, members]) => {
        if (unit) body.appendChild(element("div", "subsystem-unit", unit));
        const list = element("div", "panel-list");
        members.forEach((record) => {
          const item = element("button", "panel-list-item", record.name);
          item.type = "button";
          item.classList.toggle("active", record === selected);
          item.addEventListener("click", () =>
            store.set("subsystem", record.name),
          );
          list.appendChild(item);
        });
        body.appendChild(list);
      });
    }
    store.onChange("mode", render);
    store.onChange("subsystem", render);
    render();
    const pane = section("Subsystems", body);
    pane.classList.add("subsystem-pane");
    return pane;
  }

  // Side-panel pane of the shown diagram's controls, hidden while the
  // diagram puts none in its slot.
  function diagramControls() {
    const slot = element("div", "diagram-controls");
    const pane = section("Diagram", slot);
    pane.classList.add("diagram-controls-pane");
    const update = () => (pane.hidden = !slot.firstChild);
    new MutationObserver(update).observe(slot, { childList: true });
    update();
    return { pane, slot };
  }

  SD.workbench.registerActivity({
    id: "explore",
    title: "Explore",
    group: "Analyze",
    order: 10,
    daemon: false,
    inspector: true,
    views: (config) => ({
      key: "diagram",
      fallback: config.defaultDiagram,
      items: config.diagrams.map((d) => ({
        value: d.type,
        label: d.short,
        title: d.label,
        icon: d.icon,
      })),
    }),
    mount({ side, main, inspector }, { config, store }) {
      store.define("depth", "");
      store.define("unlinked", "");
      store.define("loads", "", (v) => v === "" || v === "1");
      store.define("transports", "", (v) => v === "" || v === "1");
      store.define("flow", "", (v) => ["", "0", "1"].includes(v));
      // Component shown by the subsystems view of a system.
      store.define("subsystem", "");
      // Shared with the E/E activity: the focused peripheral.
      store.define("peripheral", "");
      store.syncUrl();

      function openPeripheral(name) {
        store.navigate({
          peripheral: name,
          activity: "architecture",
          ee: "flows",
        });
      }
      const controls = diagramControls();
      const host = diagramHost(
        main,
        inspectorView(inspector, config, openPeripheral),
        config,
        store,
        openPeripheral,
        controls.slot,
      );
      const layered = () =>
        config.diagrams.find((d) => d.type === store.get("diagram"))?.layered;
      // Selects the entity drawn with `id`, on the diagram shown and on the
      // one a reload started within the same task draws. The id tells apart
      // entities that share a key. With `drawn` false the entity is not on
      // the diagram shown, and only the reload focuses it.
      let selectedId = null;
      function select(entity, drawn = true) {
        selectedId = String(entity.unique_id);
        queueMicrotask(() => (selectedId = null));
        store.set("entity", SD.NamespaceTree.entityKey(entity));
        if (drawn) host.focus(selectedId);
      }
      // A located entity is drawn first: its component opens down to it, the
      // unlinked direct nodes of its unit show.
      async function locate(id) {
        if (layered()) {
          const root = await SD.NamespaceTree.loadStructure(
            config.dataBase,
            store.get("mode"),
          );
          const entity = SD.NamespaceTree.entities(root).find(
            (e) => String(e.unique_id) === String(id),
          );
          const drawn = depthSelector.revealed(
            root,
            id,
            store.get("depth"),
            store.get("unlinked"),
            depthSelector.defaultLevel(config),
          );
          if (entity) {
            const redrawn =
              !main.hidden &&
              (drawn.depth !== store.get("depth") ||
                drawn.unlinked !== store.get("unlinked"));
            select(entity, !redrawn);
            store.set("depth", drawn.depth);
            store.set("unlinked", drawn.unlinked);
            return;
          }
        }
        host.focus(id);
      }
      // Locates the entity keyed `key` as `locate` does.
      async function locateKey(key) {
        const root = await SD.NamespaceTree.loadStructure(
          config.dataBase,
          store.get("mode"),
        );
        const entity = SD.NamespaceTree.entities(root).find(
          (e) => SD.NamespaceTree.entityKey(e) === key,
        );
        if (entity) await locate(entity.unique_id);
      }
      const search = entitySearch(
        config,
        store,
        (id) => locate(id).catch((error) => console.warn("explore:", error)),
        host,
      );
      const depth = depthSelector(config, store, select);
      measureFollow(config, store, host);
      side.classList.add("explore-side");
      const stack = element("div", "explore-side-stack");
      const foot = element("div", "explore-side-foot");
      const subsystems = subsystemSelector(config, store);
      side.append(controls.pane, stack, subsystems, foot);
      const panes = SD.widgets.stackSplit(stack, "explore.componentShare");
      panes.upper.classList.add("component-pane");
      panes.lower.classList.add("search-pane");
      panes.upper.appendChild(depth);
      panes.lower.append(search.element, search.results);
      foot.append(linkOptions(host, store));
      main.append(imageSaver(host));

      function showDiagramOptions() {
        const current = store.get("diagram");
        const diagram = config.diagrams.find((d) => d.type === current);
        panes.lower.hidden = !diagram?.searchable;
        panes.upper.hidden = !diagram?.layered;
        stack.hidden = panes.lower.hidden && panes.upper.hidden;
        subsystems.hidden =
          current !== SUBSYSTEMS_VIEW || config.kind === "subsystem";
      }

      // The diagram locates the store's entity as a search hit when it loads
      // and on show, and drops its selection once the entity is cleared; a
      // change while shown comes from this canvas and is already in place.
      let shownKey = "";
      function followEntity() {
        const key = store.get("entity");
        if (key === shownKey) return;
        shownKey = key;
        if (!key) {
          host.clearSelection();
          return;
        }
        locateKey(key).catch((error) => console.warn("explore:", error));
      }
      function load() {
        const id = selectedId;
        shownKey = "";
        host.load().then(() => {
          if (!id) return followEntity();
          shownKey = store.get("entity");
          return host.focus(id);
        });
      }

      // Draws the store's depths in place, or by a load when the host holds
      // no module to redraw; an entity selected within the same task is
      // focused once drawn, by the latest redraw.
      function redraw() {
        const id = selectedId;
        host
          .redraw()
          .then((drawn) => {
            if (drawn === null) return load();
            return drawn !== false && id && host.focus(id);
          })
          .catch((error) => console.warn("explore:", error));
      }

      // The canvas lays out only while visible; a change made while hidden reloads on the next show.
      let stale = false;
      const reload = () => {
        if (main.hidden) stale = true;
        else load();
      };
      store.onChange("diagram", () => {
        showDiagramOptions();
        reload();
      });
      store.onChange("mode", reload);
      store.onChange("subsystem", () => {
        if (store.get("diagram") === SUBSYSTEMS_VIEW) reload();
      });
      ["depth", "unlinked"].forEach((key) =>
        store.onChange(key, () => {
          if (!layered()) return;
          if (main.hidden) stale = true;
          else redraw();
        }),
      );
      store.onChange("entity", (key) => {
        if (main.hidden) return;
        shownKey = key;
        if (!key) host.clearSelection();
      });
      // A selection dropped on another activity, an element that is no entity included.
      SD.on("selection.clear", () => host.clearSelection());
      // Escape drops the selection; captured ahead of the popups' own Escape,
      // so one that closes a popup does nothing here.
      document.addEventListener(
        "keydown",
        (event) => {
          if (event.key !== "Escape" || main.hidden || event.defaultPrevented)
            return;
          if (
            document.querySelector(
              ".popup-overlay.open, #settings-overlay.open",
            )
          )
            return;
          if (event.target.closest?.("input, textarea, select")) return;
          host.clearSelection();
          store.set("entity", "");
          store.set("topic", "");
        },
        true,
      );
      SD.on("themechange", host.updateTheme);

      showDiagramOptions();
      load();
      return {
        show() {
          if (stale) {
            stale = false;
            load();
          } else followEntity();
        },
      };
    },
  });
})();
