/* /join: a group makes its team (name + members); the game assigns a nation and shows the key once. */
(function () {
  const el = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  function teamItem(t) {
    return `<li><span class="sw" style="background:${esc(t.color || "#888")}"></span>` +
      `<b>${esc(t.name)}</b> <span class="k">${esc(t.nation || "")}</span>` +
      `<div class="members">${(t.members || []).map(esc).join(", ") || "—"}</div></li>`;
  }

  function showTeams(list, teams) {
    list.innerHTML = teams.length ? teams.map(teamItem).join("") : "<li class='k'>no teams yet</li>";
  }

  async function refresh() {
    try {
      const r = await fetch("/api/join", { cache: "no-store" });
      if (!r.ok) return;
      const s = await r.json();
      showTeams(el("joined-teams"), s.teams || []);
      el("join-room").textContent = s.is_full ? "Every nation is taken." : `${s.slots_free} of ${s.slots_total} nations still free.`;
      if (s.is_full && el("reveal").hidden) showFull(s.teams || []);
    } catch (_) { /* try again on the next poll */ }
  }

  function showFull(teams) {
    el("join-step").hidden = true;
    el("full").hidden = false;
    showTeams(el("full-teams"), teams);
  }

  function showError(text, problems) {
    const box = el("join-error");
    box.hidden = false;
    box.innerHTML = esc(text) + (problems && problems.length > 1 ? "<ul>" + problems.map((p) => `<li>${esc(p)}</li>`).join("") + "</ul>" : "");
  }

  function reveal(d) {
    el("join-step").hidden = true;
    el("full").hidden = true;
    el("reveal").hidden = false;
    el("reveal").style.setProperty("--nation", (d.team && d.team.color) || "#D9561F");
    el("reveal-nation").textContent = "You are " + d.nation;
    el("reveal-team").innerHTML = `<b>${esc(d.team.name)}</b> · ${(d.team.members || []).map(esc).join(", ")}`;
    el("reveal-key").textContent = d.key;
    el("reveal-page").href = d.team_page;
    el("reveal-prompt").textContent = d.prompt;
    window.scrollTo(0, 0);
  }

  el("join-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    el("join-error").hidden = true;
    const send = el("join-send");
    send.disabled = true;
    try {
      const r = await fetch("/api/join", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: el("join-name").value, members: el("join-members").value }),
      });
      const d = await r.json().catch(() => ({ error: "server reply was not JSON" }));
      if (r.ok && d.ok) reveal(d);
      else if (d.code === "arena_full") showFull(d.teams || []);
      else showError(d.error || ("HTTP " + r.status), d.problems);
    } catch (_) {
      showError("Could not reach the server. Try again.");
    }
    send.disabled = false;
    refresh();
  });

  document.querySelectorAll("[data-copy]").forEach((b) => {
    b.addEventListener("click", async () => {
      const text = el(b.getAttribute("data-copy")).textContent;
      try { await navigator.clipboard.writeText(text); b.textContent = "Copied"; }
      catch (_) { b.textContent = "Select and copy"; }
      setTimeout(() => { b.textContent = b.getAttribute("data-copy") === "reveal-key" ? "Copy key" : "Copy prompt"; }, 1800);
    });
  });

  refresh();
  setInterval(refresh, 10000);
})();
