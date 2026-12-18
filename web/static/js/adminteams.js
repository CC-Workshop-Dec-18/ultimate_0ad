/* Admin: the nation-teams and the people on them (move, remove) and the records. Which teams play, the
   team size and the empty-team rule are set by New tournament (adminmaker.js). */
(function () {
  const el = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const KIND = { live: "Main", scrimmage: "Practice" };
  const auth = () => ({ "Authorization": "Bearer " + window.ARENA_KEY, "Content-Type": "application/json" });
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

  function moveSelect(person) {
    const options = (data.teams || []).filter((t) => t.slug !== person.team)
      .map((t) => `<option value="${esc(t.slug)}"${t.is_full ? " disabled" : ""}>${esc(t.nation)}${t.is_full ? " (full)" : ""}</option>`).join("");
    return `<select data-move="${person.id}" aria-label="Move ${esc(person.name)}"><option value="">move to…</option>${options}</select>`;
  }

  function personLine(person) {
    return `<div class="person"><span>${esc(person.name)}</span>${moveSelect(person)}` +
      `<button data-remove="${person.id}">remove</button></div>`;
  }

  function row(team) {
    const pageCell = `<a href="/team/${esc(team.slug)}" target="_blank" rel="noopener">/team/${esc(team.slug)}</a>`;
    const people = (team.people || []).map(personLine).join("") ||
      `<span class="k">nobody: ${data.empty_slot_mode === "sit_out" ? "sits out" : "house bot plays"}</span>`;
    return `<tr><td><span class="sw" style="background:${esc(team.color || "#888")}"></span> <b>${esc(team.nation)}</b>` +
      ` <span class="secondary">${esc(team.slug)}</span></td>` +
      `<td>${people}</td><td>${team.size}/${team.size_max}${team.is_full ? " <span class='k'>full</span>" : ""}</td>` +
      `<td class="secondary">${esc(team.slack_channel)}<br>${esc(team.linear_project)}</td><td>${pageCell}</td></tr>`;
  }

  function paintElsewhere() {
    const people = data.people_elsewhere || [];
    el("tm-elsewhere").innerHTML = people.length
      ? `<p class="k">On a team that no longer plays (move them):</p><table class="admin-teams"><tbody>` +
        people.map((person) => `<tr><td>${esc(person.team)}</td><td>${personLine(person)}</td></tr>`).join("") + "</tbody></table>"
      : "";
  }

  function paintRecords() {
    const versions = data.versions || [];
    el("tm-records").innerHTML = "<tr><th>Team</th><th>Kind</th><th>Games</th><th>W</th><th>L</th><th>Avg score</th><th>Per bot version (W/G)</th></tr>" +
      (data.records || []).map((r) => {
        const per = versions.filter((v) => v.workshop_team_id === r.workshop_team_id && v.kind === r.kind)
          .map((v) => `v${v.version_no}: ${v.wins}/${v.games}`).join(", ");
        return `<tr><td><b>${esc(r.name)}</b><div class="secondary">${(r.members || []).map(esc).join(", ")}</div></td><td>${KIND[r.kind] || esc(r.kind)}</td>` +
          `<td>${r.games}</td><td>${r.wins}</td><td>${r.losses}</td><td>${Number(r.average_score).toFixed(2)}</td>` +
          `<td class="secondary">${per}</td></tr>`;
      }).join("") || `<tr><td colspan="7" class="empty">No games recorded yet: each team's record appears after its first match.</td></tr>`;
  }

  function paint() {
    if (!data) return;
    const teams = data.teams || [];
    const peopleCount = teams.reduce((sum, t) => sum + t.size, 0);
    el("tm-count").textContent = `${teams.length} teams · ${peopleCount} people · max ${data.size_max} per team`;
    // Do not repaint the table while the admin has a "move to" select open.
    if (!(document.activeElement && document.activeElement.matches("#teams-card select[data-move]"))) {
      el("tm-rows").innerHTML = teams.map(row).join("") || "<tr><td colspan='5' class='k'>no teams</td></tr>";
      paintElsewhere();
    }
    paintRecords();
  }

  function findPerson(id) {
    const everyone = (data.teams || []).flatMap((t) => t.people || []).concat(data.people_elsewhere || []);
    return everyone.find((p) => p.id === id) || { id, name: "#" + id };
  }

  el("teams-card").addEventListener("click", async (event) => {
    const button = event.target.closest("button");
    if (!button || !data) return;
    if (button.dataset.remove) {
      const person = findPerson(Number(button.dataset.remove));
      if (!confirm(`Remove ${person.name} from ${person.team}? Their team keeps its bot and history.`)) return;
      const d = await post(`/api/admin/people/${person.id}/remove`);
      say(d.ok ? d.text : (d.error || "remove failed"), !d.ok);
      refresh();
    }
  });

  el("teams-card").addEventListener("change", async (event) => {
    const select = event.target.closest("select[data-move]");
    if (!select || !select.value) return;
    const person = findPerson(Number(select.dataset.move));
    const d = await post(`/api/admin/people/${person.id}/move`, { team: select.value });
    say(d.ok ? d.text : (d.error || "move failed"), !d.ok);
    select.blur();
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
