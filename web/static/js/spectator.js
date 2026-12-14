(function () {
  let snap = null;
  loopMinimap("map", () => snap, { fog: false, frame: "map" });

  function forceBits(force) {
    const lines = forceLines(force);
    if (!lines.length) return "<span class='k'>no army</span>";
    return lines.map((r) => `<span class="bit"><i class="lg ${r.key === "civilians" ? "civilian" : r.key}"></i>${r.n} ${r.label}</span>`).join("");
  }

  function resBits(t, labels) {
    return (labels || resourceLabels(snap)).map((r) =>
      `<span class="rbit ${r.id}"><span class="k">${r.label}</span> ${Math.round((t.res || {})[r.id] || 0)}</span>`
    ).join("");
  }

  function standings(s) {
    const byP = {};
    (s.teams || []).forEach((t) => { byP[t.player] = t; });
    const labels = resourceLabels(s);
    $("standings").innerHTML = (s.standings || []).map((r) => {
      const t = byP[r.player] || {};
      const st = r.state && r.state !== "active" ? r.state : "";
      return `<article class="st">
        <div class="st-top">
          <span class="rank">${r.rank}</span>
          <span class="sw" style="background:${r.color}"></span>
          <b>${esc(r.name)}</b>
          <small>${esc(r.phase || "")}${st ? " · " + st : ""}</small>
          <span class="pct">${Math.round(r.percentMapControlled)}% map</span>
        </div>
        <div class="st-res">${resBits(t, labels)}</div>
        <div class="st-force">${forceBits(t.force)}</div>
        <div class="st-stats">${r.enemyUnitsKilled} killed · ${r.unitsLost} lost · pop ${r.pop}</div>
      </article>`;
    }).join("");
  }

  function isReject(e) {
    return !!(e && (e.rejected || e.source === "bot" || e.source === "order"
      || /^(bot code rejected|bot rejected|orders? rejected|dropped orders|orders dropped)/i.test(e.text || "")));
  }
  function kfKind(e) {
    if (!e) return "";
    if (isReject(e)) return "reject";
    const k = String(e.kind || "").toLowerCase();
    if (k === "victory") return "victory";
    if (k === "kill" || k === "killed" || e.killer) return "kill";
    return "";
  }
  function kfKey(e) {
    return (e.t || 0) + ":" + e.kind + ":" + e.text;
  }
  function killfeedItems(s) {
    const out = [];
    const seen = new Set();
    function add(raw, fallbackKind) {
      if (!raw || !raw.text) return;
      const kind = kfKind(raw) || fallbackKind || "";
      if (kind !== "kill" && kind !== "reject" && kind !== "victory") return;
      const row = {
        t: Number(raw.t) || 0,
        kind,
        text: String(raw.text),
        player: raw.player,
        team: raw.team || raw.killer,
      };
      const key = kfKey(row);
      if (seen.has(key)) return;
      seen.add(key);
      out.push(row);
    }
    (s.feed || []).forEach((e) => add(e));
    (s.kills || []).forEach((k) => add(k, "kill"));
    const winner = (s.standings || []).find((r) => r.state === "won");
    if (winner && !out.some((e) => e.kind === "victory")) {
      add({ t: gameTime(s), kind: "victory", text: (winner.name || winner.team) + " wins", player: winner.player, team: winner.team });
    }
    out.sort((a, b) => b.t - a.t);
    return out.slice(0, 8);
  }
  function paintNames(text, teams) {
    let html = esc(text);
    const rows = (teams || []).slice().sort((a, b) => String(b.name || b.team || "").length - String(a.name || a.team || "").length);
    for (const t of rows) {
      const name = t.name || t.team;
      if (!name) continue;
      const re = new RegExp(String(name).replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "gi");
      html = html.replace(re, (m) => `<b class="kf-name" style="color:${t.color || "#ddd"}">${m}</b>`);
    }
    return html;
  }
  function kfIcon(kind) {
    if (kind === "victory") {
      return '<svg class="kf-ico crown" viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M2 12.5h12v1.5H2zm1-1.2 2.4-5.2 2.1 3.2L8 5.2l.5 4.1 2.1-3.2 2.4 5.2z"/></svg>';
    }
    if (kind === "reject") {
      return '<svg class="kf-ico warn" viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M8 1.6 15 14.4H1zm0 3.6-.7 5.2h1.4zm0 6.2a.9.9 0 1 0 0 1.8.9.9 0 0 0 0-1.8z"/></svg>';
    }
    return '<svg class="kf-ico sword" viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M13.8 1.2 9.2 5.8l1 1 4.6-4.6-1-1zM8.4 6.6 3.2 11.8H1.4L1 15l3.2-.4v-1.8l5.2-5.2-1-1zM3.6 12.2h1.6v1.2H3.2L2.2 14l.4-1.2v-.6h1z"/></svg>';
  }
  let kfSig = "";
  let kfSeen = new Set();
  function killfeed(s) {
    const el = $("killfeed");
    if (!el) return;
    const items = killfeedItems(s);
    const sig = items.map(kfKey).join("|");
    if (sig === kfSig) return;
    kfSig = sig;
    const teams = s.teams || [];
    const byP = {};
    teams.forEach((t) => { byP[t.player] = t; });
    el.innerHTML = items.map((e) => {
      const owner = byP[e.player] || teams.find((t) => t.team === e.team || t.name === e.team) || {};
      const c = e.kind === "reject" ? "var(--bad)" : (owner.color || "#888");
      const fresh = kfSeen.size && !kfSeen.has(kfKey(e)) ? " fresh" : "";
      return `<li class="kf${fresh}" style="--c:${c}">${kfIcon(e.kind)}<span class="kf-time">${fmt(e.t)}</span><span>${paintNames(e.text, teams)}</span></li>`;
    }).join("");
    kfSeen = new Set(items.map(kfKey));
  }

  let feedKey = "";
  function feed(s) {
    const teams = {};
    (s.teams || []).forEach((t) => { teams[t.player] = t; });
    const items = (s.feed || []).slice(0, 40);
    const key = items.map((e) => e.t + ":" + e.text).join("|");
    if (key === feedKey) return;
    feedKey = key;
    $("feed").innerHTML = items.map((e) => {
      const t = teams[e.player];
      const reject = e.rejected || e.source === "bot" || e.source === "order"
        || /^(bot code rejected|bot rejected|orders? rejected|dropped orders|orders dropped)/i.test(e.text || "");
      const c = reject ? "var(--bad)" : (t ? t.color : "#777");
      const n = t ? t.name : "Arena";
      const kind = reject ? (e.source || "reject") : e.kind;
      return `<div class="ev${reject ? " reject" : ""}" style="--c:${c}"><small>${fmt(e.t)} · ${esc(n)} · ${esc(kind)}</small><br>${esc(e.text)}</div>`;
    }).join("");
  }

  function matchBits(d) {
    const map = (d.map && d.map.name) || "";
    const bits = ["match " + (d.match || "A"), map];
    const winner = (d.standings || []).find((r) => r.state === "won")
      || (d.teams || []).find((t) => t.state === "won");
    const st = String(d.status || "").toLowerCase();
    if (st === "ended" || winner) {
      bits.push("ended");
      if (winner) bits.push((winner.name || winner.team || "winner") + " won");
    } else {
      bits.push(st || "running");
    }
    return bits.filter(Boolean).join(" · ");
  }

  startArena((d) => {
    snap = d;
    $("clock").textContent = fmt(gameTime(d));
    $("match").textContent = matchBits(d);
    renderLegend($("legend"), d, { fog: false });
    standings(d);
    killfeed(d);
    feed(d);
    ready();
  });
})();
