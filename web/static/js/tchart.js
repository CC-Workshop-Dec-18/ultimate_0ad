/* Line charts across a tournament's rounds: inline SVG, no library. One chart per metric (small
   multiples), every team a line in its colour, a crosshair tooltip on hover (desktop), a shared
   legend that highlights a team. The pure parts (ticks, scales, paths) are exported for node tests. */
(function (root) {
  /** Round numbers for the y axis: 0 and up to 4 more "nice" steps covering max. Pure. */
  function niceTicks(max, count = 4) {
    if (!(max > 0)) return [0, 1];
    const rough = max / count;
    const power = Math.pow(10, Math.floor(Math.log10(rough)));
    // Counts are whole numbers: steps of 1, 2, 5, 10, 20, 50 …
    const whole = Math.max(1, [1, 2, 5, 10].map((m) => m * power).find((s) => s >= rough) || 10 * power);
    const ticks = [];
    for (let v = 0; v < max + whole; v += whole) { ticks.push(v); if (v >= max) break; }
    return ticks;
  }

  /** x of each round and y of a value inside a box. Pure. */
  function scales(rounds, top, box) {
    const n = rounds.length;
    const x = (i) => box.left + (n <= 1 ? (box.width) / 2 : (i * box.width) / (n - 1));
    const y = (v) => box.top + box.height - (top > 0 ? (v / top) * box.height : 0);
    return { x, y };
  }

  /** An SVG path through the points; `step` draws stairs (counts that jump at a round). Pure. */
  function linePath(values, x, y, step) {
    return values.map((v, i) => {
      const px = x(i).toFixed(1), py = y(v).toFixed(1);
      if (i === 0) return `M${px},${py}`;
      return step ? `H${px}V${py}` : `L${px},${py}`;
    }).join("");
  }

  const api = { niceTicks, scales, linePath };
  if (typeof module === "object" && module.exports) { module.exports = api; return; }
  if (typeof document === "undefined") return;

  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  // The viewBox follows the chart's width (one SVG unit ≈ one CSS pixel), so labels keep their size on a phone.
  function frame(host) {
    const width = Math.round(Math.min(640, Math.max(300, (host.clientWidth || 560) - 24)));
    const height = width < 420 ? 210 : 260;
    return { W: width, H: height, BOX: { left: 40, top: 14, width: width - 40 - 18, height: height - 14 - 30 } };
  }

  /** Draws one metric's chart into `host`. `teams`: [{slot, name, color, series: {metric: [...]}}]. */
  function draw(host, rounds, teams, metric, label, opts = {}) {
    const { W, H, BOX } = frame(host);
    const values = teams.flatMap((t) => (t.series[metric] || []));
    const top = niceTicks(Math.max(0, ...values));
    const max = top[top.length - 1];
    const { x, y } = scales(rounds, max, BOX);
    // Totals change only when a round ends: flat between rounds, a vertical step at each (step-after).
    // Only data that is truly continuous may pass { step: false } for a sloped line.
    const step = opts.step !== false;
    const grid = top.map((v) => `<g class="tc-grid"><line x1="${BOX.left}" x2="${BOX.left + BOX.width}" y1="${y(v)}" y2="${y(v)}"/>` +
      `<text x="${BOX.left - 8}" y="${y(v) + 4}" text-anchor="end">${v.toLocaleString()}</text></g>`).join("");
    const every = rounds.length > 12 ? Math.ceil(rounds.length / 10) : 1;
    const xs = rounds.map((r, i) => (i % every === 0 || i === rounds.length - 1)
      ? `<text class="tc-x" x="${x(i)}" y="${BOX.top + BOX.height + 20}" text-anchor="middle">${r}</text>` : "").join("");
    // Leaders drawn last, so they sit on top where lines overlap.
    const order = teams.slice().reverse();
    const lines = order.map((t) => {
      const v = t.series[metric] || [];
      const dots = rounds.length <= 12 ? v.map((value, i) => `<circle cx="${x(i)}" cy="${y(value)}" r="3"/>`).join("") : "";
      return `<g class="tc-line" data-slot="${esc(t.slot)}" style="--c:${esc(t.color || "#888")}"><path d="${linePath(v, x, y, step)}"/>${dots}</g>`;
    }).join("");
    host.innerHTML = `<figure class="tc"><figcaption>${esc(label)}</figcaption>` +
      `<div class="tc-plot"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(label)} after each round, per team">` +
      `${grid}${xs}${lines}` +
      `<line class="tc-cross" y1="${BOX.top}" y2="${BOX.top + BOX.height}" x1="-10" x2="-10"/></svg>` +
      `<div class="tc-tip" hidden></div></div></figure>`;
    if (opts.hover !== false) wireHover(host, rounds, teams, metric, label, x, W);
    host.dataset.width = String(W);
  }

  function wireHover(host, rounds, teams, metric, label, x, W) {
    const svg = host.querySelector("svg"), tip = host.querySelector(".tc-tip"), cross = host.querySelector(".tc-cross");
    const plot = host.querySelector(".tc-plot");
    const hide = () => { tip.hidden = true; cross.classList.remove("on"); };
    svg.addEventListener("pointermove", (event) => {
      if (event.pointerType === "touch") return;
      const rect = svg.getBoundingClientRect();
      const sx = ((event.clientX - rect.left) / rect.width) * W;
      let best = 0;
      rounds.forEach((_, i) => { if (Math.abs(x(i) - sx) < Math.abs(x(best) - sx)) best = i; });
      cross.setAttribute("x1", x(best)); cross.setAttribute("x2", x(best)); cross.classList.add("on");
      const rows = teams.map((t) => ({ t, v: (t.series[metric] || [])[best] || 0 })).sort((a, b) => b.v - a.v);
      tip.innerHTML = `<b>Round ${rounds[best]}</b><span class="k">${esc(label)}</span>` +
        rows.map(({ t, v }) => `<div><i style="background:${esc(t.color)}"></i>${esc(t.name)}<b>${v.toLocaleString()}</b></div>`).join("");
      tip.hidden = false;
      const left = (x(best) / W) * plot.clientWidth;
      tip.style.left = (left > plot.clientWidth / 2 ? left - tip.offsetWidth - 12 : left + 12) + "px";
    });
    svg.addEventListener("pointerleave", hide);
  }

  root.ArenaChart = { ...api, draw };
})(typeof window !== "undefined" ? window : globalThis);
