// Minimap of a node diagram: the whole scene at a small size in a corner of
// the diagram's surface, with the part the viewport shows framed. A press or
// a drag on it centres the viewport there. Its size follows the surface, down
// to a least one. It hides while the viewport shows nearly the whole drawing.
(function () {
  "use strict";

  const SD = (window.SD = window.SD || {});

  // Share of the width and of the height of the surface the map fits in, and
  // the least room it fits in, in px.
  const MAP_SHARE = 0.22;
  const MIN_WIDTH = 160;
  const MIN_HEIGHT = 112;
  // Share of the drawing's longer side in the viewport from which the map
  // hides.
  const WHOLE_SHARE = 0.9;
  // Least size of the frame, in px.
  const MIN_FRAME_PX = 4;

  // Scale and size of the map of a drawing of `bounds` on a surface of the
  // size of `view`.
  function fit(bounds, view) {
    const k = Math.min(
      Math.max(MIN_WIDTH, view.width * MAP_SHARE) / bounds.width,
      Math.max(MIN_HEIGHT, view.height * MAP_SHARE) / bounds.height,
    );
    return {
      k,
      width: Math.max(1, Math.round(bounds.width * k)),
      height: Math.max(1, Math.round(bounds.height * k)),
    };
  }

  // Map of `scene` on `surface`. `onMove(x, y)` takes the scene point to
  // centre the viewport on.
  function minimap(surface, scene, { fontFamily, onMove }) {
    const { x, y, width, height } = scene.bounds;
    let size = { k: 0, width: 0, height: 0 };
    const map = document.createElement("div");
    map.className = "node-minimap";
    map.hidden = true;
    surface.appendChild(map);
    const renderer = SD.nodeRenderers.canvas(map, scene, {
      fontFamily,
      labels: false,
    });
    const frame = document.createElement("div");
    frame.className = "node-minimap-view";
    map.appendChild(frame);

    const paint = () => {
      if (!map.hidden)
        renderer.draw({ ...size, x: -x * size.k, y: -y * size.k });
    };

    let pressed = false;
    const move = (event) => {
      const rect = map.getBoundingClientRect();
      onMove(
        x + (event.clientX - rect.left) / size.k,
        y + (event.clientY - rect.top) / size.k,
      );
    };
    const onDrag = (event) => {
      if (pressed) move(event);
    };
    // A press on the map released over the diagram ends in a click on the
    // surface, which is dropped: it belongs to the map's drag.
    let released = false;
    const onRelease = () => {
      released = pressed;
      pressed = false;
    };
    const onPress = () => {
      released = false;
    };
    const onSurfaceClick = (event) => {
      if (!released) return;
      released = false;
      event.stopImmediatePropagation();
    };
    window.addEventListener("mousedown", onPress, true);
    surface.addEventListener("click", onSurfaceClick, true);
    map.addEventListener("mousedown", (event) => {
      event.preventDefault();
      event.stopPropagation();
      pressed = true;
      move(event);
    });
    // A click or a wheel turn on the map stays off the diagram under it. A
    // pointer move passes on: the drags of the map and of the diagram follow
    // it on the window.
    ["click", "dblclick", "wheel"].forEach((type) =>
      map.addEventListener(type, (event) => event.stopPropagation()),
    );
    window.addEventListener("mousemove", onDrag);
    window.addEventListener("mouseup", onRelease);

    return {
      // Draws the scene again, after a change of its paint.
      paint,

      // Frames the part of the drawing `view` shows ({x, y, k} of the
      // transform and the width and height of the viewport).
      update(view) {
        const share = Math.min(
          view.width / (width * view.k),
          view.height / (height * view.k),
        );
        const hide = share >= WHOLE_SHARE;
        const shown = map.hidden && !hide;
        map.hidden = hide;
        if (hide) return;
        const next = fit(scene.bounds, view);
        const resized = next.k !== size.k;
        if (resized) {
          size = next;
          map.style.width = `${size.width}px`;
          map.style.height = `${size.height}px`;
        }
        if (shown || resized) paint();
        const { k } = size;
        const left = Math.max(0, (-view.x / view.k - x) * k);
        const top = Math.max(0, (-view.y / view.k - y) * k);
        const right = Math.min(
          size.width,
          ((view.width - view.x) / view.k - x) * k,
        );
        const bottom = Math.min(
          size.height,
          ((view.height - view.y) / view.k - y) * k,
        );
        frame.style.left = `${left}px`;
        frame.style.top = `${top}px`;
        frame.style.width = `${Math.max(MIN_FRAME_PX, right - left)}px`;
        frame.style.height = `${Math.max(MIN_FRAME_PX, bottom - top)}px`;
      },

      destroy() {
        window.removeEventListener("mousemove", onDrag);
        window.removeEventListener("mouseup", onRelease);
        window.removeEventListener("mousedown", onPress, true);
        surface.removeEventListener("click", onSurfaceClick, true);
        renderer.destroy();
        map.remove();
      },
    };
  }

  SD.nodeMinimap = minimap;
  SD.nodeMinimap.fit = fit;
})();
