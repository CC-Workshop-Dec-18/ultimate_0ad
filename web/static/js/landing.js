/* Landing page (/): point "Go to the tournament" at the current tournament, and the copy buttons. */
(function () {
  "use strict";

  const STATE_TEXT = { setup: "Not started yet: join a team now", live: "Playing now", finished: "Finished" };

  /** What the hero button says and where it goes, from GET /api/tournaments. Pure. */
  function tournamentTarget(payload) {
    const list = (payload && payload.tournaments) || [];
    const current = list.find((entry) => entry.id === (payload && payload.current));
    if (!current) {
      return { href: "/tournaments", label: "No tournament yet", note: list.length ? "See past tournaments" : "", isCurrent: false };
    }
    const round = current.current_round && current.rounds_planned ? ` · round ${current.current_round} of ${current.rounds_planned}` : "";
    const name = current.name || "The tournament";
    return { href: current.href || `/tournaments/${encodeURIComponent(current.id)}`, label: "Go to the tournament",
             note: `${name} · ${STATE_TEXT[current.state] || current.state || ""}${current.state === "live" ? round : ""}`, isCurrent: true };
  }

  function show(target) {
    const button = document.getElementById("land-tournament");
    const note = document.getElementById("land-tournament-note");
    const join = document.getElementById("land-join");
    button.href = target.href;
    button.textContent = target.label;
    button.classList.toggle("is-quiet", !target.isCurrent);
    note.textContent = target.note;
    if (join) join.href = target.href;
  }

  async function loadTournament() {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 8000);
    try {
      const response = await fetch("/api/tournaments", { signal: controller.signal, headers: { Accept: "application/json" } });
      if (!response.ok) throw new Error(String(response.status));
      show(tournamentTarget(await response.json()));
    } catch (error) {
      show({ href: "/tournaments", label: "Go to the tournament", note: "", isCurrent: true });
    } finally {
      clearTimeout(timer);
    }
  }

  /** "Which table are you at?": one button per team of the tournament people can join now (GET /api/join),
      each to /join?team=<slug>; [] when none is open. Pure. */
  function tableButtons(payload) {
    if (!payload || !(payload.tournaments || []).length) return [];
    return (payload.teams || []).map((team) => ({ slug: team.slug, number: Number(team.number) || 0, name: team.name || team.nation || team.slug, color: team.color || "#888",
      href: "/join?team=" + encodeURIComponent(team.slug), isFull: !!team.is_full }));
  }

  /** Dark text on a light team colour, white on a dark one (the same rule as the table cards). Pure. */
  function inkOn(color) {
    let raw = String(color || "").replace("#", "");
    if (raw.length === 3) raw = raw.split("").map((c) => c + c).join("");
    const [r, g, b] = [0, 2, 4].map((i) => parseInt(raw.slice(i, i + 2), 16));
    if ([r, g, b].some(Number.isNaN)) return "#ffffff";
    return 0.299 * r + 0.587 * g + 0.114 * b > 160 ? "#1c1c1e" : "#ffffff";
  }

  const escapeHtml = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  async function loadTables() {
    try {
      const response = await fetch("/api/join", { cache: "no-store", headers: { Accept: "application/json" } });
      if (!response.ok) return;
      const buttons = tableButtons(await response.json());
      if (!buttons.length) return;
      document.getElementById("land-table-row").innerHTML = buttons.map((b) =>
        `<a class="land-table${b.isFull ? " is-full" : ""}" href="${escapeHtml(b.href)}" style="--c:${escapeHtml(b.color)};--ink:${inkOn(b.color)}">` +
        `<span class="land-table-name">${b.number ? `${b.number} · ` : ""}${escapeHtml(b.name)}</span>${b.isFull ? '<span class="land-table-full">full</span>' : ""}</a>`).join("");
      document.getElementById("land-tables").hidden = false;
    } catch (_) { /* fail soft: the rest of the page still works */ }
  }

  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    try { document.execCommand("copy"); } finally { area.remove(); }
    return Promise.resolve();
  }

  if (typeof module !== "undefined" && module.exports) module.exports = { tournamentTarget, tableButtons, inkOn };  // node tests
  if (typeof document === "undefined") return;

  document.addEventListener("click", (event) => {
    const button = event.target.closest(".land-copy");
    if (!button) return;
    copyText(button.dataset.copy || "").then(() => {
      button.textContent = "Copied";
      button.classList.add("is-done");
      setTimeout(() => { button.textContent = "Copy"; button.classList.remove("is-done"); }, 1600);
    }, () => { button.textContent = "Select and copy"; });
  });

  loadTables();
  loadTournament();
})();
