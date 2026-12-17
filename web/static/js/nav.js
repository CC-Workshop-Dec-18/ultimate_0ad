/* One persistent tab bar on every page. The key comes from the URL, so it carries across pages. */
(function () {
  const parts = location.pathname.split("/").filter(Boolean);
  const prefix = parts[0], key = parts[1] || "";
  if (!key || !["t", "spectator", "admin", "history"].includes(prefix)) return;
  const ICON = {
    live: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="3.2" fill="currentColor"/><path d="M5.6 5.6a9 9 0 0 0 0 12.8M18.4 5.6a9 9 0 0 1 0 12.8M8.4 8.4a5 5 0 0 0 0 7.2M15.6 8.4a5 5 0 0 1 0 7.2" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
    past: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h10" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
    season: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 20V10M12 20V4M19 20v-7" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/></svg>',
    tourn: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 4h10v5a5 5 0 0 1-10 0zM7 6H4v1a3 3 0 0 0 3 3M17 6h3v1a3 3 0 0 1-3 3M12 14v4M8 20h8" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    versions: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 18l5-6 4 3 7-9" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    rounds: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8.5" fill="none" stroke="currentColor" stroke-width="2"/><path d="M12 7v5l3.5 2" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
    mine: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 4 6v6c0 4.4 3.2 7.6 8 9 4.8-1.4 8-4.6 8-9V6z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/></svg>',
  };
  const livePath = { t: "/t/", spectator: "/spectator/", admin: "/admin/", history: null };

  function active(role, me) {
    if (prefix !== "history") return parts[2] === "tournament" ? "tourn" : parts[2] === "versions" ? "versions" : parts[2] === "rounds" ? "rounds" : "live";
    const sub = parts[2];
    if (sub === "season") return "season";
    if (sub === "team") return decodeURIComponent(parts[3] || "") === me && role === "team" ? "mine" : "season";
    return "past";
  }
  function build(role, me) {
    const live = prefix === "history" ? (livePath[{ team: "t", spectator: "spectator", admin: "admin" }[role]] || "/t/") + key : "/" + prefix + "/" + key;
    const tabs = [
      ["live", "Live match", live],
      ["past", "Past matches", "/history/" + key],
      ["season", "Season stats", "/history/" + key + "/season"],
    ];
    const base = "/" + ({ team: "t", spectator: "spectator", admin: "admin" }[role] || "t") + "/" + key;
    tabs.splice(1, 0, ["rounds", "Rounds", base + "/rounds"], ["tourn", "Tournament", base + "/tournament"]);
    if (role === "team") tabs.push(["versions", "My versions", base + "/versions"]);
    if (role === "team" && me) tabs.push(["mine", "My team", "/history/" + key + "/team/" + encodeURIComponent(me)]);
    const cur = active(role, me);
    const nav = document.createElement("nav");
    nav.className = "tabbar";
    nav.setAttribute("aria-label", "Sections");
    nav.innerHTML = tabs.map(([id, label, href]) =>
      `<a href="${href}" class="tab ${id === cur ? "on" : ""}" ${id === cur ? 'aria-current="page"' : ""}>${ICON[id]}<span>${label}</span></a>`).join("");
    const header = document.querySelector("header");
    if (header) header.after(nav); else document.body.prepend(nav);
    document.body.classList.add("hasnav");
  }
  const direct = { t: "team", spectator: "spectator", admin: "admin" }[prefix];
  if (direct) {
    if (direct !== "team") return build(direct, "");
  }
  fetch("/api/whoami", { headers: { "Authorization": "Bearer " + key } }).then((r) => r.json()).then((w) => build(w.role, w.slug || "")).catch(() => {});
})();
