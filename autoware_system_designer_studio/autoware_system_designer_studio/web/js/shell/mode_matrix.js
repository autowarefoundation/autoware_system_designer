// Mode and debug level selector of the top bar: the shown pair as a button,
// and in its popover a matrix of the modes by the debug levels. A cell is
// offered where the mode runs at the level, at or below the one it was built
// at, which the cell marks. Below the modes, each level's column states what
// the level runs. While a launch holds the mode, only the row of the held mode
// stays selectable.
(function () {
  const SD = window.SD;

  const el = (id) => document.getElementById(id);

  function node(tag, className, text) {
    const item = document.createElement(tag);
    if (className) item.className = className;
    if (text !== undefined) item.textContent = text;
    return item;
  }

  let config = null;
  let button = null;
  let matrix = null;
  // Title of the rows a launch holds, else "".
  let heldTitle = "";

  // What each debug level runs, one matrix row per effect.
  const EFFECTS = [
    {
      label: "Debug nodes",
      title: "Nodes whose removal never changes the system behavior",
      runs: { off: false, local: true, full: true },
    },
    {
      label: "Debug topics over bridges",
      title: "Domain bridges carry the connections of debug outputs",
      runs: { off: false, local: false, full: true },
    },
  ];

  const levelsOf = (mode) => (config.debugLevels || {})[mode] || [];

  // Levels any mode offers, as matrix columns; none when no mode offers a choice.
  function columns() {
    const offered = new Set(config.availableModes.flatMap(levelsOf));
    const shown = SD.debugLevel.all.filter((level) => offered.has(level));
    return config.availableModes.some((mode) => levelsOf(mode).length > 1)
      ? shown
      : [];
  }

  function select(mode, level) {
    SD.store.set("mode", mode);
    const levels = levelsOf(mode);
    SD.store.set(
      "debug",
      !level || level === levels[levels.length - 1] ? "" : level,
    );
  }

  function renderButton() {
    const mode = SD.store.get("mode");
    const level = SD.debugLevel.effective();
    const parts = [node("span", "mode-matrix-mode", mode)];
    if (columns().length && level) {
      const chip = node("span", "mode-matrix-level", `debug ${level}`);
      chip.classList.toggle("lowered", SD.debugLevel.lowered());
      parts.push(chip);
    }
    el("mode-matrix-value").replaceChildren(...parts);
    button.title = heldTitle || "Select the mode and the debug level";
  }

  // Choice of one mode at one level: a radio mark and the level name; the
  // level the mode was built at carries a tag.
  function cellButton(mode, level, offered, closed, current) {
    const built = offered[offered.length - 1];
    const available = !level || offered.includes(level);
    const pick = node("button", "mode-matrix-cell");
    pick.type = "button";
    pick.disabled = closed || !available;
    pick.classList.toggle("current", current);
    if (available) {
      pick.append(
        node("span", "mode-matrix-radio"),
        node("span", "mode-matrix-cell-name", level || mode),
      );
      if (level && level === built)
        pick.appendChild(node("span", "mode-matrix-built", "built"));
    }
    pick.title = closed
      ? heldTitle
      : !available
        ? `${mode} was built at debug ${built || "full"}; a level above it does not run.`
        : level
          ? `${mode} at debug ${level}` +
            (level === built ? " (the level it was built at)" : "")
          : mode;
    pick.addEventListener("click", () => {
      select(mode, level);
      popover.close();
    });
    return pick;
  }

  // Caption of the rows below it, across the level bands.
  function captionRow(text, levels) {
    const row = node("tr", "mode-matrix-caption-row");
    row.appendChild(node("th", "mode-matrix-label mode-matrix-caption", text));
    levels.forEach(() => row.appendChild(node("td")));
    return row;
  }

  function renderMatrix() {
    const shownMode = SD.store.get("mode");
    const shownLevel = SD.debugLevel.effective();
    const levels = columns();
    const table = node("table", "mode-matrix-table");
    const filler = () => node("th", "mode-matrix-label");

    if (levels.length) {
      // Each level is one shaded column band, from its heading down to what it runs.
      const cols = node("colgroup");
      cols.appendChild(node("col"));
      levels.forEach(() =>
        cols.appendChild(node("col", "mode-matrix-level-col")),
      );
      table.appendChild(cols);

      const axis = node("tr");
      axis.appendChild(filler());
      const axisHead = node("th", "mode-matrix-axis", "Debug level");
      axisHead.colSpan = levels.length;
      axis.appendChild(axisHead);
      table.appendChild(axis);

      const head = node("tr");
      head.appendChild(
        node("th", "mode-matrix-label mode-matrix-head", "Mode"),
      );
      levels.forEach((level) =>
        head.appendChild(node("th", "mode-matrix-level-head", level)),
      );
      table.appendChild(head);
    }

    config.availableModes.forEach((mode) => {
      const row = node("tr", "mode-matrix-mode");
      const closed = !!heldTitle && mode !== shownMode;
      const offered = levelsOf(mode);
      if (levels.length) row.appendChild(node("th", "mode-matrix-label", mode));
      (levels.length ? levels : [null]).forEach((level) => {
        const cell = node("td");
        cell.appendChild(
          cellButton(
            mode,
            level,
            offered,
            closed,
            mode === shownMode && (!level || level === shownLevel),
          ),
        );
        row.appendChild(cell);
      });
      table.appendChild(row);
    });

    // What each level runs, under the choices.
    if (levels.length) {
      table.appendChild(captionRow("Runs", levels));
      EFFECTS.forEach((effect) => {
        const row = node("tr", "mode-matrix-effect");
        const label = node("th", "mode-matrix-label", effect.label);
        label.title = effect.title;
        row.appendChild(label);
        levels.forEach((level) => {
          const runs = effect.runs[level];
          const mark = node("span", "mode-matrix-mark", runs ? "✓" : "✕");
          mark.classList.add(runs ? "on" : "off");
          mark.title = `${effect.label} ${runs ? "run" : "do not run"} at ${level}`;
          const cell = node("td");
          cell.appendChild(mark);
          row.appendChild(cell);
        });
        table.appendChild(row);
      });
    }

    matrix.replaceChildren(table);
  }

  let popover = null;

  function init(workbenchConfig) {
    config = workbenchConfig;
    button = el("mode-matrix-button");
    matrix = el("mode-matrix");
    popover = SD.popover(button, matrix, {
      onOpen() {
        matrix.style.left = `${button.getBoundingClientRect().left}px`;
        renderMatrix();
      },
    });
    ["mode", "debug"].forEach((key) =>
      SD.store.onChange(key, () => {
        renderButton();
        if (popover.isOpen()) renderMatrix();
      }),
    );
    renderButton();
  }

  // `title` names the launch holding the mode, empty once released.
  function hold(title) {
    heldTitle = title;
    renderButton();
    if (popover?.isOpen()) renderMatrix();
  }

  SD.modeMatrix = { init, hold };
})();
