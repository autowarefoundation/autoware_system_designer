// Building blocks the activities share: elements, side-panel sections and
// lists, and controls bound to the workbench selection.
(function () {
  const SD = window.SD;

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  // Side-panel group under a title.
  function section(title, ...children) {
    const group = element("div", "panel-group");
    group.appendChild(element("div", "panel-section-title", title));
    group.append(...children);
    return group;
  }

  // Divides a side-panel slot or a side pane in two blocks: `top` keeps its place, `scroll`
  // below it takes the height left and scrolls. The lower block shows while
  // it holds a shown child.
  function sideSplit(side) {
    side.classList.add("side-split");
    const top = element("div", "side-split-top");
    const scroll = element("div", "side-split-scroll");
    side.append(top, scroll);
    return { top, scroll };
  }

  // Two panes stacked in `parent` with a divider between them: dragging the
  // divider, or an arrow key on it, sets the upper pane's share of the
  // height, kept as the viewer preference `key`. A pane alone, the other
  // hidden, takes the whole height and the divider hides.
  function stackSplit(parent, key, initialShare = 0.5) {
    const MIN_PANE = 60;
    const KEY_STEP = 0.05;
    parent.classList.add("stack-split");
    const upper = element("div", "stack-split-pane");
    const divider = element("div", "stack-split-divider");
    const lower = element("div", "stack-split-pane");
    divider.tabIndex = 0;
    divider.setAttribute("role", "separator");
    divider.setAttribute("aria-orientation", "horizontal");
    divider.title = "Drag to resize";
    parent.append(upper, divider, lower);

    let share = parseFloat(SD.storage.get(key));
    if (!(share > 0 && share < 1)) share = initialShare;
    function apply(value) {
      share = Math.min(Math.max(value, 0.05), 0.95);
      upper.style.flexGrow = String(share);
      lower.style.flexGrow = String(1 - share);
      divider.setAttribute("aria-valuenow", String(Math.round(share * 100)));
    }
    const save = () => SD.storage.set(key, share.toFixed(3));
    apply(share);

    let start = null;
    divider.addEventListener("mousedown", (e) => {
      const total =
        upper.getBoundingClientRect().height +
        lower.getBoundingClientRect().height;
      if (total <= 0) return;
      start = {
        y: e.clientY,
        height: upper.getBoundingClientRect().height,
        total,
      };
      divider.classList.add("resizing");
      document.body.classList.add("resizing-rows");
      e.preventDefault();
    });
    document.addEventListener("mousemove", (e) => {
      if (!start) return;
      const height = Math.min(
        Math.max(start.height + e.clientY - start.y, MIN_PANE),
        start.total - MIN_PANE,
      );
      apply(height / start.total);
    });
    document.addEventListener("mouseup", () => {
      if (!start) return;
      start = null;
      divider.classList.remove("resizing");
      document.body.classList.remove("resizing-rows");
      save();
    });
    divider.addEventListener("keydown", (e) => {
      const step = { ArrowUp: -KEY_STEP, ArrowDown: KEY_STEP }[e.key];
      if (!step) return;
      apply(share + step);
      save();
      e.preventDefault();
    });
    return { upper, lower };
  }

  // Single-choice list of [value, label] pairs; `onSelect(value)` runs on a click, `mark` shows the choice.
  function list(items, onSelect) {
    const group = element("div", "panel-list");
    items.forEach(([value, label]) => {
      const item = element("button", "panel-list-item", label);
      item.type = "button";
      item.dataset.value = value;
      item.addEventListener("click", () => onSelect(value));
      group.appendChild(item);
    });
    return {
      element: group,
      mark(value) {
        group.querySelectorAll(".panel-list-item").forEach((item) => {
          item.classList.toggle("active", item.dataset.value === value);
        });
      },
    };
  }

  // Select mirroring the store key `key`; options are [value, label] pairs.
  function boundSelect(key, options) {
    const select = document.createElement("select");
    setOptions(select, options);
    select.value = SD.store.get(key);
    select.addEventListener("change", () => SD.store.set(key, select.value));
    SD.store.onChange(key, (value) => {
      select.value = value;
    });
    return select;
  }

  function setOptions(select, options) {
    select.replaceChildren(
      ...options.map(([value, label]) => {
        const opt = element("option", "", label);
        opt.value = value;
        return opt;
      }),
    );
  }

  // Labelled side-panel field around `control`.
  function field(label, control) {
    const wrapper = element("label", "panel-field", label);
    wrapper.appendChild(control);
    return wrapper;
  }

  // Segmented switch over [value, label] pairs; `onSelect(value)` runs on a click.
  function segmented(options, onSelect) {
    const group = element("div", "segmented");
    options.forEach(([value, label]) => {
      const button = element("button", "", label);
      button.type = "button";
      button.dataset.value = value;
      button.addEventListener("click", () => onSelect(value));
      group.appendChild(button);
    });
    return {
      element: group,
      mark(value) {
        group.querySelectorAll("button").forEach((button) => {
          button.classList.toggle("active", button.dataset.value === value);
        });
      },
    };
  }

  function copyButton(text) {
    const button = element("button", "copy-btn", "Copy");
    button.type = "button";
    button.title = text;
    button.addEventListener("click", () => {
      navigator.clipboard?.writeText(text).then(() => {
        button.textContent = "Copied";
        button.classList.add("copied");
        setTimeout(() => {
          button.textContent = "Copy";
          button.classList.remove("copied");
        }, 1500);
      });
    });
    return button;
  }

  // Overlay of a canvas while its drawing loads: the studio mark with its
  // boxes lit in turn, and `text`, set again through `.diagram-loading-text`.
  // The mark's frames, one per lit box, take turns by an opacity animation,
  // which the compositor runs while a layout holds the main thread.
  function loadingOverlay(text) {
    const overlay = element("div", "diagram-loading");
    const template = document.getElementById("loading-mark");
    if (template) {
      const mark = element("div", "loading-mark");
      mark.appendChild(template.content.cloneNode(true));
      overlay.appendChild(mark);
    }
    overlay.appendChild(element("div", "diagram-loading-text", text));
    return overlay;
  }

  SD.widgets = {
    element,
    loadingOverlay,
    section,
    sideSplit,
    stackSplit,
    list,
    boundSelect,
    setOptions,
    field,
    segmented,
    copyButton,
  };
})();
