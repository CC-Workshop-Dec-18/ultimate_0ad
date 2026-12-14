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

  let tickerKey = "";
  function layoutTicks() {
    const el = $("ticker");
    const track = $("ticker-track");
    if (!el || !track || !track.classList.contains("loop")) return;
    const cs = getComputedStyle(el);
    const w = el.clientWidth - (parseFloat(cs.paddingLeft) || 0) - (parseFloat(cs.paddingRight) || 0);
    if (w <= 0) return;
    track.querySelectorAll(".tick").forEach((span) => {
      span.style.flex = "0 0 " + w + "px";
      span.style.width = w + "px";
    });
  }
  function uniqueTexts(list) {
    const out = [];
    const seen = new Set();
    for (const raw of list) {
      const t = String(raw || "").trim();
      if (!t || seen.has(t)) continue;
      seen.add(t);
      out.push(t);
    }
    return out;
  }
  function tickerLines(s) {
    const kills = uniqueTexts((s.kills || []).map((k) => k.text));
    if (kills.length) return kills;
    const tallied = (s.standings || []).filter((r) => (r.enemyUnitsKilled || 0) > 0);
    if (tallied.length) return uniqueTexts(tallied.map((r) => r.name + " " + r.enemyUnitsKilled + " killed"));
    const feed = (s.feed || []).concat(s.events || []);
    const blood = uniqueTexts(feed.filter((e) => e.kind === "kill").map((e) => e.text));
    if (blood.length) return blood;
    const wins = uniqueTexts(feed.filter((e) => e.kind === "victory").map((e) => e.text));
    if (wins.length) return wins.slice(0, 1);
    const winner = (s.standings || []).find((r) => r.state === "won");
    if (winner) return [winner.name + " wins"];
    if ((s.status || "") === "ended") return ["match over"];
    const anyDeath = (s.standings || []).some((r) => (r.enemyUnitsKilled || 0) > 0 || (r.unitsLost || 0) > 0);
    if (!anyDeath) return ["waiting for first blood"];
    const lost = (s.standings || []).filter((r) => (r.unitsLost || 0) > 0);
    if (lost.length) return uniqueTexts(lost.map((r) => r.name + " " + r.unitsLost + " lost"));
    return [];
  }
  function ticker(s) {
    const lines = tickerLines(s);
    const el = $("ticker");
    const track = $("ticker-track");
    const key = lines.join("|");
    if (key !== tickerKey) {
      tickerKey = key;
      if (!lines.length) {
        if (track) {
          track.innerHTML = "";
          track.classList.remove("loop");
          track.style.animation = "";
        }
        if (el) el.hidden = true;
        return;
      }
      if (el) el.hidden = false;
      const bits = lines.map((t) => `<span class="tick">${esc(t)}</span>`);
      if (lines.length >= 3) {
        if (track) {
          track.classList.add("loop");
          track.innerHTML = bits.concat(bits).join("");
          track.style.animation = "ticker " + (lines.length * 4.5) + "s steps(" + lines.length + ") infinite";
        }
      } else if (track) {
        track.classList.remove("loop");
        track.style.animation = "";
        track.innerHTML = bits.join("");
      }
    }
    layoutTicks();
    requestAnimationFrame(layoutTicks);
  }
  window.addEventListener("resize", layoutTicks);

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
    ticker(d);
    feed(d);
    ready();
  });
})();
