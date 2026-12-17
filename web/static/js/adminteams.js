/* Admin: teams of people (show key, rename, free, remove, assign), the empty-nation setting, records. */
(function () {
  const el = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const KIND = { live: "Main", scrimmage: "Practice" };
  const auth = () => ({ "Authorization": "Bearer " + window.ARENA_KEY, "Content-Type": "application/json" });
  const shownKeys = {};
  let data = null;

  function say(text, bad) {
    const t = el("toast");
    if (!t) return;
    t.textContent = (bad ? "FAILED: " : "") + text;
    t.style.display = "block";
    clearTimeout(say._t);
    say._t = setTimeout(() => { t.style.display = "none"; }, 2600);
  }

  async function post(path, body) {
    try {
      const r = await fetch(path, { method: "POST", headers: auth(), body: JSON.stringify(body || {}) });
      const d = await r.json().catch(() => ({}));
      return { ok: r.ok && d.ok !== false, ...d };
    } catch (e) {
      return { ok: false, error: "web server unreachable" };
    }
  }

  function row(t) {
    const shown = shownKeys[t.id];
    const keyCell = !t.holds_key ? "<span class='k'>none (freed)</span>"
      : shown ? `<code class="shown-key">${esc(shown)}</code>` : `<button data-act="show-key" data-id="${t.id}">show key</button>`;
    const free = (data.free_slots || []).map((s) => `<option value="${esc(s.slug)}">${esc(s.nation)}</option>`).join("");
    const actions = t.removed ? "<span class='k'>removed</span>" : [
      `<button data-act="rename" data-id="${t.id}">rename</button>`,
      t.holds_key ? `<button data-act="free" data-id="${t.id}">free nation</button>` : (free ? `<select data-assign="${t.id}"><option value="">assign…</option>${free}</select>` : ""),
      `<button data-act="remove" data-id="${t.id}">remove</button>`,
    ].join(" ");
    return `<tr class="${t.removed ? "k" : ""}"><td><b>${esc(t.name)}</b> <span class="secondary">#${t.id}</span></td>` +
      `<td>${(t.members || []).map(esc).join(", ") || "—"}</td>` +
      `<td>${t.nation ? `<span class="sw" style="background:${esc(t.color)}"></span> ${esc(t.nation)}` : "—"}</td>` +
      `<td>${keyCell}</td><td>${actions}</td></tr>`;
  }

  function paint() {
    if (!data) return;
    const active = (data.teams || []).filter((t) => !t.removed);
    el("tm-count").textContent = `${active.filter((t) => t.holds_key).length} of ${(data.nations || []).length} nations taken`;
    el("tm-rows").innerHTML = (data.teams || []).map(row).join("") || "<tr><td colspan='5' class='k'>no teams yet: share /join</td></tr>";
    if (document.activeElement !== el("tm-empty-mode")) el("tm-empty-mode").value = data.empty_slot_mode;
    const versions = data.versions || [];
    el("tm-records").innerHTML = "<tr><th>Team</th><th>Kind</th><th>Games</th><th>W</th><th>L</th><th>Avg score</th><th>Nations</th><th>Per bot version (W/G)</th></tr>" +
      (data.records || []).map((r) => {
        const per = versions.filter((v) => v.workshop_team_id === r.workshop_team_id && v.kind === r.kind)
          .map((v) => `v${v.version_no}: ${v.wins}/${v.games}`).join(", ");
        return `<tr><td><b>${esc(r.name)}</b><div class="secondary">${(r.members || []).map(esc).join(", ")}</div></td><td>${KIND[r.kind] || esc(r.kind)}</td>` +
          `<td>${r.games}</td><td>${r.wins}</td><td>${r.losses}</td><td>${Number(r.average_score).toFixed(2)}</td>` +
          `<td class="secondary">${(r.nations || []).map(esc).join(", ")}</td><td class="secondary">${per}</td></tr>`;
      }).join("");
    el("tm-rows").querySelectorAll("button[data-act]").forEach((b) => b.addEventListener("click", () => act(b.dataset.act, Number(b.dataset.id))));
    el("tm-rows").querySelectorAll("select[data-assign]").forEach((s) => s.addEventListener("change", () => {
      if (s.value) act("assign", Number(s.dataset.assign), { slot: s.value });
    }));
  }

  async function act(action, id, body) {
    const team = (data.teams || []).find((t) => t.id === id) || { name: "#" + id };
    if (action === "rename") {
      const name = prompt("New name for " + team.name, team.name);
      if (!name) return;
      body = { name };
    }
    if (action === "remove" && !confirm(`Remove ${team.name}? Its history stays; its nation is freed.`)) return;
    if (action === "free" && !confirm(`Free ${team.nation} from ${team.name}? The team keeps its history but loses the key.`)) return;
    const d = await post(`/api/admin/teams/${id}/${action}`, body);
    if (action === "show-key" && d.ok) { shownKeys[id] = d.key || "none"; paint(); return; }
    say(d.ok ? (d.text || action) : (d.error || action), !d.ok);
    refresh();
  }

  el("tm-empty").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const d = await post("/api/admin/empty-slot-mode", { mode: el("tm-empty-mode").value });
    say(d.ok ? d.text : (d.error || "save failed"), !d.ok);
    refresh();
  });

  async function refresh() {
    try {
      const r = await fetch("/api/admin/teams", { headers: auth(), cache: "no-store" });
      if (!r.ok) return;
      data = await r.json();
      paint();
    } catch (_) { /* next poll */ }
  }
  refresh();
  setInterval(refresh, 5000);
})();
