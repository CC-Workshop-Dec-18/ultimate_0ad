/* "My versions": each bot version's games and stats. Data: /api/tournament (ended games only).
 * The tournament standings and the one scoring rule live on /standings (tourney.js). */
(function () {
  "use strict";
  var parts = location.pathname.split("/").filter(Boolean);
  var prefix = parts[0], key = decodeURIComponent(parts[1] || ""), mode = parts[2] || "tournament";
  var projector = prefix === "spectator";
  var hdr = { "Authorization": "Bearer " + key };
  var PALETTE = ["#D9561F", "#2F6FDE", "#3DDC84", "#E6B325", "#B45FD6", "#1AA6A6", "#E24B4B", "#9AA6B8"];
  var data = null, lastRev = null, who = { role: "", slug: "" };
  if (projector) document.body.classList.add("projector");

  function h(tag, attrs, kids) {
    var el = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === "class") el.className = attrs[k];
      else if (k === "text") el.textContent = attrs[k];
      else if (k.indexOf("on") === 0) el[k] = attrs[k];
      else el.setAttribute(k, attrs[k]);
    });
    (kids || []).forEach(function (c) { if (c) el.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return el;
  }
  function pct(x) { return Math.round(x * 100) + "%"; }
  function name(slug) {
    var r = (data.leaderboard || []).filter(function (x) { return x.slug === slug; })[0];
    return r ? r.name : slug;
  }
  function colorOf(slug) {
    var slugs = (data.leaderboard || []).map(function (r) { return r.slug; }).sort();
    return PALETTE[Math.max(0, slugs.indexOf(slug)) % PALETTE.length];
  }
  function rateColor(rate) {
    var hue = Math.round(rate * 120);
    return "hsla(" + hue + ",55%,32%,.85)";
  }

  function trendNode(t) {
    if (t === null || t === undefined || t === 0) return h("span", { class: "dim", text: "–" });
    return h("span", { class: t > 0 ? "up" : "down", text: (t > 0 ? "▲" : "▼") + Math.abs(t), title: "rank change since the previous round" });
  }

  function chart(series, labelsX, ymin, ymax, width, height) {
    var ns = "http://www.w3.org/2000/svg";
    var svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 " + width + " " + height);
    svg.setAttribute("class", "chart");
    svg.setAttribute("role", "img");
    var pad = 28, n = Math.max.apply(null, series.map(function (s) { return s.values.length; }).concat([2]));
    function px(i) { return pad + (width - pad * 1.5) * (n === 1 ? 0 : i / (n - 1)); }
    function py(v) { return height - pad - (height - pad * 1.6) * ((v - ymin) / (ymax - ymin || 1)); }
    [0, 0.5, 1].forEach(function (v) {
      var y = py(ymin + (ymax - ymin) * v);
      var l = document.createElementNS(ns, "line");
      l.setAttribute("x1", pad); l.setAttribute("x2", width - 8); l.setAttribute("y1", y); l.setAttribute("y2", y);
      l.setAttribute("stroke", "#2E2E34");
      svg.appendChild(l);
      var t = document.createElementNS(ns, "text");
      t.setAttribute("x", 2); t.setAttribute("y", y + 4); t.setAttribute("fill", "#A1A1A8"); t.setAttribute("font-size", "11");
      t.textContent = pct(ymin + (ymax - ymin) * v);
      svg.appendChild(t);
    });
    series.forEach(function (s) {
      var pts = s.values.map(function (v, i) { return px(i) + "," + py(v); }).join(" ");
      var p = document.createElementNS(ns, "polyline");
      p.setAttribute("points", pts); p.setAttribute("fill", "none"); p.setAttribute("stroke", s.color); p.setAttribute("stroke-width", s.bold ? "3.5" : "2");
      p.setAttribute("opacity", s.bold === false ? "0.55" : "1");
      svg.appendChild(p);
      s.values.forEach(function (v, i) {
        if (!s.dots) return;
        var c = document.createElementNS(ns, "circle");
        c.setAttribute("cx", px(i)); c.setAttribute("cy", py(v)); c.setAttribute("r", 4); c.setAttribute("fill", s.color);
        var title = document.createElementNS(ns, "title");
        title.textContent = (labelsX ? labelsX[i] : "") + " " + pct(v);
        c.appendChild(title);
        svg.appendChild(c);
      });
    });
    return svg;
  }

  function versionsPage() {
    var wanted = new URLSearchParams(location.search).get("team");
    var slug = who.role === "team" ? who.slug : (wanted || (data.leaderboard[0] || {}).slug);
    var kids = [];
    if (who.role !== "team" && data.leaderboard.length) {
      var sel = h("select", { "aria-label": "team", onchange: function () { location.search = "?team=" + sel.value; } },
        data.leaderboard.map(function (r) { var o = h("option", { value: r.slug, text: r.name }); if (r.slug === slug) o.selected = true; return o; }));
      kids.push(h("section", {}, [h("h2", { text: "Team" }), sel]));
    }
    var mine = data.versions.filter(function (v) { return v.slug === slug; });
    var board = data.leaderboard.filter(function (r) { return r.slug === slug; })[0];
    if (!mine.length) { kids.push(h("section", {}, [h("div", { class: "empty", text: "No finished games for this team yet. After you submit a bot, its games appear here within minutes." })])); return kids; }
    if (board) kids.push(h("section", {}, [h("h2", { text: "Where you stand" }), h("div", { text: "Rank " + board.rank + " of " + data.leaderboard.length + " with version " + board.version + ", score " + pct(board.score) + (board.provisional ? " (provisional: " + board.games_vs_each_min + "/" + data.quota + " games against each rival)" : "") })]));
    var table = h("table", {}, [h("tr", {}, ["Version", "Games", "Win rate", "Avg kills", "Avg losses", "Avg resources gathered", "Accepted"].map(function (t) { return h("th", { text: t }); }))].concat(
      mine.map(function (v) { return h("tr", {}, [h("td", { text: "v" + v.version }), h("td", { text: String(v.games) }), h("td", { text: pct(v.win_rate) }), h("td", { text: v.mean_kills.toFixed(1) }), h("td", { text: v.mean_losses.toFixed(1) }), h("td", { text: Math.round(v.mean_gathered) }), h("td", { text: v.accepted_at || "starter" })]); })));
    kids.push(h("section", {}, [h("h2", { text: "Your versions over time" }), h("div", { class: "scroll" }, [table])]));
    if (mine.length > 1) {
      kids.push(h("section", {}, [h("h2", { text: "Win rate by version" }), chart([{ values: mine.map(function (v) { return v.win_rate; }), color: colorOf(slug), bold: true, dots: true }], mine.map(function (v) { return "v" + v.version; }), 0, 1, 640, 220), h("p", { class: "k", text: "Each point is one version, over all its finished games against any opponent." })]));
    }
    var vs = data.head_to_head.filter(function (x) { return x.slug === slug; });
    if (vs.length) kids.push(h("section", {}, [h("h2", { text: "Against each rival (current versions)" }), h("div", { class: "rows" }, vs.map(function (x) {
      return h("div", { class: "row" }, [h("div", { class: "rank", text: pct(x.pair_rate) }), h("div", { class: "who", text: name(x.rival) + " v" + x.rival_version }), h("div", { class: "score", text: x.wins + "-" + x.losses + (x.draws ? "-" + x.draws : "") }), h("div", { class: "meta" }, [h("span", { text: x.games + " games, kills " + x.kills_for + ":" + x.kills_against }), x.provisional ? h("span", { class: "chip prov", text: "provisional" }) : null])]);
    }))]));
    return kids;
  }

  function render() {
    var t = data.tournament;
    document.getElementById("tname").textContent = t ? t.name : "Tournament";
    var st = document.getElementById("tstatus");
    st.textContent = t ? t.status : "not created";
    var open = (data.rounds || []).filter(function (r) { return r.status === "open"; })[0];
    document.getElementById("tround").textContent = open ? "round " + open.n + " of " + (data.rounds.length) : (t && t.status === "ended" ? "final" : "");
    document.getElementById("trev").textContent = "data revision " + data.revision;
    var app = document.getElementById("app");
    app.textContent = "";
    versionsPage().forEach(function (n) { app.appendChild(n); });  // tournament standings: /standings (tourney.js)
  }

  function load() {
    fetch("/api/tournament", { headers: hdr }).then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); }).then(function (x) {
      if (!x.ok) { document.getElementById("app").textContent = x.j.error || "Could not load the tournament."; return; }
      data = x.j; lastRev = data.revision; who = { role: data.viewer, slug: data.me }; render();
    }).catch(function () { document.getElementById("trev").textContent = "offline, retrying"; });
  }
  function poll() {
    fetch("/api/data/revision", { headers: hdr }).then(function (r) { return r.ok ? r.json() : null; }).then(function (j) {
      if (j && j.revision !== lastRev) load();
    }).catch(function () {});
  }
  load();
  setInterval(poll, 3000);
})();
