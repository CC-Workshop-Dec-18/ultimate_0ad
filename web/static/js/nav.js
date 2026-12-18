/* One top bar on every page, /docs included (FLOW-2): "0 A.D. Arena" (to /tournaments) · Tournaments ·
   Setup (Mason, Dec 18: /setup, the laptop checklist) · Docs for agents · Report a bug. Nothing else: a tournament's teams, leaderboard and live map sit in its
   sidebar (tsidebar.js), and team pages are reached from there. web/api_docs.py prints the same bar
   on /docs (keep the two in step). On an admin page (/admin/<key>/...) a second row links back to that
   key's pages. Load it in <head>: on admin pages it also stops polling once the server says the key is
   unknown (a stale link after a restart would otherwise retry until the IP is locked out). */
(function (root) {
  const BRAND = ["0 A.D. Arena", "/tournaments"];
  const MAIN = [
    ["tournaments", "Tournaments", "/tournaments"],
    ["setup", "Setup", "/setup"],
    ["docs", "Docs for agents", "/docs"],
    ["report", "Report a bug", "/report"],
  ];
  const TEAMS = [
    ["rome", "Rome"], ["athens", "Athens"], ["sparta", "Sparta"], ["gaul", "Gaul"],
    ["carthage", "Carthage"], ["persia", "Persia"], ["maurya", "Maurya"], ["britain", "Britain"],
  ];
  // Phones keep the same three items (the row wraps); only admin pages add a small bottom bar.
  const BOTTOM = [];
  const DEAD_KEY_TEXT = "This link no longer works.";
  const SLUG = /^[a-z0-9_-]{1,40}$/;
  const TOURNAMENT_ID = /^[A-Za-z0-9_.:-]{1,64}$/;

  /** The admin key in the path, or "" on every other page. */
  function adminKey(pathname) {
    const parts = pathname.split("/").filter(Boolean);
    return parts[0] === "admin" && parts[1] ? decodeURIComponent(parts[1]) : "";
  }

  /** Where "My team" goes: the remembered tournament team view, else /join. Pure. */
  function myTeamHref(me) {
    const id = me && String(me.tournament_id || ""), team = me && String(me.team || "");
    return id && team && TOURNAMENT_ID.test(id) && SLUG.test(team) ? `/tournaments/${encodeURIComponent(id)}/team/${team}` : "/join";
  }

  function mainActive(pathname) {
    const path = pathname.replace(/\/+$/, "") || "/";
    if (path === "/docs" || path === "/redoc") return "docs";
    if (path === "/report") return "report";
    if (path === "/setup") return "setup";
    // Everything inside a tournament (its page, team pages, rounds, the live view) lights Tournaments.
    if (path === "/standings" || path === "/tournaments" || path.startsWith("/tournaments/")) return "tournaments";
    if (path === "/rounds" || path.startsWith("/rounds/") || path === "/live" || path === "/spectate") return "tournaments";
    if (path === "/join" || path === "/team" || path.startsWith("/team/")) return "tournaments";
    return "";
  }

  function adminActive(pathname) {
    const sub = pathname.replace(/\/+$/, "").split("/").filter(Boolean)[2];
    return sub === "rounds" || sub === "tournament" ? sub : "page";
  }

  /** The whole bar for a path: pure, so it is tested without a browser. A not-found page lights no item. */
  function navModel(pathname, notFound = false, me = null) {
    const mainOn = notFound ? "" : mainActive(pathname);
    const main = MAIN.map(([id, label, href]) => ({ id, label, href, on: id === mainOn }));
    const path = pathname.replace(/\/+$/, "");
    const teams = TEAMS.map(([slug, name]) => ({ slug, name, href: "/team/" + slug, on: !notFound && path === "/team/" + slug }));
    const key = adminKey(pathname);
    const bottom = BOTTOM.map((id) => main.find((item) => item.id === id));
    const brand = { label: BRAND[0], href: BRAND[1] };
    if (!key) return { brand, main, teams, bottom, tabs: [] };
    const base = "/admin/" + encodeURIComponent(key);
    const tabOn = adminActive(pathname);
    const tabs = [["page", "Admin", base], ["rounds", "Rounds", base + "/rounds"], ["tournament", "Tournament", base + "/tournament"]]
      .map(([id, label, href]) => ({ id, label, href, on: id === tabOn }));
    bottom.push({ id: "admin", label: "Admin", href: base, on: tabOn === "page" });
    return { brand, main, teams, bottom, tabs };
  }

  /** What a response says about the key: "dead" (unknown key), "locked" (too many wrong keys) or "". */
  function keyVerdict(status, body) {
    const error = String((body && (body.error || body.detail)) || "");
    // Only admin pages run this guard, and the admin key is the only key left: a 403 that says the
    // key is unknown or not the admin's means this link is dead.
    if (status === 403 && (error === "unknown key" || error === "admin key required")) return "dead";
    if (status === 429 && error.startsWith("too many wrong keys")) return "locked";
    return "";
  }

  function renderNav(model) {
    const current = (on) => (on ? ' aria-current="page"' : "");
    const link = (item, cls) => `<a class="${cls}${item.on ? " on" : ""}" href="${item.href}"${current(item.on)}>${item.label}</a>`;
    const teamsMenu = (item, cls) => `<details class="nav-teams${item.on ? " on" : ""}"><summary class="${cls}${item.on ? " on" : ""}">${item.label}</summary>`
      + `<div class="nav-teamlist">${model.teams.map((team) => `<a class="nav-team${team.on ? " on" : ""}" href="${team.href}"${current(team.on)}>${team.name}</a>`).join("")}</div></details>`;
    const item = (entry, cls) => (entry.id === "teams" ? teamsMenu(entry, cls) : link(entry, cls));
    const items = model.main.map((entry) => item(entry, "nav-item")).join("");
    const brand = model.brand || { label: BRAND[0], href: BRAND[1] };
    const main = `<a class="nav-brand" href="${brand.href}">${brand.label}</a><div class="nav-main">${items}</div>`;
    const tabs = model.tabs.length ? `<div class="nav-tabs" aria-label="Admin pages">${model.tabs.map((item) => link(item, "nav-tab")).join("")}</div>` : "";
    const bottom = model.bottom.length ? `<div class="nav-bottom" aria-label="Quick links">${model.bottom.map((entry) => item(entry, "nav-bar")).join("")}</div>` : "";
    return `<div class="nav-row">${main}</div>${tabs}${bottom}`;
  }

  /** The page a bug report names: the path only, an admin or team key replaced. Pure. */
  function safeReportPage(pathname) {
    const path = String(pathname || "/").split("?")[0].split("#")[0] || "/";
    const parts = path.split("/");
    if (parts[1] === "admin" && parts[2]) return "/admin/…" + (parts.length > 3 ? "/" + parts.slice(3).join("/") : "");
    if (parts[1] === "t" && parts[2]) return "/t/…";
    return path.slice(0, 300);
  }

  /** A team's display name ("Britain") from its slug; the slug itself if unknown. */
  function nationName(slug) {
    const found = TEAMS.find(([id]) => id === String(slug || "").toLowerCase());
    return found ? found[1] : String(slug || "");
  }

  /** The person this browser joined as ({name, tournament_id, team}), or null. */
  function rememberedMe() {
    try { return JSON.parse(root.localStorage.getItem("arena_me") || "null"); } catch (_) { return null; }
  }

  const api = { navModel, keyVerdict, adminKey, renderNav, nationName, myTeamHref, safeReportPage, DEAD_KEY_TEXT };
  if (typeof module === "object" && module.exports) module.exports = api;
  if (typeof window === "undefined" || typeof document === "undefined") return;
  root.ArenaNav = api;

  // ---- in the browser ------------------------------------------------------------------
  const key = adminKey(location.pathname);
  let verdict = "";

  function sameOrigin(url) {
    try { return new URL(url, location.href).origin === location.origin; } catch (_) { return false; }
  }

  function showStop(kind, detail) {
    const apply = () => {
      if (document.getElementById("key-stop")) return;
      const box = document.createElement("div");
      box.id = "key-stop";
      box.className = "key-stop";
      box.setAttribute("role", "alert");
      box.innerHTML = kind === "locked"
        ? `<strong>Too many wrong keys from this address.</strong> <span></span> Then open your link from <a href="/join">/join</a> again.`
        : `<strong>${DEAD_KEY_TEXT}</strong> Get a new one at <a href="/join">/join</a>.`;
      if (kind === "locked") box.querySelector("span").textContent = detail || "";
      const nav = document.getElementById("site-nav");
      if (nav) nav.after(box); else document.body.prepend(box);
      document.body.classList.add("key-stopped");
    };
    if (document.body) apply(); else document.addEventListener("DOMContentLoaded", apply);
  }

  function stop(kind, detail) {
    if (verdict) return;
    verdict = kind;
    showStop(kind, detail);
  }

  // Once the key is dead, every same-origin request fails here without reaching the server.
  if (key && root.fetch) {
    const realFetch = root.fetch.bind(root);
    root.fetch = function (input, init) {
      const url = typeof input === "string" ? input : (input && input.url) || String(input);
      if (!sameOrigin(url)) return realFetch(input, init);
      if (verdict) return Promise.reject(new Error("key stopped: " + verdict));
      return realFetch(input, init).then((response) => {
        if (response.status === 403 || response.status === 429) {
          response.clone().json().then((body) => {
            const kind = keyVerdict(response.status, body);
            if (kind) stop(kind, body.error);
          }).catch(() => {});
        }
        return response;
      });
    };
    const RealSocket = root.WebSocket;
    if (RealSocket) {
      root.WebSocket = function (url, protocols) {
        if (verdict) throw new Error("key stopped: " + verdict);
        return protocols === undefined ? new RealSocket(url) : new RealSocket(url, protocols);
      };
      root.WebSocket.prototype = RealSocket.prototype;
      ["CONNECTING", "OPEN", "CLOSING", "CLOSED"].forEach((name) => { root.WebSocket[name] = RealSocket[name]; });
    }
  }

  function mount() {
    const old = document.getElementById("site-nav");
    const nav = old || document.createElement("nav");
    nav.id = "site-nav";
    nav.className = "site-nav";
    nav.setAttribute("aria-label", "Site");
    nav.innerHTML = renderNav(navModel(location.pathname, document.body.dataset.page === "notfound", rememberedMe()));
    if (!old) document.body.prepend(nav);
    // Report a bug names the page it came from, without an admin key or a query (same rule as footer.js).
    const report = nav.querySelector('a[href="/report"]');
    if (report && location.pathname !== "/report") report.href = "/report?from=" + encodeURIComponent(safeReportPage(location.pathname));
    document.body.classList.add("hasnav");
    document.body.classList.toggle("hasbottom", !!nav.querySelector(".nav-bottom"));
    const measure = () => document.body.style.setProperty("--tabh", nav.offsetHeight + "px");
    measure();
    if (root.ResizeObserver) new ResizeObserver(measure).observe(nav);
  }

  // The Teams menu is a <details>: close it on Escape (focus back on its summary) and on a click outside it.
  function closeMenus(except) {
    document.querySelectorAll("details.nav-teams[open]").forEach((menu) => { if (menu !== except) menu.open = false; });
  }

  function watchMenus() {
    document.addEventListener("click", (event) => closeMenus(event.target.closest && event.target.closest("details.nav-teams")));
    document.addEventListener("keydown", (event) => {
      if (event.key !== "Escape") return;
      const open = document.querySelector("details.nav-teams[open]");
      if (!open) return;
      closeMenus(null);
      open.querySelector("summary").focus();
    });
  }

  function start() { mount(); watchMenus(); }
  if (document.body) start(); else document.addEventListener("DOMContentLoaded", start);
})(typeof window !== "undefined" ? window : globalThis);
