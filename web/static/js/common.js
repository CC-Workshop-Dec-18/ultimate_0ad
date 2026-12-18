/* Shared: team slug (or an old key) from path, first paint via /api/state, auto-reconnect WS. */
(function (g) {
  const path = location.pathname.replace(/\/+$/, "");
  const parts = path.split("/").filter(Boolean);
  // No team secrets: /team/<slug> puts the slug where a key went; the server reads it as that team.
  g.ARENA_ROLE = parts[0] === "t" || parts[0] === "team" ? "team" : parts[0] || "home";
  const isKeyedPage = ["t", "team", "spectator", "admin", "history", "data"].includes(parts[0]);
  g.ARENA_KEY = (isKeyedPage && parts[1]) || new URLSearchParams(location.search).get("key") || "";
  // Remember the key for this tab, so a page without one in its URL (/rounds/<n>) never asks again.
  try { if (g.ARENA_KEY) sessionStorage.setItem("arena_key", g.ARENA_KEY); } catch (_) { /* private mode */ }

  g.$ = (id) => document.getElementById(id);
  g.fmt = (t) => {
    t = Math.max(0, Number(t) || 0);
    const m = Math.floor(t / 60);
    const s = Math.floor(t % 60);
    return m + ":" + String(s).padStart(2, "0");
  };
  g.gameTime = (s) => {
    if (!s) return 0;
    let t = Number(s.t);
    if (t > 0) return t;
    const step = Number(s.step);
    if (step > 0) t = step * 0.2;
    const lists = (s.feed || []).concat(s.kills || [], s.events || []);
    for (const e of lists) {
      const n = Number(e && e.t);
      if (n > t) t = n;
    }
    return t > 0 ? t : 0;
  };
  // A page that knows the tournament's stage (/live) sets g.liveStage; the badge then follows the stage
  // (Live / Review / Finished), not the snapshot's guess, which said "ended" mid-match.
  g.liveStage = null;
  g.lastLiveState = "";
  g.setLive = (connection) => {
    g.lastLiveState = connection;
    const state = g.liveStage && g.ArenaFullView ? g.ArenaFullView.badgeFor(g.liveStage, connection) : connection;
    const el = $("live");
    if (!el) return;
    el.className = state ? "live " + state : "live";
    el.textContent = state === "live" ? "live"
      : state === "ended" ? "ended"
      : state === "reconnecting" ? "reconnecting"
      : state === "stale" ? g.staleText(performance.now() - lastSnapAt)
      : state === "offline" ? "offline"
      : state === "review" ? "review"
      : state === "finished" ? "finished"
      : "";
  };
  g.ready = () => { document.body.dataset.ready = "1"; };

  g.matchEnded = (d) => {
    if (!d) return false;
    const st = String(d.status || "").toLowerCase();
    if (st === "ended" || st === "over" || st === "finished" || st === "complete") return true;
    const rows = (d.standings || []).concat(d.teams || []).concat(d.scoreboard || []);
    if (rows.some((r) => String(r.state || "").toLowerCase() === "won")) return true;
    return String((d.me || {}).state || "").toLowerCase() === "won";
  };

  g.pluralSoldiers = (text) => String(text || "")
    .replace(/(\d+)\s+(\S+)\s+soldier\(s\)/gi, (_, n, who) => n + " " + who + " " + (Number(n) === 1 ? "soldier" : "soldiers"))
    .replace(/(\d+)\s+soldier\(s\)/gi, (_, n) => n + " " + (Number(n) === 1 ? "soldier" : "soldiers"));

  g.isRejectFeed = (e) => !!(e && (e.rejected || e.source === "bot" || e.source === "order"
    || /^(bot code rejected|bot rejected|orders? rejected|dropped orders|orders dropped)/i.test(e.text || "")));

  function kfKind(e) {
    if (!e) return "";
    if (g.isRejectFeed(e)) return "reject";
    const k = String(e.kind || "").toLowerCase();
    if (k === "victory") return "victory";
    if (k === "kill" || k === "killed" || e.killer) return "kill";
    if (/\blost$/i.test(e.text || "")) return "kill";
    return "";
  }
  function kfKey(e) {
    if (e && e.id) return String(e.id);
    return (e.t || 0) + ":" + e.kind + ":" + e.text;
  }
  function kfWord(alias, blob) {
    if (!alias || blob == null || blob === "") return false;
    const esc = String(alias).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    return new RegExp("(?:^|[^A-Za-z0-9_])" + esc + "(?:[^A-Za-z0-9_]|$)", "i").test(String(blob));
  }
  function kfMine(e, mine, s) {
    if (!mine) return true;
    const aliases = [mine.team, mine.name, mine.civ].filter(Boolean).map((x) => String(x).toLowerCase());
    if (e.player != null && mine.player != null && Number(e.player) === Number(mine.player)) return true;
    if (e.kind === "victory") {
      if (g.matchEnded(s)) return true;
      if (aliases.some((a) => a && String(e.team || "").toLowerCase() === a)) return true;
      return aliases.some((a) => kfWord(a, e.text) || kfWord(a, e.killer) || kfWord(a, e.victim));
    }
    if (e.kind === "reject") {
      return aliases.some((a) => a && String(e.team || "").toLowerCase() === a);
    }
    const killer = String(e.killer || "").toLowerCase();
    const victim = String(e.victim || "").toLowerCase();
    if (killer || victim) {
      return aliases.some((a) => a && (killer === a || victim === a || String(e.team || "").toLowerCase() === a));
    }
    return aliases.some((a) => a && (String(e.team || "").toLowerCase() === a || kfWord(a, e.text)));
  }
  function killfeedItems(s, opts) {
    const mine = opts && opts.mine;
    const out = [];
    const seen = new Set();
    function add(raw, fallbackKind) {
      if (!raw || !raw.text) return;
      const kind = kfKind(raw) || fallbackKind || "";
      if (kind !== "kill" && kind !== "reject" && kind !== "victory") return;
      const row = {
        id: raw.id || "",
        t: Number(raw.t) || 0,
        kind,
        text: g.pluralSoldiers(String(raw.text)),
        player: raw.player,
        team: raw.team || raw.killer,
        killer: raw.killer,
        victim: raw.victim,
      };
      if (!kfMine(row, mine, s)) return;
      const key = kfKey(row);
      const stamp = (row.t || 0) + ":" + row.kind + ":" + row.text;
      if (seen.has(key) || seen.has(stamp)) return;
      seen.add(key);
      seen.add(stamp);
      out.push(row);
    }
    (s.feed || []).forEach((e) => add(e));
    (s.kills || []).forEach((k) => add(k, "kill"));
    const winner = (s.standings || []).find((r) => r.state === "won")
      || (s.teams || []).find((t) => t.state === "won")
      || (s.scoreboard || []).find((t) => t.state === "won");
    if (winner && !out.some((e) => e.kind === "victory")) {
      add({ t: g.gameTime(s), kind: "victory", text: (winner.name || winner.team) + " wins", player: winner.player, team: winner.team });
    }
    out.sort((a, b) => b.t - a.t);
    if (!g.matchEnded(s)) return out.slice(0, 8);
    const win = out.filter((e) => e.kind === "victory")[0];
    const rest = out.filter((e) => e.kind !== "victory");
    return (win ? [win] : []).concat(rest).slice(0, 8);
  }
  g.killfeedItems = killfeedItems;
  function paintNames(text, teams) {
    const esc = g.esc || ((x) => String(x == null ? "" : x));
    let html = esc(text);
    const rows = (teams || []).slice().sort((a, b) => String(b.name || b.team || "").length - String(a.name || a.team || "").length);
    for (const t of rows) {
      const name = t.name || t.team;
      if (!name) continue;
      const re = new RegExp(String(name).replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "gi");
      html = html.replace(re, (m) => `<b class="kf-name" style="--team:${t.color || "#888"}">${m}</b>`);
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
  g.paintKillfeed = (el, s, opts) => {
    if (!el) return;
    const items = killfeedItems(s, opts);
    const sig = items.map(kfKey).join("|");
    if (sig === (el.dataset.kfSig || "")) return;
    el.dataset.kfSig = sig;
    const prev = new Set((el.dataset.kfSeen || "").split("\n").filter(Boolean));
    const teams = (s.teams || []).concat(s.scoreboard || []);
    const byP = {};
    teams.forEach((t) => { byP[t.player] = t; });
    el.innerHTML = items.map((e) => {
      const owner = byP[e.player] || teams.find((t) => t.team === e.team || t.name === e.team) || {};
      const c = e.kind === "reject" ? "var(--bad)" : (owner.color || "#888");
      const fresh = prev.size && !prev.has(kfKey(e)) ? " fresh" : "";
      return `<li class="kf${fresh}" style="--c:${c}">${kfIcon(e.kind)}<span class="kf-time">${fmt(e.t)}</span><span>${paintNames(e.text, teams)}</span></li>`;
    }).join("");
    if (el.clientHeight > 0) {
      while (el.lastElementChild && el.scrollHeight > el.clientHeight + 1) {
        el.removeChild(el.lastElementChild);
      }
    }
    el.dataset.kfSeen = items.map(kfKey).join("\n");
  };

  function historyRoster(s) {
    const rows = [];
    (s.teams || []).forEach((t) => rows.push(t));
    (s.standings || []).forEach((t) => rows.push(t));
    (s.scoreboard || []).forEach((t) => rows.push(t));
    if (s.me) rows.push(s.me);
    return rows;
  }
  function historyActor(e, s) {
    const rows = historyRoster(s);
    const aliases = (t) => [t.team, t.name, t.civ, t.slug].filter(Boolean).map((x) => String(x).toLowerCase());
    let hit = null;
    if (e && e.player != null && e.player !== "") {
      const want = Number(e.player);
      hit = rows.find((t) => t.player != null && Number(t.player) === want) || null;
    }
    const slug = String((e && (e.team || e.killer)) || "").toLowerCase();
    if (!hit && slug) hit = rows.find((t) => aliases(t).indexOf(slug) !== -1) || null;
    const text = String((e && e.text) || "").toLowerCase();
    if (!hit && text) {
      hit = rows.slice().sort((a, b) => String(b.name || b.team || "").length - String(a.name || a.team || "").length)
        .find((t) => aliases(t).some((a) => a && text.indexOf(a) === 0)) || null;
    }
    const raw = (hit && (hit.name || hit.team)) || (e && (e.team || e.killer)) || "";
    const name = raw ? String(raw).replace(/^\w/, (c) => c.toUpperCase()) : "Arena";
    const color = (hit && hit.color) || "";
    return { name, color, hit };
  }
  g.historyActor = historyActor;
  function revealHistoryTop(el) {
    if (!el || el.clientHeight < 8) return;
    const box = el.getBoundingClientRect();
    const rows = el.querySelectorAll(".ev");
    for (let i = 0; i < rows.length; i++) {
      const row = rows[i];
      const r = row.getBoundingClientRect();
      if (r.bottom <= box.top + 1) continue;
      const meta = row.querySelector("small");
      const top = meta ? meta.getBoundingClientRect().top : r.top;
      const cut = box.top - top;
      if (cut > 1) el.scrollTop = Math.max(0, el.scrollTop - cut - 2);
      break;
    }
  }
  let histAlign = false;
  function stickHistory(el) {
    if (!el || el.dataset.histStick === "0" || histAlign) return;
    histAlign = true;
    const gap = el.scrollHeight - el.scrollTop - el.clientHeight;
    if (gap >= 64) el.scrollTop = el.scrollHeight;
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        revealHistoryTop(el);
        histAlign = false;
      });
    });
  }
  function bindHistory(el) {
    if (!el || el.dataset.histBound) return;
    el.dataset.histBound = "1";
    el.dataset.histStick = "1";
    el.addEventListener("scroll", () => {
      if (histAlign) return;
      const gap = el.scrollHeight - el.scrollTop - el.clientHeight;
      el.dataset.histStick = gap < 64 ? "1" : "0";
    }, { passive: true });
    if (typeof ResizeObserver !== "undefined") {
      new ResizeObserver(() => stickHistory(el)).observe(el);
    }
  }
  g.paintHistory = (el, s) => {
    if (!el) return;
    bindHistory(el);
    const esc = g.esc || ((x) => String(x == null ? "" : x));
    const items = (s.feed || []).slice(0, 40).slice().reverse();
    const key = items.map((e) => e.t + ":" + e.text).join("|");
    const stick = el.dataset.histStick !== "0";
    const fromBottom = el.scrollHeight - el.scrollTop;
    if (key === (el.dataset.histKey || "")) {
      stickHistory(el);
      return;
    }
    el.dataset.histKey = key;
    el.innerHTML = items.map((e) => {
      const actor = historyActor(e, s);
      const reject = g.isRejectFeed(e);
      const c = reject ? "var(--bad)" : (actor.color || "#777");
      const kind = reject ? (e.source || "reject") : e.kind;
      return `<div class="ev${reject ? " reject" : ""}" style="--c:${c}"><small>${fmt(e.t)} · ${esc(actor.name)} · ${esc(kind)}</small> ${esc(g.pluralSoldiers(e.text))}</div>`;
    }).join("");
    if (!stick) el.scrollTop = Math.max(0, el.scrollHeight - fromBottom);
    else {
      el.scrollTop = el.scrollHeight;
      stickHistory(el);
    }
  };

  let delay = 400;
  let ws = null;
  let onSnap = () => {};
  let haveSnap = false;
  let wsOpened = false;
  let gen = 0;
  let timer = 0;
  let staleTimer = 0;
  let lastSnap = null;
  let lastSnapAt = 0;
  // 'Stale' only when the snapshot really is old. At 16x snapshots come in bursts with pauses of
  // several seconds, so a guess from the usual gap flagged running matches; a fixed 20 s does not.
  const STALE_AFTER_MS = 20000;
  const STALE_CHECK_MS = 5000;

  /** The header tag after this long without a snapshot: "" while fresh, else "no update for 25 s". */
  g.staleText = (msSinceSnap) => (msSinceSnap < STALE_AFTER_MS ? "" : `no update for ${Math.round(msSinceSnap / 1000)} s`);

  g.onArenaSnap = (fn) => { onSnap = fn; };

  function wsIsOpen() {
    return !!(ws && ws.readyState === 1);
  }

  function armStaleTimer() {
    if (staleTimer) clearTimeout(staleTimer);
    staleTimer = setTimeout(() => {
      staleTimer = 0;
      if (!haveSnap || g.matchEnded(lastSnap)) return;
      if (!wsIsOpen()) {
        setLive("reconnecting");
        return;
      }
      if (g.staleText(performance.now() - lastSnapAt)) setLive("stale");
      armStaleTimer();  // keep counting the seconds until a snapshot comes
    }, STALE_CHECK_MS);
  }

  function armStale() {
    lastSnapAt = performance.now();
    armStaleTimer();
  }

  function paintConn(fallback) {
    if (g.matchEnded(lastSnap)) { setLive("ended"); return; }
    if (fallback === "reconnecting") { setLive("reconnecting"); return; }
    if (fallback === "stale") { setLive("stale"); return; }
    if (!haveSnap) { setLive(""); return; }
    setLive("live");
  }

  function applySnap(d) {
    if (!d || (!d.match && !d.me && !d.teams)) return;
    haveSnap = true;
    d._at = performance.now();
    lastSnap = d;
    paintConn("live");
    armStale();
    onSnap(d);
  }

  async function pullState() {
    if (!g.ARENA_KEY) return;
    try {
      const r = await fetch("/api/state", { headers: { "Authorization": "Bearer " + g.ARENA_KEY } });
      if (!r.ok) return;
      const d = await r.json();
      applySnap(d);
    } catch (_) { /* first paint is best-effort */ }
  }

  function connect() {
    const my = ++gen;
    if (ws) {
      try { ws.onclose = null; ws.onerror = null; ws.close(); } catch (_) { /* already */ }
    }
    const proto = location.protocol === "https:" ? "wss://" : "ws://";
    const url = proto + location.host + "/ws?key=" + encodeURIComponent(g.ARENA_KEY);
    try { ws = new WebSocket(url); } catch (e) { schedule(); return; }
    ws.onopen = () => {
      if (my !== gen) return;
      wsOpened = true;
      delay = 400;
      if (haveSnap) {
        paintConn("live");
        armStaleTimer();
      }
    };
    ws.onmessage = (m) => {
      if (my !== gen) return;
      let d;
      try { d = JSON.parse(m.data); } catch (_) { return; }
      if (d.type === "error") {
        setLive("offline");
        $("clock") && ($("clock").textContent = "no access");
        return;
      }
      if (d.type === "snap" || d.me || d.teams) applySnap(d);
    };
    ws.onclose = () => {
      if (my !== gen) return;
      if (g.matchEnded(lastSnap)) setLive("ended");
      else if (haveSnap && wsOpened) setLive("reconnecting");
      wsOpened = false;
      schedule();
    };
    ws.onerror = () => { try { ws.close(); } catch (_) {} };
  }

  function schedule() {
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => { timer = 0; pullState(); connect(); }, delay);
    delay = Math.min(delay * 1.5, 5000);
  }

  g.startArena = function startArena(handler) {
    onSnap = handler;
    pullState().then(connect);
  };

  g.adminPost = async function adminPost(action, extra) {
    const u = new URL("/api/admin/action/" + action, location.origin);
    if (extra) Object.entries(extra).forEach(([k, v]) => u.searchParams.set(k, v));
    const r = await fetch(u, { method: "POST", headers: { "Authorization": "Bearer " + g.ARENA_KEY } });
    return r.json();
  };
})(window);
