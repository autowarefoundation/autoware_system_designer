// Wiring diagram: a wiring layout drawn as SVG, with the wires of a time sync
// domain or of a network lit over the dimmed rest, the load of a mode's flows
// on each connection, and the clicked device or connection reported to its
// host. With loads, a connection is a band whose width grows with its
// capacity, holding a line that fills the share of the capacity carried.
(function () {
  const SD = window.SD;
  const wiring = (SD.wiring ||= {});
  const NS = "http://www.w3.org/2000/svg";

  // Colour tokens the lit domains cycle through.
  const DOMAIN_COLOURS = 5;
  const ARROW = 5;
  const MIN_ZOOM = 0.3;
  const MAX_ZOOM = 2;
  // Utilization from which a loaded connection is marked busy.
  const BUSY = 0.7;

  // Load class and label of a connection: load over capacity, or the capacity alone; a
  // named label keeps its text and takes the load after it.
  function loadOf(capacityText, entry, named = false) {
    if (!entry || !entry.load) return { cls: "", text: capacityText };
    const load = wiring.formatBitrate(entry.load);
    const cls =
      entry.utilization > 1
        ? "over"
        : entry.utilization >= BUSY
          ? "busy"
          : "used";
    return {
      cls,
      text: named
        ? `${capacityText} · ${load} used`
        : `${load}/${capacityText}`,
    };
  }

  function svg(tag, attributes = {}, className = "") {
    const node = document.createElementNS(NS, tag);
    if (className) node.setAttribute("class", className);
    Object.entries(attributes).forEach(([key, value]) =>
      node.setAttribute(key, value),
    );
    return node;
  }

  // Wires and markers a view lights: `lit` maps connection ids to a colour
  // index, `arrows` are wire ends pointing into a device, `badges` the notes
  // per device id, `devices` the marked device ids.
  function syncOverlay(model, layout, domainName) {
    const overlay = {
      lit: new Map(),
      arrows: [],
      badges: new Map(),
      devices: new Set(),
    };
    const wires = new Map(layout.wires.map((wire) => [wire.id, wire]));
    model.timeSync.forEach((domain, index) => {
      if (domainName && domain.name !== domainName) return;
      const colour = index % DOMAIN_COLOURS;
      if (domain.grandmaster) {
        const id = model.owner(domain.grandmaster.device);
        if (!overlay.badges.has(id)) overlay.badges.set(id, []);
        overlay.badges.get(id).push({
          text: `GM ${domain.name}${domain.source ? ` ← ${domain.source}` : ""}`,
          colour,
        });
        overlay.devices.add(id);
      }
      domain.members.forEach((member) => {
        overlay.devices.add(model.owner(member.device));
        const path = member.path || [];
        path.forEach((id) => {
          if (!overlay.lit.has(id)) overlay.lit.set(id, colour);
        });
        const wire = wires.get(path[path.length - 1]);
        const end =
          wire?.ends.find((e) => e.device === member.device) ||
          wire?.ends.find((e) => e.owner === model.owner(member.device));
        if (end) overlay.arrows.push({ ...end, colour });
      });
    });
    return overlay;
  }

  // Connections each network is carried by, one colour per network.
  function networkOverlay(model, networkName) {
    const overlay = {
      lit: new Map(),
      arrows: [],
      badges: new Map(),
      devices: new Set(),
    };
    model.networks.forEach((network, index) => {
      if (networkName && network.name !== networkName) return;
      const colour = index % DOMAIN_COLOURS;
      model.connections.forEach((connection) => {
        const carried = wiring
          .connectionNetworks(model, connection)
          .includes(network.name);
        if (carried && !overlay.lit.has(connection.id))
          overlay.lit.set(connection.id, colour);
      });
      wiring
        .networkMembers(model, network.name)
        .forEach((member) => overlay.devices.add(model.owner(member.device)));
    });
    return overlay;
  }

  // Band of a connection: its width from the capacity on the load scale, and
  // the width of the line inside from the share of the capacity carried.
  const BAND = { base: 2, step: 1.2, least: 1 };

  function bandWidth(capacity) {
    return typeof capacity === "number"
      ? SD.linkLoad.width(capacity, BAND.base, BAND.step)
      : null;
  }

  function carriedWidth(rate, capacity) {
    const band = bandWidth(capacity);
    if (typeof rate !== "number" || band === null) return BAND.least;
    return Math.max(BAND.least, Math.min(1, rate / capacity) * band);
  }

  function wiringDiagram(container, { onSelect } = {}) {
    const scroller = document.createElement("div");
    scroller.className = "wiring-scroll";
    container.appendChild(scroller);
    let model = null;
    let layout = null;
    let root = null;
    let zoom = 1;
    let selection = null;
    let view = {
      mode: "connections",
      domain: "",
      network: "",
      capacity: true,
      loads: null,
    };

    function applyZoom() {
      if (!root) return;
      root.setAttribute("width", layout.width * zoom);
      root.setAttribute("height", layout.height * zoom);
    }

    function pick(type, id, event) {
      event.stopPropagation();
      onSelect?.({ type, id });
    }

    function draw() {
      scroller.replaceChildren();
      root = svg(
        "svg",
        { viewBox: `0 0 ${layout.width} ${layout.height}` },
        "wiring-diagram",
      );
      root.addEventListener("click", () => onSelect?.(null));
      const layers = {};
      [
        "boxes",
        "runs",
        "halos",
        "stubs",
        "carried",
        "hits",
        "texts",
        "overlay",
      ].forEach((name) => {
        layers[name] = svg("g", {}, `wiring-layer-${name}`);
        root.appendChild(layers[name]);
      });

      layout.devices.forEach((box) => {
        const rect = svg(
          "rect",
          { x: box.x, y: box.y, width: box.w, height: box.h, rx: 3 },
          `wiring-device role-${box.device.role} row-${box.row}`,
        );
        rect.dataset.device = box.id;
        rect.addEventListener("click", (e) => pick("device", box.id, e));
        layers.boxes.appendChild(rect);
      });
      layout.parts.forEach((part) => {
        const rect = svg(
          "rect",
          { x: part.x, y: part.y, width: part.w, height: part.h, rx: 3 },
          `wiring-part${part.bar ? " bar" : ""}`,
        );
        rect.dataset.device = part.id;
        rect.addEventListener("click", (e) => pick("device", part.id, e));
        layers.boxes.appendChild(rect);
      });
      layout.innerStubs.forEach((stub) => {
        const line = svg(
          "line",
          { x1: stub.x1, y1: stub.y, x2: stub.x2, y2: stub.y },
          "wiring-wire type-ethernet",
        );
        line.dataset.connection = stub.connection;
        layers.stubs.appendChild(line);
      });
      layout.rails.forEach((rail) => {
        const line = svg(
          "line",
          { x1: rail.x, y1: rail.y1, x2: rail.x, y2: rail.y2 },
          "wiring-rail",
        );
        line.dataset.device = rail.id;
        line.addEventListener("click", (e) => pick("device", rail.id, e));
        layers.runs.appendChild(line);
        const label = svg(
          "text",
          { x: rail.x - 3, y: rail.y1 - 7 },
          "wiring-text name",
        );
        label.textContent = rail.label;
        layers.texts.appendChild(label);
      });

      layout.wires.forEach((wire) => {
        const c = wire.connection;
        const cls = `wiring-wire type-${c.type.replace(/[^\w-]/g, "-")} kind-${c.kind}`;
        const title = `${c.name ? `${c.name}: ` : ""}${c.endpoints
          .map((e) => (e.interface ? `${e.device}.${e.interface}` : e.device))
          .join(" — ")}`;
        wire.segments.forEach((s) => {
          const vertical = s.x1 === s.x2;
          const attributes = { x1: s.x1, y1: s.y1, x2: s.x2, y2: s.y2 };
          const line = svg("line", attributes, `${cls}${s.run ? " run" : ""}`);
          line.dataset.connection = wire.id;
          (vertical ? layers.runs : layers.stubs).appendChild(line);
          // Line of the rate carried, drawn inside the band of the capacity.
          const carried = svg("line", attributes, "wiring-carried");
          carried.dataset.carried = wire.id;
          layers.carried.appendChild(carried);
          const hit = svg("line", attributes, "wiring-hit");
          hit.addEventListener("click", (e) => pick("connection", wire.id, e));
          const tip = svg("title");
          tip.textContent = title;
          hit.appendChild(tip);
          layers.hits.appendChild(hit);
        });
        if (wire.label) {
          const label = svg(
            "text",
            {
              x: wire.label.x,
              y: wire.label.y,
              "text-anchor": wire.label.anchor || "start",
            },
            `wiring-capacity${wire.label.name ? " named" : ""}`,
          );
          label.dataset.connection = wire.id;
          // An unknown capacity keeps its place for the rate shown there.
          label.dataset.capacity = wire.label.text || "–";
          label.textContent = label.dataset.capacity;
          layers.texts.appendChild(label);
        }
      });
      layout.crossings.forEach((point) =>
        layers.halos.appendChild(
          svg(
            "line",
            { x1: point.x, y1: point.y - 5, x2: point.x, y2: point.y + 5 },
            "wiring-halo",
          ),
        ),
      );
      layout.texts.forEach((item) => {
        const label = svg(
          "text",
          { x: item.x, y: item.y, "text-anchor": item.anchor },
          `wiring-text ${item.cls}`,
        );
        label.textContent = item.text;
        layers.texts.appendChild(label);
      });

      scroller.appendChild(root);
      applyZoom();
      applyView();
      applySelection();
    }

    function applyView() {
      if (!root) return;
      const overlayLayer = root.querySelector(".wiring-layer-overlay");
      overlayLayer.replaceChildren();
      let overlay = null;
      if (view.mode === "sync")
        overlay = syncOverlay(model, layout, view.domain);
      if (view.mode === "networks")
        overlay = networkOverlay(model, view.network);
      root.classList.toggle("dimmed", !!overlay);
      root.classList.toggle("no-capacity", !view.capacity);
      const loads = view.loads;
      root
        .querySelectorAll(".wiring-capacity[data-connection]")
        .forEach((label) => {
          const id = label.dataset.connection;
          const shown = loadOf(
            label.dataset.capacity,
            loads?.get(id),
            label.classList.contains("named"),
          );
          label.textContent = shown.text;
          label.classList.toggle("loaded", !!shown.cls);
        });
      const banded = !!loads;
      root.classList.toggle("banded", banded);
      const capacityOf = new Map(
        (model?.connections || []).map((c) => [c.id, c.bitrate]),
      );
      root.querySelectorAll(".wiring-wire[data-connection]").forEach((line) => {
        const capacity = capacityOf.get(line.dataset.connection);
        line.style.strokeWidth = (banded && bandWidth(capacity)) || "";
      });
      root.querySelectorAll("[data-carried]").forEach((line) => {
        const id = line.dataset.carried;
        const rate = banded ? loads.get(id)?.load : undefined;
        const capacity = capacityOf.get(id);
        line.style.display = rate === undefined ? "none" : "";
        if (rate === undefined) return;
        const known = typeof rate === "number";
        line.style.strokeWidth = carriedWidth(rate, capacity);
        line.classList.toggle("unrated", !known);
        const cls = loadOf("", loads.get(id)).cls;
        if (cls) line.dataset.load = cls;
        else delete line.dataset.load;
      });
      root.querySelectorAll(".wiring-wire[data-connection]").forEach((line) => {
        const entry = view.loads?.get(line.dataset.connection);
        const shown = loadOf("", entry);
        if (shown.cls) line.dataset.load = shown.cls;
        else delete line.dataset.load;
      });
      root.querySelectorAll(".wiring-wire[data-connection]").forEach((line) => {
        const colour = overlay?.lit.get(line.dataset.connection);
        line.classList.toggle("lit", colour !== undefined);
        if (colour === undefined) delete line.dataset.colour;
        else line.dataset.colour = colour;
      });
      root.querySelectorAll("[data-device]").forEach((node) => {
        node.classList.toggle(
          "marked",
          !!overlay?.devices.has(model.owner(node.dataset.device)),
        );
      });
      if (!overlay) return;
      overlay.arrows.forEach((arrow) => {
        const sign = arrow.dir === "down" || arrow.dir === "right" ? -1 : 1;
        const back =
          arrow.dir === "left" || arrow.dir === "right"
            ? `l${sign * ARROW * 1.8} ${-ARROW} v${ARROW * 2}`
            : `l${-ARROW} ${sign * ARROW * 1.8} h${ARROW * 2}`;
        const tip = svg(
          "path",
          { d: `M${arrow.x} ${arrow.y} ${back} z` },
          "wiring-arrow",
        );
        tip.dataset.colour = arrow.colour;
        overlayLayer.appendChild(tip);
      });
      overlay.badges.forEach((badges, id) => {
        const at = layout.badgeAnchors.get(id);
        if (!at) return;
        badges.forEach((badge, i) => {
          const label = svg(
            "text",
            { x: at.x, y: at.y + i * 12, "text-anchor": at.anchor },
            "wiring-badge",
          );
          label.dataset.colour = badge.colour;
          label.textContent = badge.text;
          overlayLayer.appendChild(label);
        });
      });
    }

    function applySelection() {
      if (!root) return;
      root
        .querySelectorAll(".selected")
        .forEach((node) => node.classList.remove("selected"));
      if (!selection) return;
      const attribute =
        selection.type === "device" ? "data-device" : "data-connection";
      root.querySelectorAll(`[${attribute}]`).forEach((node) => {
        if (node.getAttribute(attribute) === selection.id)
          node.classList.add("selected");
      });
      // A rail is selected together with the connections it joins.
      if (
        selection.type !== "device" ||
        !layout.rails.some((rail) => rail.id === selection.id)
      )
        return;
      const joined = new Set(
        layout.wires
          .filter((wire) => wire.ends.some((e) => e.owner === selection.id))
          .map((wire) => wire.id),
      );
      root.querySelectorAll(".wiring-wire[data-connection]").forEach((node) => {
        if (joined.has(node.dataset.connection)) node.classList.add("selected");
      });
    }

    return {
      show(nextModel) {
        model = nextModel;
        layout = wiring.layout(model);
        selection = null;
        draw();
      },
      setView(next) {
        view = { ...view, ...next };
        applyView();
      },
      select(next) {
        selection = next;
        applySelection();
      },
      zoomBy(factor) {
        zoom = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, zoom * factor));
        applyZoom();
      },
      // Scales the drawing to the width of its container, never above its own size.
      fit() {
        if (!layout || !scroller.clientWidth) return;
        zoom = Math.min(
          1,
          Math.max(MIN_ZOOM, scroller.clientWidth / layout.width),
        );
        applyZoom();
      },
      layout: () => layout,
      element: scroller,
    };
  }

  wiring.loadOf = loadOf;
  wiring.syncOverlay = syncOverlay;
  wiring.networkOverlay = networkOverlay;
  wiring.bandWidth = bandWidth;
  wiring.carriedWidth = carriedWidth;
  wiring.diagram = wiringDiagram;
})();
