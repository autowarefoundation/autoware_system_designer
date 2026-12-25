// Explore: entity search over the mode's namespace tree, a path several
// entities share listing each of them; a hit is located on the diagram
// through `onLocate(uniqueId)`. The diagram of `host` fades what the words
// typed do not match, and the topics, message types and compute units it
// keeps are listed under the entities; a click on one searches for it.
(function () {
  const SD = window.SD;
  const { element, section } = SD.widgets;
  const explore = (SD.activities.explore ||= {});

  const KEPT_GROUPS = [
    ["topics", "Topics"],
    ["types", "Types"],
    ["units", "Units"],
  ];

  function entitySearch(config, store, onLocate, host) {
    const input = element("input", "panel-search");
    input.type = "search";
    input.placeholder = "Name, topic, type, unit";
    input.setAttribute("aria-label", "Search by name, topic, type or unit");
    const summary = element("div", "panel-hint");
    const tree = element("div", "ns-tree");
    const kept = element("div", "search-kept");
    const results = element("div", "search-results");
    results.hidden = true;
    results.append(summary, tree, kept);
    // What the diagram keeps with the words typed, null while it filters none.
    let matches = null;

    function search(text) {
      input.value = text;
      host.setFilter(text);
      render();
    }

    function renderKept() {
      kept.replaceChildren();
      KEPT_GROUPS.forEach(([key, title]) => {
        const values = matches?.[key] || [];
        if (!values.length) return;
        const list = element("div", "panel-list");
        values.forEach((value) => {
          const item = element("button", "panel-list-item", value);
          item.type = "button";
          item.title = value;
          item.addEventListener("click", () => search(value));
          list.appendChild(item);
        });
        kept.append(
          element("div", "search-kept-title", `${title} (${values.length})`),
          list,
        );
      });
      return kept.childElementCount > 0;
    }
    const group = section("Search", input);

    let root = null;
    let selectedPath = "";
    let selectedKey = "";

    function render() {
      const query = input.value.trim();
      results.hidden = !query;
      if (!query) return;
      if (!root) {
        summary.textContent = "Loading…";
        tree.replaceChildren();
        kept.replaceChildren();
        return;
      }
      const count = SD.NamespaceTree.render(tree, root, {
        query,
        selectedPath,
        selectedKey,
        onToggle: render,
        onSelect(node) {
          selectedPath = node.path;
          selectedKey = "";
          render();
          const entity = node.entities[0];
          if (entity) onLocate(String(entity.unique_id));
        },
        onSelectEntity(entity, node) {
          selectedPath = node.path;
          selectedKey = SD.NamespaceTree.entityKey(entity);
          render();
          onLocate(String(entity.unique_id));
        },
      });
      const listed = renderKept();
      summary.textContent = [
        count
          ? `${count} match${count > 1 ? "es" : ""}`
          : listed
            ? ""
            : "No matches",
        matches ? `${matches.boxes} boxes, ${matches.links} links lit` : "",
      ]
        .filter(Boolean)
        .join(" · ");
    }

    async function loadMode() {
      root = null;
      render();
      const data = await SD.NamespaceTree.loadStructure(
        config.dataBase,
        store.get("mode"),
      );
      root = SD.NamespaceTree.build(SD.NamespaceTree.entities(data));
      render();
    }

    input.addEventListener("input", () => search(input.value));
    input.addEventListener("keydown", (e) => {
      if (e.key === "Escape") search("");
    });
    host.onFilter((found) => {
      matches = found;
      render();
    });
    const reload = () =>
      loadMode().catch((error) => console.warn("explore search:", error));
    store.onChange("mode", reload);
    reload();
    // `element` holds the search field, `results` the matches.
    return { element: group, results };
  }

  explore.entitySearch = entitySearch;
})();
