// Explore: the top-level entities of the mode's structure listed per compute
// unit, each component with its own depth switch, for the diagrams that draw
// the design hierarchy cut at a level. Level 1 draws a component as a closed
// box, its deepest level down to the nodes. The store's `depth` holds the
// levels above 1 as `name:level` pairs; a click on a component's name opens
// it to its deepest level and selects it. Direct nodes, the top-level
// entities without an inside, carry no switch; the store's `unlinked` shows
// those that no link joins, hidden otherwise.
(function () {
  const SD = window.SD;
  const { element, section, segmented } = SD.widgets;
  const explore = (SD.activities.explore ||= {});

  const DEFAULT_LEVEL = 1;
  const SHOW = "show";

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

  // Store value of `depths`; the default level is left out.
  function formatDepths(depths) {
    return [...depths]
      .filter(([, level]) => level > DEFAULT_LEVEL)
      .map(([name, level]) => `${name}:${level}`)
      .join(",");
  }

  // Level `depths` gives `instance`, the default without an entry.
  function levelOf(depths, instance) {
    return depths.get(instance?.name) ?? DEFAULT_LEVEL;
  }

  const isDirectNode = (instance) => !instance?.children?.length;

  // Direct nodes of `root` with no port on a link.
  function unlinkedNodes(root) {
    const linked = new Set();
    (root?.links || []).forEach((link) => {
      linked.add(String(link.from_port?.unique_id));
      linked.add(String(link.to_port?.unique_id));
    });
    const isLinked = (node) =>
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

  // `onSelect(component)` runs on a click on a name, ahead of the depth change.
  function depthSelector(config, store, onSelect) {
    const toggle = element("input");
    toggle.type = "checkbox";
    const toggleRow = element("label", "panel-check");
    toggleRow.append(toggle, "Unlinked direct nodes");
    toggle.addEventListener("change", () =>
      store.set("unlinked", toggle.checked ? SHOW : ""),
    );
    const list = element("div", "component-list");
    const group = section("Components", toggleRow, list);
    // Component -> its switch, and the rows of the unlinked direct nodes.
    let switches = new Map();
    let unlinkedRows = [];

    function setLevel(component, level) {
      const depths = parseDepths(store.get("depth"));
      depths.set(component.name, level);
      store.set("depth", formatDepths(depths));
    }

    function mark() {
      const depths = parseDepths(store.get("depth"));
      switches.forEach(({ switcher, levels }, component) =>
        switcher.mark(String(Math.min(levelOf(depths, component), levels))),
      );
      const hidden = store.get("unlinked") !== SHOW;
      toggle.checked = !hidden;
      unlinkedRows.forEach((row) => {
        row.classList.toggle("muted", hidden);
        row.querySelector("button").disabled = hidden;
      });
    }

    function memberRow(member, unlinked) {
      const row = element("div", "component-row");
      const name = element("button", "component-name", member.name);
      name.type = "button";
      name.title = member.name;
      row.appendChild(name);
      if (isDirectNode(member)) {
        name.addEventListener("click", () => onSelect(member));
        if (unlinked.has(member)) unlinkedRows.push(row);
        return row;
      }
      const levels = structureDepth(member) + 1;
      const switcher = segmented(
        Array.from({ length: levels }, (_, i) => [
          String(i + 1),
          String(i + 1),
        ]),
        (value) => setLevel(member, parseInt(value, 10)),
      );
      switcher.element.classList.add("depth-levels");
      name.addEventListener("click", () => {
        onSelect(member);
        setLevel(member, levels);
      });
      switches.set(member, { switcher, levels });
      row.appendChild(switcher.element);
      return row;
    }

    function render(root) {
      switches = new Map();
      unlinkedRows = [];
      const unlinked = new Set(unlinkedNodes(root));
      toggleRow.hidden = !unlinked.size;
      list.replaceChildren(
        ...componentGroups(root).flatMap(({ unit, members }) => [
          ...(unit ? [element("div", "component-unit", unit)] : []),
          ...members.map((member) => memberRow(member, unlinked)),
        ]),
      );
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

  depthSelector.SHOW = SHOW;
  depthSelector.structureDepth = structureDepth;
  depthSelector.parseDepths = parseDepths;
  depthSelector.formatDepths = formatDepths;
  depthSelector.levelOf = levelOf;
  depthSelector.unlinkedNodes = unlinkedNodes;
  depthSelector.componentGroups = componentGroups;
  explore.depthSelector = depthSelector;
})();
