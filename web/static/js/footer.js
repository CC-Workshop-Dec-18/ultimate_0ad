/* 'Report a bug' links name the page they came from: /report?from=<this page>. FLOW-2: the link lives in the
   top bar (nav.js), so this file no longer draws a footer; it keeps the pure helpers.
   The page path is cleaned first (`safePage`): an admin path carries the admin key and a query can
   carry ?key=, and neither may reach a bug report. Pure parts are exported for tests. */
(function (root) {
  /** The page to name in a report: the path only, with an admin key replaced. */
  function safePage(pathname) {
    const path = String(pathname || "/").split("?")[0].split("#")[0] || "/";
    const parts = path.split("/");
    if (parts[1] === "admin" && parts[2]) return "/admin/…" + (parts.length > 3 ? "/" + parts.slice(3).join("/") : "");
    if (parts[1] === "t" && parts[2]) return "/t/…";
    return path.slice(0, 300);
  }

  function reportHref(pathname) {
    return "/report?from=" + encodeURIComponent(safePage(pathname));
  }

  const api = { safePage, reportHref };
  if (typeof module === "object" && module.exports) module.exports = api;
  if (typeof window === "undefined" || typeof document === "undefined") return;
  root.ArenaFooter = api;

  const CSS = ".site-foot{text-align:center;padding:18px 12px 18px;font:14px/1.4 Inter,ui-sans-serif,system-ui,sans-serif;color:var(--dim,#A1A1A8)}"
    + ".site-foot a{color:var(--dim,#A1A1A8);display:inline-block;min-height:44px;line-height:44px;padding:0 8px}"
    + "@media (max-width:719px){body.hasnav .site-foot{padding-bottom:72px}}";

  function mount() {
    if (document.getElementById("site-foot")) return;
    const style = document.createElement("style");
    style.textContent = CSS;
    document.head.appendChild(style);
    const foot = document.createElement("footer");
    foot.id = "site-foot";
    foot.className = "site-foot";
    const link = document.createElement("a");
    link.href = location.pathname === "/report" ? "/report" : reportHref(location.pathname);
    link.textContent = "Report a bug";
    foot.appendChild(link);
    document.body.appendChild(foot);
  }
  root.ArenaFooter.mount = mount;  // not drawn by default (FLOW-2); kept for a page that wants it
})(typeof window !== "undefined" ? window : globalThis);
