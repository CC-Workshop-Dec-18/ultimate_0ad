/* Shared labels for terrain, unit types, civilians, resources. */
(function (g) {
  const FALLBACK_LEGEND = [
    { role: "tree", label: "Trees", group: "terrain", hint: "wood" },
    { role: "food", label: "Food", group: "terrain", hint: "berry bushes" },
    { role: "stone", label: "Stone", group: "terrain", hint: "outcrops" },
    { role: "metal", label: "Metal", group: "terrain", hint: "ore" },
    { role: "civic", label: "Civic centre", group: "building", hint: "tall hall" },
    { role: "building", label: "Houses & barracks", group: "building", hint: "iso house" },
    { role: "infantry", label: "Infantry", group: "unit", hint: "spearman" },
    { role: "cavalry", label: "Cavalry", group: "unit", hint: "rider" },
    { role: "civilian", label: "Civilians", group: "unit", hint: "worker" },
    { role: "fogged", label: "Last seen in fog", group: "unit", hint: "faded" },
  ];
  const FALLBACK_RES = [
    { id: "food", label: "Food" },
    { id: "wood", label: "Wood" },
    { id: "stone", label: "Stone" },
    { id: "metal", label: "Metal" },
  ];
  const FORCE_ORDER = [
    ["infantry", "Infantry", "Infantry", true],
    ["cavalry", "Cavalry", "Cavalry", true],
    ["civilians", "Civilian", "Civilians", true],
    ["siege", "Siege", "Siege", false],
    ["ships", "Ship", "Ships", false],
    ["civic", "Civic centre", "Civic centres", false],
    ["buildings", "Building", "Buildings", false],
  ];

  g.resourceLabels = (snap) => (snap && snap.resource_labels && snap.resource_labels.length)
    ? snap.resource_labels : FALLBACK_RES;

  g.mapLegend = (snap) => (snap && snap.legend && snap.legend.length)
    ? snap.legend : FALLBACK_LEGEND;

  g.forceLines = (force) => {
    force = force || {};
    const lines = FORCE_ORDER
      .filter(([k, , , keep]) => (force[k] || 0) > 0 || keep)
      .map(([k, one, many]) => {
        const n = force[k] || 0;
        return { key: k, n, label: n === 1 ? one : many };
      });
    return lines.length ? lines : [];
  };

  g.renderLegend = (el, snap, opts) => {
    if (!el) return;
    const fog = !opts || opts.fog !== false;
    el.innerHTML = g.mapLegend(snap).filter((item) => fog || item.role !== "fogged").map((item) =>
      `<li class="lg ${item.role}" title="${item.hint}"><i></i><span>${item.label}</span></li>`
    ).join("");
  };

  g.renderForce = (el, force, emptyText) => {
    if (!el) return;
    const lines = g.forceLines(force);
    if (!lines.length) {
      el.innerHTML = `<div class="k">${emptyText || "None in sight"}</div>`;
      return;
    }
    el.innerHTML = lines.map((row) =>
      `<div class="force-row"><i class="lg ${row.key === "civilians" ? "civilian" : row.key}"></i>` +
      `<b>${row.n}</b><span>${row.label}</span></div>`
    ).join("");
  };

  g.renderResources = (el, res, labels) => {
    if (!el) return;
    res = res || {};
    el.innerHTML = (labels || FALLBACK_RES).map((r) =>
      `<div class="reschip ${r.id}"><span class="k">${r.label}</span><b>${Math.round(res[r.id] || 0)}</b></div>`
    ).join("");
  };

  g.esc = (s) => String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
})(window);
