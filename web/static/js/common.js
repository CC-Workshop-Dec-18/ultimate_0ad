/* Shared: key from path, first paint via /api/state, auto-reconnect WS. */
(function (g) {
  const path = location.pathname.replace(/\/+$/, "");
  const parts = path.split("/").filter(Boolean);
  g.ARENA_ROLE = parts[0] === "t" ? "team" : parts[0] || "home";
  g.ARENA_KEY = parts[1] || new URLSearchParams(location.search).get("key") || "";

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
  g.setLive = (state) => {
    const el = $("live");
    if (!el) return;
    el.className = "live " + state;
    el.textContent = state === "live" ? "live" : state === "reconnecting" ? "reconnecting" : "offline";
  };
  g.ready = () => { document.body.dataset.ready = "1"; };

  let delay = 400;
  let ws = null;
  let onSnap = () => {};
  let haveSnap = false;
  let wsOpened = false;
  let gen = 0;
  let timer = 0;

  g.onArenaSnap = (fn) => { onSnap = fn; };

  function applySnap(d) {
    if (!d || (!d.match && !d.me && !d.teams)) return;
    haveSnap = true;
    d._at = performance.now();
    setLive("live");
    onSnap(d);
  }

  async function pullState() {
    if (!g.ARENA_KEY) return;
    try {
      const r = await fetch("/api/state?key=" + encodeURIComponent(g.ARENA_KEY));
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
      setLive("live");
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
      if (haveSnap && wsOpened) setLive("reconnecting");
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
    u.searchParams.set("key", g.ARENA_KEY);
    if (extra) Object.entries(extra).forEach(([k, v]) => u.searchParams.set(k, v));
    const r = await fetch(u, { method: "POST" });
    return r.json();
  };
})(window);
