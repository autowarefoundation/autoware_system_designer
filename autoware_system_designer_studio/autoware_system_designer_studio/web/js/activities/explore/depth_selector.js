// Explore: the top-level entities of the mode's structure listed per compute
// unit, each component with its own depth meter, for the diagrams that draw
// the design hierarchy cut at a level. Level 1 draws a component as a closed
// box, its deepest level down to the nodes. A system starts with every
// component at level 1, a subsystem with every component at its deepest. The
// store's `depth` holds the levels off that default as `name:level` pairs.
// A meter has one step per level of its component and is filled up to the
// drawn level; the meters share a column that starts at level 1 and is as
// wide as the deepest component. A click on a step selects the component and
// draws it at that level, and a click on its name also
// opens it to its deepest level; the toggle above the list opens every
// component to its deepest level or closes them all. Direct nodes, the
// top-level entities without an inside, carry no meter; those that no link
// joins show for the compute units the store's `unlinked` names, all units
// at once by the toggle above the list.
(function () {
  const SD = window.SD;
  const { element, section } = SD.widgets;
  const explore = (SD.activities.explore ||= {});

  const DEFAULT_LEVEL = 1;
  // Narrowest depth column, in steps.
  const MIN_COLUMN_STEPS = 3;

  // Level of a component the store names no level for.
  function defaultLevel(config) {
    return config?.subsystem ? Infinity : DEFAULT_LEVEL;
  }
  // Store token of the entities on no compute unit.
  const NO_UNIT = "-";

  // Number of levels below `instance`.
  function structureDepth(instance, depth = 0) {
    if (!instance?.children?.length) return depth;
    return Math.max(
      ...instance.children.map((child) => structureDepth(child, depth + 1)),
    );
  }

  // Component name -> level, from the store's value.
  function parseDepths(value) {
    const depths = new Map();
    String(value || "")
      .split(",")
      .forEach((pair) => {
        const at = pair.lastIndexOf(":");
        const level = parseInt(pair.slice(at + 1), 10);
        if (at > 0 && level > 0) depths.set(pair.slice(0, at), level);
      });
    return depths;
  }

  // Store value of `depths`; the default level `fallback` is left out.
  function formatDepths(depths, fallback = DEFAULT_LEVEL) {
    return [...depths]
      .filter(([, level]) => level !== fallback)
      .map(([name, level]) => `${name}:${level}`)
      .join(",");
  }

  // Level `depths` gives `instance`, `fallback` without an entry.
  function levelOf(depths, instance, fallback = DEFAULT_LEVEL) {
    return depths.get(instance?.name) ?? fallback;
  }

  const isDirectNode = (instance) => !instance?.children?.length;

  // Direct nodes of `root` with no port on a link. A domain bridge that
  // carries a topic or service counts as linked: the node diagram routes the
  // links it carries through it. An observer input links its node to the
  // outputs it observes.
  function unlinkedNodes(root) {
    const linked = new Set();
    (root?.links || []).forEach((link) => {
      linked.add(String(link.from_port?.unique_id));
      linked.add(String(link.to_port?.unique_id));
    });
    const observe = (instance) => {
      (instance?.in_ports || []).forEach((port) => {
        if (!port.observed || !port.connected_ids?.length) return;
        linked.add(String(port.unique_id));
        port.connected_ids.forEach((id) => linked.add(String(id)));
      });
      (instance?.children || []).forEach(observe);
    };
    observe(root);
    const bridges = new Set(
      (root?.domain_bridges || [])
        .filter((bridge) => bridge.topics?.length || bridge.services?.length)
        .map((bridge) => bridge.node),
    );
    const isLinked = (node) =>
      bridges.has(node.path) ||
      [...(node.in_ports || []), ...(node.out_ports || [])].some((port) =>
        linked.has(String(port.unique_id)),
      );
    return (root?.children || []).filter(
      (child) => isDirectNode(child) && !isLinked(child),
    );
  }

  // Top-level entities per compute unit as { unit, members }: declared units
  // in declaration order, then the other units, then the entities on none.
  function componentGroups(root) {
    const groups = new Map(
      (root?.compute_units || [])
        .filter((unit) => unit?.name)
        .map((unit) => [unit.name, []]),
    );
    const ungrouped = [];
    (root?.children || []).forEach((child) => {
      const unit = child.compute_unit || "";
      if (!unit) ungrouped.push(child);
      else if (groups.has(unit)) groups.get(unit).push(child);
      else groups.set(unit, [child]);
    });
    groups.set("", ungrouped);
    return [...groups]
      .filter(([, members]) => members.length)
      .map(([unit, members]) => ({ unit, members }));
  }

  // Compute units whose unlinked direct nodes show, from the store's value.
  function parseUnits(value) {
    return new Set(
      String(value || "")
        .split(",")
        .filter(Boolean)
        .map((token) => (token === NO_UNIT ? "" : token)),
    );
  }

  function formatUnits(units) {
    return [...units].map((unit) => unit || NO_UNIT).join(",");
  }

  // Unlinked direct nodes of `root` on a compute unit outside `shownUnits`.
  function hiddenNodes(root, shownUnits) {
    return unlinkedNodes(root).filter(
      (node) => !shownUnits.has(node.compute_unit || ""),
    );
  }

  // Entities from the top-level one down to the entity with `id`; empty when
  // `root` holds none.
  function pathTo(root, id) {
    const walk = (instance, trail) => {
      for (const child of instance?.children || []) {
        const next = [...trail, child];
        if (String(child.unique_id) === String(id)) return next;
        const found = walk(child, next);
        if (found.length) return found;
      }
      return [];
    };
    return walk(root, []);
  }

  // Store values { depth, unlinked } under which the entity with `id` is
  // drawn: its component opened down to it, or the unlinked direct nodes of
  // its compute unit shown. Values that already draw it are returned as given.
  function revealed(root, id, depth, unlinked, fallback = DEFAULT_LEVEL) {
    const path = pathTo(root, id);
    if (!path.length) return { depth, unlinked };
    const [component] = path;
    if (path.length === 1) {
      const units = parseUnits(unlinked);
      if (!hiddenNodes(root, units).includes(component))
        return { depth, unlinked };
      units.add(component.compute_unit || "");
      return { depth, unlinked: formatUnits(units) };
    }
    const depths = parseDepths(depth);
    if (levelOf(depths, component, fallback) >= path.length)
      return { depth, unlinked };
    depths.set(component.name, path.length);
    return { depth: formatDepths(depths, fallback), unlinked };
  }

  // What a component drawn at `level` of its `levels` shows.
  function levelLabel(level, levels) {
    if (level <= 1) return "Closed";
    if (level >= levels) return "Open to the nodes";
    return `Open ${level - 1} of ${levels - 1} levels`;
  }

  // Meter of `levels` steps filled up to the marked level; `onSelect(level)`
  // runs on a click on a step.
  function depthMeter(levels, onSelect) {
    const meter = element("div", "depth-meter");
    const steps = Array.from({ length: levels }, (_, index) => {
      const step = element("button", "depth-step");
      step.type = "button";
      step.title = levelLabel(index + 1, levels);
      step.setAttribute("aria-label", step.title);
      step.addEventListener("click", () => onSelect(index + 1));
      meter.appendChild(step);
      return step;
    });
    return {
      element: meter,
      mark(level) {
        steps.forEach((step, index) => {
          step.classList.toggle("filled", index < level);
          step.setAttribute("aria-pressed", String(index + 1 === level));
        });
      },
    };
  }

  // `onSelect(component)` runs on a click on a name or a level, ahead of the
  // depth change.
  function depthSelector(config, store, onSelect) {
    const expandAll = element("input");
    expandAll.type = "checkbox";
    const expandRow = element("label", "panel-check");
    expandRow.append(expandAll, "Expand all");
    expandAll.addEventListener("change", () => {
      const depths = new Map();
      switches.forEach(({ levels }, component) =>
        depths.set(
          component.name,
          expandAll.checked ? Math.max(levels, fallback) : DEFAULT_LEVEL,
        ),
      );
      store.set("depth", formatDepths(depths, fallback));
    });
    const unlinkedToggle = element("input");
    unlinkedToggle.type = "checkbox";
    const unlinkedCount = element("span");
    const unlinkedRow = element("label", "panel-check");
    unlinkedRow.title = "Show the direct nodes that no link joins";
    unlinkedRow.append(unlinkedToggle, unlinkedCount);
    unlinkedToggle.addEventListener("change", () =>
      store.set(
        "unlinked",
        formatUnits(unlinkedToggle.checked ? [...unitRows.keys()] : []),
      ),
    );
    const head = element("div", "component-list-head");
    head.append(unlinkedRow, expandRow);
    const list = element("div", "component-list");
    // Toggles and list scroll together under the fixed title.
    const body = element("div", "component-body");
    body.append(head, list);
    const group = section("Components", body);
    // Component -> its meter; compute unit -> the rows of its unlinked direct
    // nodes.
    let switches = new Map();
    let unitRows = new Map();
    const fallback = defaultLevel(config);

    // A level that draws the component as the default does is left out of
    // the store.
    function setLevel(component, level, levels) {
      const depths = parseDepths(store.get("depth"));
      if (level === Math.min(fallback, levels)) depths.delete(component.name);
      else depths.set(component.name, level);
      store.set("depth", formatDepths(depths, fallback));
    }

    function mark() {
      const depths = parseDepths(store.get("depth"));
      let expanded = true;
      switches.forEach(({ meter, levels }, component) => {
        const level = Math.min(levelOf(depths, component, fallback), levels);
        meter.mark(level);
        expanded &&= level === levels;
      });
      expandAll.checked = expanded;
      expandRow.hidden = !switches.size;
      const units = parseUnits(store.get("unlinked"));
      let shown = 0;
      let count = 0;
      unitRows.forEach((rows, unit) => {
        rows.forEach((row) => (row.hidden = !units.has(unit)));
        shown += units.has(unit);
        count += rows.length;
      });
      unlinkedToggle.checked = shown > 0 && shown === unitRows.size;
      unlinkedToggle.indeterminate = shown > 0 && shown < unitRows.size;
      unlinkedCount.textContent = `${count} unlinked`;
      unlinkedRow.hidden = !unitRows.size;
    }

    function memberRow(member) {
      const row = element("div", "component-row");
      const name = element("button", "component-name", member.name);
      name.type = "button";
      name.title = member.name;
      row.appendChild(name);
      if (isDirectNode(member)) {
        name.addEventListener("click", () => onSelect(member));
        return row;
      }
      const levels = structureDepth(member) + 1;
      const meter = depthMeter(levels, (level) => {
        onSelect(member);
        setLevel(member, level, levels);
      });
      name.addEventListener("click", () => {
        onSelect(member);
        setLevel(member, levels, levels);
      });
      switches.set(member, { meter, levels });
      row.appendChild(meter.element);
      return row;
    }

    // Unit head, titling the depth column over a unit with a component, then
    // its members.
    function unitGroup(unit, members, unlinked) {
      const head = element("div", "component-unit");
      const title = element("span", "component-unit-name", unit || "No unit");
      title.title = unit || "On no compute unit";
      head.appendChild(title);
      const rows = [];
      const body = members.map((member) => {
        const row = memberRow(member);
        if (unlinked.has(member)) rows.push(row);
        return row;
      });
      if (members.some((member) => !isDirectNode(member)))
        head.appendChild(element("span", "depth-head", "Depth"));
      if (rows.length) unitRows.set(unit, rows);
      const box = element("div", "component-group");
      box.append(head, ...body);
      return box;
    }

    function render(root) {
      switches = new Map();
      unitRows = new Map();
      const unlinked = new Set(unlinkedNodes(root));
      list.replaceChildren(
        ...componentGroups(root).map(({ unit, members }) =>
          unitGroup(unit, members, unlinked),
        ),
      );
      const deepest = Math.max(
        MIN_COLUMN_STEPS,
        ...[...switches.values()].map(({ levels }) => levels),
      );
      group.style.setProperty("--depth-steps", deepest);
      mark();
    }

    const reload = () =>
      SD.NamespaceTree.loadStructure(config.dataBase, store.get("mode"))
        .then(render)
        .catch((error) => console.warn("explore depth:", error));
    store.onChange("mode", reload);
    store.onChange("depth", mark);
    store.onChange("unlinked", mark);
    reload();
    return group;
  }

  depthSelector.parseUnits = parseUnits;
  depthSelector.formatUnits = formatUnits;
  depthSelector.hiddenNodes = hiddenNodes;
  depthSelector.revealed = revealed;
  depthSelector.levelLabel = levelLabel;
  depthSelector.structureDepth = structureDepth;
  depthSelector.parseDepths = parseDepths;
  depthSelector.formatDepths = formatDepths;
  depthSelector.levelOf = levelOf;
  depthSelector.defaultLevel = defaultLevel;
  depthSelector.unlinkedNodes = unlinkedNodes;
  depthSelector.componentGroups = componentGroups;
  explore.depthSelector = depthSelector;
})();
