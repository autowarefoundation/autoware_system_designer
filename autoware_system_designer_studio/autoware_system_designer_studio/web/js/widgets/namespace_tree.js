// Namespace tree of a mode's system structure: one tree entry per path segment,
// each carrying the entities (nodes, modules) whose path ends there. Explore
// search and the Monitor panel draw their entity lists with it.
(function () {
  const SD = window.SD;

  // Mode's system structure, shared with the diagram modules through the page
  // data global; its entity keys are indexed on first load. A structure the
  // studio could not load is none.
  async function loadStructure(dataBase, mode) {
    let data = window[DiagramBase.DATA_GLOBAL]?.[mode];
    if (!data) {
      await DiagramBase.loadScript(`${dataBase}${mode}.js`);
      data = window[DiagramBase.DATA_GLOBAL]?.[mode] || null;
    }
    if (data?.load_error) return null;
    if (data) indexKeys(mode, data);
    return data;
  }

  // Entities with a path, in design order; the system root is left out.
  function entities(root) {
    const list = [];
    const walk = (instance) => {
      (instance.children || []).forEach((child) => {
        if (child.path && child.unique_id) list.push(child);
        walk(child);
      });
    };
    if (root) walk(root);
    return list;
  }

  // Runtime path of an entity: its path, with a node's name appended when the
  // path ends elsewhere (a node placed at a module's own path).
  function entityPath(entity) {
    if (entity.entity_type !== "node") return entity.path;
    const last = entity.path.split("/").filter(Boolean).pop();
    return last === entity.name ? entity.path : `${entity.path}/${entity.name}`;
  }

  // Mode -> its structure's index: unique id -> key of the entities whose
  // path others share, and -> compute unit of every entity; diagrams hand
  // back copies, so the id names the entity.
  const indexes = new Map();
  // Mode of the structure loaded last.
  let loadedMode = null;

  // Indexes the keys of the entities of `mode`'s structure `root` whose path
  // another entity shares: the path, then `@` and the compute unit of the
  // top-level entity holding it.
  function indexKeys(mode, root) {
    loadedMode = mode;
    if (indexes.get(mode)?.root === root) return;
    const keys = new Map();
    const units = new Map();
    const byPath = new Map();
    const walk = (instance, unit) => {
      (instance.children || []).forEach((child) => {
        const childUnit = unit ?? child.compute_unit ?? "";
        if (child.unique_id) units.set(String(child.unique_id), childUnit);
        if (child.path && child.unique_id) {
          const path = entityPath(child);
          if (!byPath.has(path)) byPath.set(path, []);
          byPath.get(path).push([child, childUnit]);
        }
        walk(child, childUnit);
      });
    };
    walk(root, null);
    byPath.forEach((shared, path) => {
      if (shared.length < 2) return;
      shared.forEach(([entity, unit]) =>
        keys.set(String(entity.unique_id), `${path}@${unit || "-"}`),
      );
    });
    indexes.set(mode, { root, keys, units });
  }

  // Index of `mode`, by default the store's mode, else the mode loaded last.
  function indexOf(mode) {
    return indexes.get(mode ?? SD.store?.get("mode") ?? loadedMode);
  }

  // Compute unit of the top-level entity holding `entity` in `mode`'s
  // structure; empty on none.
  function entityUnit(entity, mode) {
    return indexOf(mode)?.units.get(String(entity.unique_id)) || "";
  }

  // Key naming an entity across activities: its runtime path, made unique by
  // the compute unit where several entities of `mode`'s structure share the
  // path.
  function entityKey(entity, mode) {
    return (
      indexOf(mode)?.keys.get(String(entity.unique_id)) ?? entityPath(entity)
    );
  }

  // { segment, path, entities[], children: Map } rooted at "/".
  function build(entityList) {
    const root = { segment: "/", path: "/", entities: [], children: new Map() };
    entityList.forEach((entity) => {
      let node = root;
      entity.path
        .split("/")
        .filter(Boolean)
        .forEach((segment) => {
          if (!node.children.has(segment)) {
            const path =
              node.path === "/" ? `/${segment}` : `${node.path}/${segment}`;
            node.children.set(segment, {
              segment,
              path,
              entities: [],
              children: new Map(),
            });
          }
          node = node.children.get(segment);
        });
      node.entities.push(entity);
    });
    return root;
  }

  function matches(node, query) {
    return node.segment.toLowerCase().includes(query);
  }

  // Entries that match `query` and their ancestors; every entry when the query is empty.
  function visiblePaths(root, query) {
    const visible = new Set();
    const visit = (node, ancestors) => {
      const chain = [...ancestors, node.path];
      if (!query || matches(node, query))
        chain.forEach((path) => visible.add(path));
      node.children.forEach((child) => visit(child, chain));
    };
    root.children.forEach((child) => visit(child, []));
    return visible;
  }

  /**
   * Renders the tree into `container`.
   * options: query, expanded (Set of open paths), selectedPath, onSelect(node),
   * onToggle(node) after a fold or unfold, selectable(node) whether a click on
   * the row selects it (default: it carries an entity), decorate(node, rowElement),
   * onSelectEntity(entity, node): with it, an entry several entities share
   * lists each under it by name and compute unit, a click on one runs it, and
   * the row of the entity keyed `selectedKey` is marked
   * Returns the number of rendered entries that match the query.
   */
  function render(container, root, options = {}) {
    const query = (options.query || "").trim().toLowerCase();
    const visible = visiblePaths(root, query);
    const expanded = options.expanded || new Set();
    // Entries that list their entities each on a row of its own.
    const listsEntities = (node) =>
      !!options.onSelectEntity && node.entities.length > 1;
    const selectable = (node) =>
      !listsEntities(node) &&
      (options.selectable || ((n) => n.entities.length > 0))(node);
    let matchCount = 0;
    container.replaceChildren();

    const renderLevel = (parent, list, depth) => {
      Array.from(parent.children.values())
        .sort((a, b) => a.segment.localeCompare(b.segment))
        .forEach((node) => {
          if (!visible.has(node.path)) return;
          const hit = !!query && matches(node, query);
          if (hit) matchCount += 1;
          const hasChildren =
            listsEntities(node) ||
            Array.from(node.children.values()).some((c) => visible.has(c.path));
          const open = !!query || expanded.has(node.path);

          const row = document.createElement("div");
          row.className = "ns-row";
          row.style.paddingLeft = `${depth * 14 + 4}px`;
          row.classList.toggle(
            "selected",
            !listsEntities(node) && node.path === options.selectedPath,
          );
          row.classList.toggle("has-entity", node.entities.length > 0);
          row.title = node.path;

          // The twisty folds; the rest of the row selects. A row that is not
          // selectable folds from anywhere.
          const toggle = () => {
            if (expanded.has(node.path)) expanded.delete(node.path);
            else expanded.add(node.path);
          };
          const twisty = document.createElement("span");
          twisty.className = "ns-twisty";
          twisty.textContent = hasChildren ? (open ? "▾" : "▸") : "";
          if (hasChildren) {
            twisty.addEventListener("click", (event) => {
              event.stopPropagation();
              toggle();
              options.onToggle?.(node);
            });
          }
          row.appendChild(twisty);

          const kind = node.entities[0]?.entity_type || "namespace";
          const label = document.createElement("span");
          label.className = `ns-label ns-${kind}`;
          label.textContent = node.segment;
          if (hit) label.classList.add("match");
          row.appendChild(label);
          options.decorate?.(node, row);

          row.addEventListener("click", () => {
            if (hasChildren && !selectable(node)) {
              toggle();
              options.onToggle?.(node);
            }
            if (!listsEntities(node)) options.onSelect?.(node);
          });
          list.appendChild(row);
          if (!open) return;
          if (listsEntities(node))
            node.entities.forEach((entity) =>
              list.appendChild(entityRow(node, entity, depth + 1)),
            );
          if (hasChildren) renderLevel(node, list, depth + 1);
        });
    };
    // Row of one of the entities an entry lists.
    const entityRow = (node, entity, depth) => {
      const row = document.createElement("div");
      row.className = "ns-row ns-entity-row";
      row.style.paddingLeft = `${depth * 14 + 4}px`;
      row.classList.toggle(
        "selected",
        !!options.selectedKey && entityKey(entity) === options.selectedKey,
      );
      const unit = entityUnit(entity);
      row.title = `${entity.name} · ${unit || "no compute unit"}`;
      const twisty = document.createElement("span");
      twisty.className = "ns-twisty";
      const label = document.createElement("span");
      label.className = `ns-label ns-${entity.entity_type || "namespace"}`;
      label.textContent = entity.name;
      const tag = document.createElement("span");
      tag.className = "ns-unit";
      tag.textContent = unit || "no unit";
      row.append(twisty, label, tag);
      row.addEventListener("click", () => options.onSelectEntity(entity, node));
      return row;
    };

    renderLevel(root, container, 0);
    return matchCount;
  }

  // Depth of the entries a tree lists closed, everything beneath them open:
  // the top entries, or the children of a lone top entry, which is open.
  // `tops` is the number of top entries.
  function foldDepth(tops) {
    return tops === 1 ? 1 : 0;
  }

  // Entities of a subsystem's launching side, by the prefix of their id.
  const SYSTEM_LAUNCH_ID = "system_launch:";
  const EXTERNAL_CONTAINER_ID = "external_container:";
  const systemLaunch = (entity) =>
    String(entity.unique_id || "").startsWith(SYSTEM_LAUNCH_ID);
  const launchingSide = (entity) =>
    systemLaunch(entity) ||
    String(entity.unique_id || "").startsWith(EXTERNAL_CONTAINER_ID);

  // Fills `expanded` with the paths a tree starts open with. A top entry of
  // the launching side is no top entry of the design: it is listed closed and
  // left out of their number.
  function expandInitial(root, expanded) {
    expanded.clear();
    const aside = (node) => node.entities.some(launchingSide);
    const tops = Array.from(root.children.values());
    const fold = foldDepth(tops.filter((node) => !aside(node)).length);
    const walk = (node, depth, closed) => {
      if (depth !== closed) expanded.add(node.path);
      node.children.forEach((child) => walk(child, depth + 1, closed));
    };
    tops.forEach((node) => walk(node, 0, aside(node) ? 0 : fold));
  }

  SD.NamespaceTree = {
    loadStructure,
    entities,
    entityPath,
    entityUnit,
    entityKey,
    build,
    render,
    foldDepth,
    expandInitial,
    systemLaunch,
    launchingSide,
  };
})();
