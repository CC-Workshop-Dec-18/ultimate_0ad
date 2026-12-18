/* Small SVG line/area charts. No dependencies; colours come from the caller. */
(function (g) {
  const NS = "http://www.w3.org/2000/svg";
  const W = 640, H = 260, PAD = { l: 44, r: 12, t: 12, b: 26 };

  function niceMax(v) {
    if (v <= 0) return 1;
    const p = Math.pow(10, Math.floor(Math.log10(v)));
    const f = v / p;
    return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * p;
  }
  function fmtT(s) {
    const m = Math.floor(s / 60), r = Math.round(s % 60);
    return m + ":" + String(r).padStart(2, "0");
  }
  function el(name, attrs, parent) {
    const e = document.createElementNS(NS, name);
    for (const k in attrs || {}) e.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(e);
    return e;
  }

  /**
   * lines: [{key, label, color, points:[[t,v],...], dim?}]
   * opts: {stacked, title, unit}. Returns the wrapper element.
   */
  function lineChart(lines, opts) {
    opts = opts || {};
    const wrap = document.createElement("figure");
    wrap.className = "chart";
    const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": opts.title || "chart" }, wrap);
    const ts = [...new Set(lines.flatMap((l) => l.points.map((p) => p[0])))].sort((a, b) => a - b);
    const tmax = ts.length ? ts[ts.length - 1] : 1;
    const tmin = opts.discrete && ts.length > 1 ? ts[0] : 0;
    let stack = null;
    if (opts.stacked) {
      stack = ts.map((t) => {
        let acc = 0;
        return lines.map((l) => {
          const p = l.points.find((q) => q[0] === t);
          acc += p ? p[1] : 0;
          return acc;
        });
      });
    }
    const vmax = niceMax(stack ? Math.max(...stack.map((r) => r[r.length - 1]), 0) : Math.max(...lines.flatMap((l) => l.points.map((p) => p[1])), 0));
    const dec = opts.decimals != null ? opts.decimals : (vmax < 5 ? 1 : 0);
    const x = (t) => PAD.l + ((t - tmin) / ((tmax - tmin) || 1)) * (W - PAD.l - PAD.r);
    const y = (v) => H - PAD.b - (v / vmax) * (H - PAD.t - PAD.b);
    for (let i = 0; i <= 4; i++) {
      const v = (vmax * i) / 4;
      el("line", { x1: PAD.l, x2: W - PAD.r, y1: y(v), y2: y(v), class: "grid" }, svg);
      const t = el("text", { x: PAD.l - 6, y: y(v) + 4, class: "axis", "text-anchor": "end" }, svg);
      t.textContent = dec ? v.toFixed(dec) : Math.round(v);
    }
    const nx = opts.discrete ? Math.max(ts.length - 1, 1) : Math.min(5, Math.max(ts.length - 1, 1));
    for (let i = 0; i <= nx; i++) {
      const tt = tmin + ((tmax - tmin) * i) / nx;
      const t = el("text", { x: x(tt), y: H - 8, class: "axis", "text-anchor": i === 0 ? "start" : i === nx ? "end" : "middle" }, svg);
      t.textContent = (opts.xfmt || fmtT)(tt);
    }
    if (stack) {
      for (let li = lines.length - 1; li >= 0; li--) {
        const top = ts.map((t, i) => `${x(t)},${y(stack[i][li])}`);
        const bot = ts.map((t, i) => `${x(t)},${y(li ? stack[i][li - 1] : 0)}`).reverse();
        el("polygon", { points: top.concat(bot).join(" "), fill: lines[li].color, "fill-opacity": ".78", stroke: lines[li].color, "stroke-width": 1 }, svg);
      }
    } else {
      lines.forEach((l) => {
        const pts = l.points.map((p) => `${x(p[0])},${y(p[1])}`).join(" ");
        el("polyline", { points: pts, fill: "none", stroke: l.color, "stroke-width": l.dim ? 1.4 : 2.6, "stroke-opacity": l.dim ? 0.45 : 1, "stroke-linejoin": "round", "stroke-linecap": "round", "vector-effect": "non-scaling-stroke" }, svg);
        // Per-round charts (and any line of one point, which draws no line): a dot on each value.
        if (opts.discrete || l.points.length < 2) {
          l.points.forEach((p) => el("circle", { cx: x(p[0]), cy: y(p[1]), r: l.dim ? 3 : 4.5, fill: l.color, "fill-opacity": l.dim ? 0.5 : 1 }, svg));
        }
      });
    }
    const cursor = el("line", { y1: PAD.t, y2: H - PAD.b, class: "cursor", visibility: "hidden" }, svg);
    const tip = document.createElement("div");
    tip.className = "chart-tip";
    tip.hidden = true;
    wrap.appendChild(tip);
    function move(ev) {
      const r = svg.getBoundingClientRect();
      const px = ((ev.clientX - r.left) / r.width) * W;
      const t = Math.min(tmax, Math.max(tmin, tmin + ((px - PAD.l) / (W - PAD.l - PAD.r)) * (tmax - tmin)));
      let best = ts[0];
      ts.forEach((c) => { if (Math.abs(c - t) < Math.abs(best - t)) best = c; });
      cursor.setAttribute("x1", x(best));
      cursor.setAttribute("x2", x(best));
      cursor.setAttribute("visibility", "visible");
      const rows = lines.map((l) => {
        const p = l.points.find((q) => q[0] === best);
        return p ? { l, v: p[1] } : null;
      }).filter(Boolean).sort((a, b) => b.v - a.v);
      tip.innerHTML = `<b>${(opts.xfmt || fmtT)(best)}</b>` + rows.map((r) => `<span><i style="background:${r.l.color}"></i>${g.escHtml(r.l.label)} <b>${dec ? r.v.toFixed(dec) : Math.round(r.v)}</b></span>`).join("");
      tip.hidden = false;
      const left = ((x(best) / W) * 100);
      tip.style.left = left > 60 ? "auto" : left + "%";
      tip.style.right = left > 60 ? (100 - left) + "%" : "auto";
    }
    svg.addEventListener("pointermove", move);
    svg.addEventListener("pointerdown", move);
    svg.addEventListener("pointerleave", () => { cursor.setAttribute("visibility", "hidden"); tip.hidden = true; });
    return wrap;
  }

  g.escHtml = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  g.lineChart = lineChart;
  g.fmtClock = fmtT;
})(window);
