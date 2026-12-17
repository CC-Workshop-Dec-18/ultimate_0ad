/* Admin: the nation-teams and the people on them (move, remove), the team count, show key,
   the empty-team setting and the records. */
(function () {
  const el = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const KIND = { live: "Main", scrimmage: "Practice" };
  const NATION_ORDER = ["rome", "athens", "sparta", "gaul", "carthage", "persia", "maurya", "britain"];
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
    const keyCell = `PIN <b class="pin">${esc(team.pin || "—")}</b> <button data-regenerate="${esc(team.slug)}">regenerate PIN</button>` +
      `<br><code class="shown-key">${esc(team.key || "")}</code>`;
    const people = (team.people || []).map(personLine).join("") ||
      `<span class="k">nobody: ${data.empty_slot_mode === "sit_out" ? "sits out" : "house bot plays"}</span>`;
    return `<tr><td><span class="sw" style="background:${esc(team.color || "#888")}"></span> <b>${esc(team.nation)}</b>` +
      ` <span class="secondary">${esc(team.slug)}</span></td>` +
      `<td>${people}</td><td>${team.size}/${team.size_max}${team.is_full ? " <span class='k'>full</span>" : ""}</td>` +
      `<td class="secondary">${esc(team.slack_channel)}<br>${esc(team.linear_project)}</td><td>${keyCell}</td></tr>`;
  }

  function paintTeamCount() {
    const select = el("tm-team-count-select");
    if (document.activeElement !== select) {
      const max = data.team_count_max || NATION_ORDER.length;
      select.innerHTML = Array.from({ length: max }, (_, i) => i + 1)
        .map((n) => `<option value="${n}"${n === data.team_count ? " selected" : ""}>${n}: ${NATION_ORDER.slice(0, n).join(", ")}</option>`).join("");
    }
    select.disabled = !data.can_change_team_count;
    el("tm-team-count-save").disabled = !data.can_change_team_count;
    el("tm-team-count-note").textContent = data.can_change_team_count ? "" : "fixed: the tournament has started";
    const sizeInput = el("tm-team-size-input");
    if (sizeInput && document.activeElement !== sizeInput) sizeInput.value = data.size_max || "";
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
      }).join("");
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
    paintTeamCount();
    if (document.activeElement !== el("tm-empty-mode")) el("tm-empty-mode").value = data.empty_slot_mode;
    paintRecords();
  }

  function findPerson(id) {
    const everyone = (data.teams || []).flatMap((t) => t.people || []).concat(data.people_elsewhere || []);
    return everyone.find((p) => p.id === id) || { id, name: "#" + id };
  }

  el("teams-card").addEventListener("click", async (event) => {
    const button = event.target.closest("button");
    if (!button || !data) return;
    if (button.dataset.regenerate) {
      const slug = button.dataset.regenerate;
      if (!confirm(`New PIN for ${slug}? Its current key stops working at once; tell the team the new key.`)) return;
      const d = await post(`/api/admin/teams/${encodeURIComponent(slug)}/regenerate-pin`);
      say(d.ok ? d.text : (d.error || "regenerate failed"), !d.ok);
      refresh();
    } else if (button.dataset.remove) {
      const person = findPerson(Number(button.dataset.remove));
      if (!confirm(`Remove ${person.name} from ${person.team}? Their team keeps its key and history.`)) return;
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

  el("tm-team-count").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const count = Number(el("tm-team-count-select").value);
    if (!confirm(`Play with ${count} teams: ${NATION_ORDER.slice(0, count).join(", ")}?`)) return;
    const d = await post("/api/admin/team-count", { count });
    say(d.ok ? d.text : (d.error || "team count not changed"), !d.ok);
    el("tm-team-count-select").blur();
    refresh();
  });

  el("tm-team-size").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const size = Number(el("tm-team-size-input").value);
    const d = await post("/api/admin/team-size", { size });
    say(d.ok ? d.text : (d.error || "team size not changed"), !d.ok);
    el("tm-team-size-input").blur();
    refresh();
  });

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
