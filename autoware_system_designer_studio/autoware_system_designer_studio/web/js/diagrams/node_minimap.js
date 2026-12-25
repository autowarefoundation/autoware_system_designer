// Minimap of a node diagram: the whole scene at a small size in a corner of
// the diagram's surface, with the part the viewport shows framed. A press or
// a drag on it centres the viewport there. It hides while the viewport shows
// nearly the whole drawing.
(function () {
  "use strict";

  const SD = (window.SD = window.SD || {});

  // Largest size of the map, in px.
  const MAP_WIDTH = 200;
  const MAP_HEIGHT = 140;
  // Share of the drawing's longer side in the viewport from which the map
  // hides.
  const WHOLE_SHARE = 0.9;
  // Least size of the frame, in px.
  const MIN_FRAME_PX = 4;

  // Map of `scene` on `surface`. `onMove(x, y)` takes the scene point to
  // centre the viewport on.
  function minimap(surface, scene, { fontFamily, onMove }) {
    const { x, y, width, height } = scene.bounds;
    const k = Math.min(MAP_WIDTH / width, MAP_HEIGHT / height);
    const size = {
      width: Math.max(1, Math.round(width * k)),
      height: Math.max(1, Math.round(height * k)),
    };
    const map = document.createElement("div");
    map.className = "node-minimap";
    map.style.width = `${size.width}px`;
    map.style.height = `${size.height}px`;
    map.hidden = true;
    surface.appendChild(map);
    const renderer = SD.nodeRenderers.canvas(map, scene, {
      fontFamily,
      labels: false,
    });
    const frame = document.createElement("div");
    frame.className = "node-minimap-view";
    map.appendChild(frame);

    const paint = () => renderer.draw({ k, x: -x * k, y: -y * k, ...size });

    let pressed = false;
    const move = (event) => {
      const rect = map.getBoundingClientRect();
      onMove(
        x + (event.clientX - rect.left) / k,
        y + (event.clientY - rect.top) / k,
      );
    };
    const onDrag = (event) => {
      if (pressed) move(event);
    };
    const onRelease = () => {
      pressed = false;
    };
    map.addEventListener("mousedown", (event) => {
      event.preventDefault();
      event.stopPropagation();
      pressed = true;
      move(event);
    });
    // A click or a wheel turn on the map stays off the diagram under it.
    ["click", "dblclick", "wheel", "mousemove"].forEach((type) =>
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
        if (map.hidden && !hide) {
          map.hidden = false;
          paint();
        }
        map.hidden = hide;
        if (hide) return;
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
        renderer.destroy();
        map.remove();
      },
    };
  }

  SD.nodeMinimap = minimap;
})();
