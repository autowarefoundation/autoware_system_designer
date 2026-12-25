// Link load: the bit rates a system measurement gives the outputs of a mode,
// and the log width and shade scales and legends diagrams draw a bit rate
// with. A shade is the `--load-<n>` colour of the decade nearest the rate,
// which reads at any zoom. The load
// feed is a Map of output key (`<node path>|<topic>`, as `LatencySource` keys
// the outputs of a measurement) to bit/s; a diagram takes it beside the
// system structure, which stays as exported. On the log scale a diagram gives
// its own least width and step per decade; an unknown rate has no width of
// its own.
(function () {
  const SD = window.SD;
  const NS = "http://www.w3.org/2000/svg";

  // Bit rates at the ends of the width scale, and the levels between them.
  const FLOOR = 1e4;
  const LEVELS = 6;
  // Bit rates the legend draws, one per level above the floor.
  const LEGEND_RATES = [1e5, 1e6, 1e7, 1e8, 1e9, 1e10];

  const rate = (value) =>
    typeof value === "number" && value >= 0 ? value : null;

  const outputKey = (node, topic) => `${node}|${topic}`;

  // Short label of a bit rate in bits/s: "10G", "500k"; empty without one.
  function formatBitrate(bitrate) {
    if (typeof bitrate !== "number" || !(bitrate > 0)) return "";
    const steps = [
      [1e9, "G"],
      [1e6, "M"],
      [1e3, "k"],
    ];
    for (const [scale, unit] of steps) {
      if (bitrate >= scale)
        return `${Number((bitrate / scale).toFixed(2))}${unit}`;
    }
    return String(bitrate);
  }

  // Bit rate of each output (node and topic) by a system measurement: the
  // load it put out over the window, its mean size at its rate for a record
  // without loads.
  function outputBitrates(measurement) {
    const bitrates = new Map();
    measurement.sizes.forEach((size, key) => {
      const hz = rate(measurement.outputRates.get(key));
      const sized = hz === null ? null : rate(size.mean_bytes * hz);
      const bytes = rate(size.bytes_per_s) ?? sized;
      if (bytes !== null) bitrates.set(key, Math.round(bytes * 8));
    });
    return bitrates;
  }

  // Peak bit rate of each output whose record holds one: its highest load
  // over one second of the window.
  function outputPeaks(measurement) {
    const peaks = new Map();
    measurement.sizes.forEach((size, key) => {
      const bytes = rate(size.peak_bytes_per_s);
      if (bytes !== null) peaks.set(key, Math.round(bytes * 8));
    });
    return peaks;
  }

  // Bit rate of each topic: the sum of its measured outputs.
  function topicBitrates(bitrates) {
    const topics = new Map();
    bitrates.forEach((bits, key) => {
      const topic = key.slice(key.indexOf("|") + 1);
      topics.set(topic, (topics.get(topic) || 0) + bits);
    });
    return topics;
  }

  // Level of a bit rate on the width scale, 0 at the floor and below; null for an unknown rate.
  function level(bitrate) {
    if (rate(bitrate) === null) return null;
    if (bitrate <= FLOOR) return 0;
    return Math.min(LEVELS, Math.log10(bitrate / FLOOR));
  }

  // Shade of a bit rate: its level rounded to a decade; null for an unknown rate.
  function shade(bitrate) {
    const at = level(bitrate);
    return at === null ? null : Math.round(at);
  }

  // Stroke colour of a shade, a pale line for none.
  const shadeColor = (index) =>
    index === null ? "var(--border-hover)" : `var(--load-${index})`;

  // Stroke width of a bit rate: `base` at the floor, `step` more per decade; `base` for an unknown rate.
  function width(bitrate, base, step) {
    return base + (level(bitrate) || 0) * step;
  }

  // Legend of sample lines, each a bit rate with the width it is drawn at, the highest
  // rate on top; `shaded` colours each line with the shade of its rate.
  function legendOf(samples, shaded = false) {
    const rows = [...samples].sort((a, b) => b[0] - a[0]);
    const lineW = 34;
    const heights = rows.map(([, lineWidth]) => Math.max(14, lineWidth + 4));
    const root = document.createElementNS(NS, "svg");
    root.setAttribute("class", "load-legend");
    root.setAttribute("width", lineW + 116);
    root.setAttribute(
      "height",
      heights.reduce((sum, h) => sum + h, 0),
    );
    let top = 0;
    rows.forEach(([bitrate, lineWidth], index) => {
      const y = top + heights[index] / 2;
      top += heights[index];
      const line = document.createElementNS(NS, "line");
      // The round caps of a wide line stay inside the sample's length.
      const cap = Math.min(lineWidth, lineW - 2) / 2;
      line.setAttribute("x1", 2 + cap);
      line.setAttribute("x2", Math.max(2 + cap, lineW - cap));
      line.setAttribute("y1", y);
      line.setAttribute("y2", y);
      line.setAttribute("stroke-width", lineWidth);
      line.setAttribute("class", "load-legend-line");
      if (shaded) line.style.stroke = shadeColor(shade(bitrate));
      const label = document.createElementNS(NS, "text");
      label.setAttribute("x", lineW + 8);
      label.setAttribute("y", y + 3.5);
      label.setAttribute("class", "load-legend-text");
      label.textContent = `${formatBitrate(bitrate)}bit/s`;
      root.append(line, label);
    });
    return root;
  }

  // Legend of the log width and shade scales: one sample line per decade with
  // its bit rate, its width at `zoom` times its drawn width.
  function legend(base, step, zoom = 1) {
    return legendOf(
      LEGEND_RATES.map((bitrate) => [
        bitrate,
        width(bitrate, base, step) * zoom,
      ]),
      true,
    );
  }

  // Round bit rates under `most`, the highest first: 5, 2 and 1 of each decade.
  function roundRates(most, count) {
    const rates = [];
    if (!(most > 0)) return rates;
    for (
      let decade = 10 ** Math.floor(Math.log10(most));
      rates.length < count && decade >= 1;
      decade /= 10
    )
      [5, 2, 1].forEach((digit) => {
        if (digit * decade <= most && rates.length < count)
          rates.push(digit * decade);
      });
    return rates;
  }

  SD.linkLoad = {
    LEVELS,
    outputKey,
    formatBitrate,
    outputBitrates,
    outputPeaks,
    topicBitrates,
    level,
    shade,
    shadeColor,
    width,
    legend,
    legendOf,
    roundRates,
  };
})();
