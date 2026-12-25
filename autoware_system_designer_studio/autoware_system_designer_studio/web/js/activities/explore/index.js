// Explore activity: the diagrams as rail items, entity search, component
// list and image download beside the diagram canvas, with the inspector
// showing the selected element. Search is offered for diagrams that locate
// entities, the component list with its depth meters for diagrams that draw
// the hierarchy cut at a level; the two share the side panel's height by a
// draggable divider. The controls of the diagram shown, when it has any, sit
// above them. A diagram that draws link loads gets a switch for the
// loads of the mode's system measurement. The subsystems view of a system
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

  // Download buttons of the shown diagram's whole drawing, one per image
  // format; disabled while the diagram exports none or a download is rendering.
  // A failed download is reported under the buttons.
  function imageSaver(host) {
    const row = element("div", "image-save");
    const buttons = ["png", "svg"].map((format) => {
      const button = element("button", "panel-button", format.toUpperCase());
      button.type = "button";
      button.title = `Save the whole diagram as a ${format.toUpperCase()} image`;
      button.addEventListener("click", async () => {
        enable(false);
        note.hidden = true;
        try {
          await host.saveImage(format);
        } catch (error) {
          console.error("explore image:", error);
          note.textContent = `Image not saved: ${error.message}`;
          note.hidden = false;
        } finally {
          enable(host.canSaveImage());
        }
      });
      row.appendChild(button);
      return button;
    });
    function enable(on) {
      buttons.forEach((button) => (button.disabled = !on));
    }
    const note = element("p", "panel-banner-error");
    note.hidden = true;
    enable(false);
    host.onLoad(() => {
      note.hidden = true;
      enable(host.canSaveImage());
    });
    return section("Image", row, note);
  }

  // Switches of what a system measurement says about the links, on a diagram
  // that draws it: their loads, shown while the mode's measurement holds
  // message sizes, and their transports, shown while it holds links on
  // agnocast; the diagram draws the legend of each.
  function measuredLinks(host, store) {
    const check = (key, label, title, apply) => {
      const toggle = document.createElement("input");
      toggle.type = "checkbox";
      toggle.checked = store.get(key) === "1";
      const node = element("label", "panel-check");
      node.append(toggle, label);
      node.title = title;
      toggle.addEventListener("change", () =>
        store.set(key, toggle.checked ? "1" : ""),
      );
      store.onChange(key, (value) => {
        toggle.checked = value === "1";
        apply(toggle.checked);
      });
      return node;
    };
    const loads = check(
      "loads",
      "Loads of the system measurement",
      "Draws each link at the width and shade of the bit rate the mode's newest system measurement gives it",
      host.setLinkLoads,
    );
    const transports = check(
      "transports",
      "Agnocast links of the system measurement",
      "Marks the links the mode's newest system measurement saw on agnocast",
      host.setLinkTransports,
    );
    const group = section("Measured links", loads, transports);
    group.hidden = true;
    host.onLinkLoads((state) => {
      loads.hidden = !state.supported || !state.measured;
      transports.hidden = !state.agnocast;
      group.hidden = loads.hidden && transports.hidden;
    });
    host.setLinkLoads(store.get("loads") === "1");
    host.setLinkTransports(store.get("transports") === "1");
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
      const search = entitySearch(config, store, (id) =>
        locate(id).catch((error) => console.warn("explore:", error)),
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
      foot.append(measuredLinks(host, store), imageSaver(host));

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

      // Draws the store's depths in place; an entity selected within the
      // same task is focused once drawn, by the latest redraw.
      function redraw() {
        const id = selectedId;
        host
          .redraw()
          .then((drawn) => drawn !== false && id && host.focus(id))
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
