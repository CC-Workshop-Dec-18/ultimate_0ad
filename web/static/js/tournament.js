/* Tournament standings, head-to-head and per-team versions. Data: /api/tournament (ended games only). */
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

  function standings() {
    var q = data.quota;
    var rows = data.leaderboard.map(function (r) {
      var me = who.role === "team" && who.slug === r.slug;
      return h("div", { class: "row" + (me ? " me" : "") }, [
        h("div", { class: "rank", text: String(r.rank) }),
        h("div", { class: "who" }, [h("span", { class: "sw", style: "background:" + colorOf(r.slug) }), " " + r.name + " ", h("span", { class: "dim", text: "v" + r.version })]),
        h("div", { class: "score", text: pct(r.score), title: "score: average win rate against every rival" }),
        h("div", { class: "bar" }, [h("i", { style: "width:" + pct(r.score) })]),
        h("div", { class: "meta" }, [
          h("span", { text: r.wins + "W " + r.losses + "L" + (r.draws ? " " + r.draws + "D" : "") }),
          h("span", { text: r.games + " games" }),
          trendNode(r.trend),
          r.provisional ? h("span", { class: "chip prov", text: "provisional: " + r.games_vs_each_min + "/" + q + " games vs each rival" }) : null,
        ]),
      ]);
    });
    return h("section", {}, [
      h("h2", { text: "Standings" }),
      h("p", { class: "k", text: "Each team is ranked on its newest version. Score = average win rate against every rival, counting the first " + q + " games per pair, so playing more games does not help." }),
      h("div", { class: "rows" }, rows.length ? rows : [h("div", { class: "empty", text: "No finished games yet. Results appear here a few minutes after teams submit." })]),
    ]);
  }

  function matrix() {
    var slugs = data.leaderboard.map(function (r) { return r.slug; });
    var by = {};
    data.head_to_head.forEach(function (x) { by[x.slug + "|" + x.rival] = x; });
    var head = h("tr", {}, [h("th", { text: "my win rate vs" })].concat(slugs.map(function (s) { return h("th", { text: name(s) }); })));
    var body = slugs.map(function (a) {
      return h("tr", {}, [h("td", { text: name(a) })].concat(slugs.map(function (b) {
        if (a === b) return h("td", { text: "·", class: "dim" });
        var x = by[a + "|" + b];
        if (!x) return h("td", { text: "–", class: "dim" });
        return h("td", { class: "cell" + (x.provisional ? " prov" : ""), style: "background:" + rateColor(x.pair_rate), title: x.wins + "W " + x.losses + "L" + (x.draws ? " " + x.draws + "D" : "") + " in " + x.games + " games" + (x.provisional ? " (provisional)" : "") + ", kills " + x.kills_for + ":" + x.kills_against, text: pct(x.pair_rate) + " (" + x.games + ")" });
      })));
    });
    return h("section", {}, [h("h2", { text: "Head to head" }), h("p", { class: "k", text: "Row team's win rate against the column team, with games played. Dashed = fewer than " + data.quota + " games so far." }), h("div", { class: "scroll" }, [h("table", {}, [head].concat(body))])]);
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

  function trendChart() {
    var slugs = Object.keys(data.history);
    if (!slugs.length) return null;
    var series = slugs.map(function (s) { return { values: data.history[s], color: colorOf(s), bold: who.role === "team" ? s === who.slug : null }; });
    var legend = h("div", { class: "tlegend" }, slugs.map(function (s) { var l = h("span", { text: name(s) }); l.style.setProperty("--c", colorOf(s)); return l; }));
    return h("section", {}, [h("h2", { text: "Score over time" }), h("p", { class: "k", text: "After each finished game, oldest to newest." }), chart(series, null, 0, 1, 640, 240), legend]);
  }

  function resultsFeed() {
    var list = data.recent.map(function (g) {
      var s = g.sides.slice().sort(function (a, b) { return a.placement - b.placement; });
      var w = s[0], l = s[1];
      var draw = !g.winner;
      return h("div", { class: "g" }, [
        h("b", { text: w.name + " v" + w.version_no }), draw ? " drew with " : " beat ", h("b", { text: l.name + " v" + l.version_no }),
        h("span", { class: "dim", text: "  kills " + w.kills + "–" + l.kills + (g.round ? " · round " + g.round : "") + (g.ended_by === "cap" ? " · time cap" : "") }),
      ]);
    });
    return h("section", {}, [h("h2", { text: "Latest results" }), h("div", { class: "feed" }, list.length ? list : [h("div", { class: "dim", text: "Nothing finished yet." })])]);
  }

  // Teams of people: main game and practice lane kept apart; the nation is secondary detail.
  function teamBoards() {
    var boards = data.teams || {};
    var versions = data.team_versions || [];
    function table(kind, title, note) {
      var rows = boards[kind] || [];
      var body = rows.length ? h("table", {}, [h("tr", {}, ["Team", "Games", "W", "L", "Avg score", "Per bot version (W/G)"].map(function (t) { return h("th", { text: t }); }))].concat(
        rows.map(function (r) {
          var per = versions.filter(function (v) { return v.team_id === r.team_id && v.kind === kind; })
            .map(function (v) { return (v.version_no ? "v" + v.version_no : "starter") + " " + v.wins + "/" + v.games; }).join(", ");
          return h("tr", {}, [
            h("td", {}, [h("b", { text: r.name }), h("div", { class: "dim", text: (r.members || "") + (r.nations ? " · " + r.nations : "") })]),
            h("td", { text: String(r.games) }), h("td", { text: String(r.wins) }), h("td", { text: String(r.losses) }),
            h("td", { text: Number(r.average_score).toFixed(2) }), h("td", { class: "dim", text: per }),
          ]);
        }))) : h("div", { class: "empty", text: "No finished games yet." });
      return h("section", {}, [h("h2", { text: title }), h("p", { class: "k", text: note }), h("div", { class: "scroll" }, [body])]);
    }
    return h("div", { class: "rows", style: "gap:14px" }, [
      table("live", "Teams · main game", "The real-time match on the projector. Score = share of rivals outlasted (1 = won)."),
      table("scrimmage", "Teams · practice lane", "Fast headless games with each team's newest upload."),
    ]);
  }

  function liveCard() {
    var m = (data.live_matches || [])[0];
    var body = m
      ? h("div", {}, [h("div", { text: "Latest visual demo match: " + m.match_id + ", won by " + (m.winner ? name(m.winner) : "no one") }), h("div", { class: "dim", text: "It is only there to show what the game looks like. It does not count toward the standings." })])
      : h("div", { text: "The live visual match is for watching only and does not count toward the standings." });
    return h("section", {}, [h("h2", { text: "Live demo match" }), h("div", { class: "live-card" }, [body])]);
  }

  function adminPanel() {
    if (who.role !== "admin") return null;
    var t = data.tournament;
    var id = h("input", { placeholder: "id, e.g. workshop", value: t && t.status === "draft" ? t.id : "", "aria-label": "tournament id" });
    var nm = h("input", { placeholder: "name", value: t && t.status === "draft" ? t.name : "", "aria-label": "tournament name" });
    var rounds = h("input", { type: "number", min: "1", max: "10", value: "3", style: "width:5rem", "aria-label": "rounds" });
    var msg = h("div", { class: "k", role: "status" });
    function call(action, confirmText) {
      var tid = action === "create" ? id.value.trim() : (t ? t.id : id.value.trim());
      if (confirmText && !window.confirm(confirmText)) return;
      msg.className = "k"; msg.textContent = "working…";
      fetch("/api/tournament/admin", { method: "POST", headers: { "Authorization": "Bearer " + key, "Content-Type": "application/json" },
        body: JSON.stringify({ action: action, id: tid, name: nm.value, rounds: parseInt(rounds.value, 10) || 3 }) })
        .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
        .then(function (x) { if (x.ok) { msg.textContent = x.j.id + " is " + x.j.status; load(); } else { msg.className = "err"; msg.textContent = x.j.error || "failed"; } })
        .catch(function () { msg.className = "err"; msg.textContent = "could not reach the server"; });
    }
    var status = t ? t.name + " (" + t.status + (data.rounds.length ? ", round " + data.rounds[data.rounds.length - 1].n : "") + ")" : "No tournament yet.";
    return h("section", {}, [h("h2", { text: "Tournament controls (admin)" }), h("div", { class: "admin" }, [
      h("div", { text: status }),
      h("div", { class: "line" }, [id, nm, h("label", {}, ["rounds ", rounds]), h("button", { class: "ghost", type: "button", text: "Create", onclick: function () { call("create"); } })]),
      h("div", { class: "line" }, [
        h("button", { type: "button", text: "Start", onclick: function () { call("start", "Start the tournament and open round 1?"); } }),
        h("button", { class: "ghost", type: "button", text: "Next round", onclick: function () { call("next", "Close this round and open the next one?"); } }),
        h("button", { class: "ghost", type: "button", text: "End tournament", onclick: function () { call("end", "End the tournament and freeze the standings?"); } }),
      ]),
      msg,
    ])]);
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
    var admin = adminPanel();
    if (mode === "versions") { versionsPage().forEach(function (n) { app.appendChild(n); }); return; }
    var left = h("div", { class: "rows", style: "gap:14px" }, [teamBoards(), standings(), matrix()]);
    var right = h("div", { class: "rows", style: "gap:14px" }, [resultsFeed(), trendChart(), liveCard()]);
    if (admin) app.appendChild(admin);
    app.appendChild(h("div", { class: "grid2" }, [left, right]));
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
