// Launch: the trace of one unit's resource use over time. Every period of
// the feed's window is a row, the oldest on top; per resource the row holds
// one bar as wide as the unit's capacity, split into the use of the launched
// members per top namespace, the rest left available and, at the right end,
// the use of everything else on the host. GPU use is one plain bar of the
// used share. A namespace has the colour of its component on the diagrams
// and keeps the place it took when first seen, the larger users first. The
// list stays at its newest row while it is scrolled to the bottom, and its
// height is set by dragging its upper edge. The block under the pointer is
// read out below the legend; a click holds the readout on a block until Escape.
(function () {
  const SD = window.SD;
  const { element, segmented } = SD.widgets;
  const launch = (SD.activities.launch ||= {});

  const RESOURCES = [
    ["cpu", "CPU"],
    ["mem", "Memory"],
    ["gpu", "GPU memory"],
    ["gpu_util", "GPU use"],
  ];
  const RESOURCE_NAMES = Object.fromEntries(RESOURCES);
  // Share of the row's width per resource.
  const WIDTHS = { cpu: 50, mem: 20, gpu: 20, gpu_util: 10 };
  // Resources drawn as the used share alone, in percent.
  const RATES = new Set(["gpu_util"]);
  const HEIGHT_KEY = "launch.resources.trace.height";
  const DEFAULT_HEIGHT = 160;
  const MIN_HEIGHT = 64;
  // Height left to the map above the trace.
  const MIN_MAP_HEIGHT = 120;
  // Distance from the bottom within which the list counts as scrolled to it.
  const PIN_SLACK_PX = 4;
  // Newest rows drawn again on every reading.
  const LIVE_ROWS = 2;

  // `order` extended by the namespaces of `periods` not yet in it: period by
  // period, those with the larger share of a resource's capacity first.
  function extendOrder(order, periods) {
    const out = [...order];
    periods.forEach((period) => {
      const shares = new Map();
      RESOURCES.forEach(([resource]) => {
        const split = period[resource];
        Object.entries(split?.groups || {}).forEach(([namespace, value]) => {
          if (out.includes(namespace)) return;
          shares.set(
            namespace,
            Math.max(shares.get(namespace) || 0, value / split.total),
          );
        });
      });
      [...shares]
        .sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1))
        .forEach(([namespace]) => out.push(namespace));
    });
    return out;
  }

  // Segments of one bar, left to right: `{ kind, label, value }` per
  // namespace with use in `order`, then the rest and the host's other use.
  function segments(split, order) {
    const out = order
      .filter((namespace) => split.groups[namespace] > 0)
      .map((namespace) => ({
        kind: "namespace",
        label: namespace,
        value: split.groups[namespace],
      }));
    if (split.available > 0)
      out.push({ kind: "rest", label: "available", value: split.available });
    if (split.other > 0)
      out.push({
        kind: "other",
        label: split.attributed ? "other processes" : "in use",
        value: split.other,
      });
    return out;
  }

  // Segments of a rate bar: the used share, then the rest.
  function rateSegments(split) {
    const out = [];
    if (split.other > 0)
      out.push({ kind: "used", label: "in use", value: split.other });
    if (split.available > 0)
      out.push({ kind: "rest", label: "available", value: split.available });
    return out;
  }

  function timeLabel(ms) {
    const date = new Date(ms);
    const two = (value) => String(value).padStart(2, "0");
    return `${two(date.getHours())}:${two(date.getMinutes())}:${two(date.getSeconds())}`;
  }

  function resourceTrace(resources) {
    const { bytesLabel, ROOT_NAMESPACE } = launch.resourceUsage;
    const root = element("div", "resource-trace");
    const grip = element("div", "resource-trace-grip");
    grip.title = "Drag to set the height";
    const head = element("div", "resource-trace-head");
    const unitSlot = element("div", "resource-trace-units");
    const legend = element("div", "resource-trace-legend");
    head.append(unitSlot, legend);
    const readout = element("div", "resource-trace-readout");
    const list = element("div", "resource-trace-list");
    const columns = element("div", "resource-trace-row resource-trace-columns");
    const empty = element(
      "div",
      "resource-trace-empty",
      "no readings: launch the mode to trace its use",
    );
    root.append(grip, head, readout, list);

    let hidden = true;
    let pinned = true;
    let unit = null;
    // What the rows on the page were drawn for.
    let drawn = { unit: null, period: null, columns: "" };
    let order = [];
    // Top namespace -> vis guide of its component.
    let guides = new Map();
    // Unit names in the order of the map's sections.
    let unitOrder = [];
    let legendShown = "";
    let unitsShown = "";
    // Period key -> row.
    const rows = new Map();
    // Ids of the block under the pointer and of the block picked by a click.
    let hovered = null;
    let picked = null;

    const stored = parseInt(SD.storage.get(HEIGHT_KEY), 10);
    root.style.height = `${Math.max(stored || DEFAULT_HEIGHT, MIN_HEIGHT)}px`;

    const namespaceLabel = (namespace) =>
      namespace === ROOT_NAMESPACE ? "root" : namespace;

    function valueLabel(resource, value) {
      if (RATES.has(resource)) return `${value.toFixed(1)} %`;
      if (resource !== "cpu") return bytesLabel(value);
      return `${value.toFixed(value >= 10 ? 1 : 2)} cores`;
    }

    function capacityLabel(resource, total) {
      return resource === "cpu" ? `${total} cores` : bytesLabel(total);
    }

    // Heading of a resource's column: its capacity, or its latest rate.
    function columnLabel(resource, label, split) {
      if (!split) return `${label} · –`;
      if (RATES.has(resource)) return `${label} · ${Math.round(split.other)} %`;
      return `${label} · ${capacityLabel(resource, split.total)}`;
    }

    // Gives `mark` the colours of the component of `namespace`.
    function paint(mark, namespace) {
      const guide = guides.get(namespace);
      if (!guide) return;
      mark.style.setProperty("--namespace-color", guide.medium_color);
      mark.style.setProperty("--namespace-color-dark", guide.dark_color);
    }

    const blockOf = (id) =>
      id && list.querySelector(`[data-block="${CSS.escape(id)}"]`);

    // Shows the reading of the block under the pointer, else of the picked one.
    function renderReadout() {
      if (picked && !blockOf(picked)) picked = null;
      const block = blockOf(hovered) || blockOf(picked);
      readout.textContent = block
        ? block.dataset.read
        : "point at a block to read it, click to hold, Esc to release";
      readout.classList.toggle("resource-trace-readout-idle", !block);
    }

    function hold(id) {
      blockOf(picked)?.classList.remove("selected");
      picked = id;
      blockOf(picked)?.classList.add("selected");
      renderReadout();
    }

    function bar(period, resource, split) {
      const name = RESOURCE_NAMES[resource];
      const track = element("div", "resource-trace-bar");
      track.style.flexGrow = String(WIDTHS[resource]);
      if (!split) return track;
      const parts = RATES.has(resource)
        ? rateSegments(split)
        : segments(split, order);
      parts.forEach((segment) => {
        const part = element(
          "span",
          `resource-trace-seg resource-trace-${segment.kind}`,
        );
        if (segment.kind === "namespace") paint(part, segment.label);
        part.style.flexGrow = String(segment.value / split.total);
        const label =
          segment.kind === "namespace"
            ? namespaceLabel(segment.label)
            : segment.label;
        const share = RATES.has(resource)
          ? ""
          : ` · ${((segment.value / split.total) * 100).toFixed(1)} %`;
        part.dataset.block = [
          period.key,
          resource,
          segment.kind,
          segment.label,
        ].join("|");
        part.dataset.read = `${timeLabel(period.start_ms)} · ${name} · ${label} · ${valueLabel(resource, segment.value)}${share}`;
        if (part.dataset.block === picked) part.classList.add("selected");
        track.appendChild(part);
      });
      return track;
    }

    function rowOf(period, shown, gap) {
      const row = element("div", "resource-trace-row");
      if (gap) row.classList.add("resource-trace-gap");
      row.append(
        element("span", "resource-trace-time", timeLabel(period.start_ms)),
        ...shown.map(([resource]) => bar(period, resource, period[resource])),
      );
      return row;
    }

    function swatch(kind, label) {
      const item = element("span", "resource-trace-key");
      const mark = element(
        "span",
        `resource-trace-swatch resource-trace-${kind}`,
      );
      item.append(mark, element("span", "", label));
      return { item, mark };
    }

    function renderLegend() {
      const key = order.join("\n");
      if (key === legendShown) return;
      legendShown = key;
      const items = order.map((namespace) => {
        const { item, mark } = swatch("namespace", namespaceLabel(namespace));
        paint(mark, namespace);
        return item;
      });
      items.push(
        swatch("rest", "available").item,
        swatch("other", "other processes").item,
      );
      legend.replaceChildren(...items);
    }

    function renderUnits(units) {
      const key = units.join("\n");
      if (key === unitsShown) return;
      unitsShown = key;
      if (units.length < 2) {
        unitSlot.replaceChildren();
        return;
      }
      const unitSwitch = segmented(
        units.map((name) => [name, name]),
        (value) => {
          unit = value;
          unitSwitch.mark(value);
          render();
        },
      );
      unitSwitch.mark(unit);
      unitSlot.replaceChildren(unitSwitch.element);
    }

    const toBottom = () => {
      list.scrollTop = list.scrollHeight;
    };

    function clear() {
      rows.clear();
      order = [];
      legendShown = null;
      list.replaceChildren();
    }

    function render() {
      if (hidden) return;
      const rank = (name) => {
        const index = unitOrder.indexOf(name);
        return index < 0 ? unitOrder.length : index;
      };
      const units = resources.traceUnits().sort((a, b) => rank(a) - rank(b));
      if (!units.includes(unit)) unit = units[0] || null;
      renderUnits(units);
      const periods = unit ? resources.trace(unit) : [];
      const latest = periods[periods.length - 1];
      const shown = RESOURCES.filter(([resource]) =>
        periods.some((period) => period[resource]),
      );
      const columnKey = shown
        .map(([resource, label]) =>
          columnLabel(resource, label, latest?.[resource]),
        )
        .join("\n");
      const first = periods[0]?.key;
      if (
        drawn.unit !== unit ||
        drawn.period !== resources.window ||
        (rows.size && !rows.has(first))
      ) {
        clear();
      }
      if (!periods.length) {
        drawn = { unit, period: resources.window, columns: "" };
        list.replaceChildren(empty);
        renderLegend();
        renderReadout();
        return;
      }
      if (drawn.columns !== columnKey || !columns.isConnected) {
        columns.replaceChildren(
          element("span", "resource-trace-time", `per ${resources.window} s`),
          ...columnKey.split("\n").map((text, index) => {
            const column = element("span", "resource-trace-column", text);
            column.title = text;
            column.style.flexGrow = String(WIDTHS[shown[index][0]]);
            return column;
          }),
        );
        empty.remove();
        list.prepend(columns);
      }
      drawn = { unit, period: resources.window, columns: columnKey };
      order = extendOrder(order, periods);
      renderLegend();

      const keys = new Set(periods.map((period) => period.key));
      rows.forEach((row, key) => {
        if (keys.has(key)) return;
        row.remove();
        rows.delete(key);
      });
      periods.forEach((period, index) => {
        const held = rows.get(period.key);
        if (held && index < periods.length - LIVE_ROWS) return;
        const previous = periods[index - 1];
        const row = rowOf(
          period,
          shown,
          previous && period.key - previous.key > 1,
        );
        if (held) held.replaceWith(row);
        else list.appendChild(row);
        rows.set(period.key, row);
      });
      renderReadout();
      if (pinned) toBottom();
    }

    const blockAt = (event) =>
      event.target.closest?.(".resource-trace-seg")?.dataset.block || null;
    list.addEventListener("mouseover", (event) => {
      hovered = blockAt(event);
      renderReadout();
    });
    list.addEventListener("mouseleave", () => {
      hovered = null;
      renderReadout();
    });
    list.addEventListener("click", (event) => {
      const id = blockAt(event);
      hold(id === picked ? null : id);
    });

    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && picked && !hidden) hold(null);
    });

    list.addEventListener("scroll", () => {
      pinned =
        list.scrollHeight - list.scrollTop - list.clientHeight <= PIN_SLACK_PX;
    });
    if (typeof ResizeObserver !== "undefined")
      new ResizeObserver(() => {
        if (pinned) toBottom();
      }).observe(list);

    let drag = null;
    grip.addEventListener("mousedown", (e) => {
      drag = { y: e.clientY, height: root.getBoundingClientRect().height };
      grip.classList.add("resizing");
      e.preventDefault();
    });
    document.addEventListener("mousemove", (e) => {
      if (!drag) return;
      const map = root.previousElementSibling;
      const room = map
        ? map.getBoundingClientRect().height +
          root.getBoundingClientRect().height -
          MIN_MAP_HEIGHT
        : Infinity;
      const height = Math.max(
        MIN_HEIGHT,
        Math.min(drag.height + drag.y - e.clientY, room),
      );
      root.style.height = `${Math.round(height)}px`;
    });
    document.addEventListener("mouseup", () => {
      if (!drag) return;
      drag = null;
      grip.classList.remove("resizing");
      SD.storage.set(HEIGHT_KEY, String(parseInt(root.style.height, 10)));
    });

    SD.on("launch.resources", render);

    return {
      element: root,
      show() {
        hidden = false;
        render();
        if (pinned) toBottom();
      },
      hide() {
        hidden = true;
      },
      // Sets the order of the units in the switch; a unit outside it comes last.
      setUnitOrder(names) {
        unitOrder = names;
        render();
      },
      // Sets the vis guides of the components by top namespace.
      setGuides(next) {
        guides = next;
        clear();
        render();
      },
    };
  }

  launch.resourceTrace = resourceTrace;
  launch.resourceTraceRules = { extendOrder, segments, rateSegments };
})();
