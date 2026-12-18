/* Team page (/team/<slug>): send the team's prompt (POST /api/prompt), show "your prompt for round N", its
 * status (queued, writing, ready, failed) and the code it became (GET /api/prompts, /api/prompts/code).
 * Teams have no secret, so the server shows a prompt's text only once its match ends; until then this page
 * shows the text this browser sent (localStorage), and who sent the others and when. */
(function () {
  const g = window;
  const el = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const when = (iso) => { const d = new Date(iso); return isNaN(d) ? esc(iso) : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); };
  const STATUS = {
    queued: "waiting for your engineer (it usually starts within a minute)", writing: "your engineer is writing the bot", checking: "checking the bot",
    ready: "ready: this bot plays", failed: "failed: your last good bot plays",
  };
  const text = el("pr-text"), send = el("pr-send"), verdict = el("pr-verdict");
  if (!text || !send) return;
  const parts = location.pathname.split("/").filter(Boolean);
  const team = parts[0] === "team" ? parts[1] : (new URLSearchParams(location.search).get("team") || "");
  let current = null, shownCodeFor = "";
  const sentHere = () => { try { return JSON.parse(localStorage.getItem("arena_prompts_" + team) || "{}"); } catch (_) { return {}; } };
  const textOf = (p) => (p.text != null ? p.text : sentHere()[p.id]);
  // Who I am: the /join link's #name=, else the name /join saved in this browser, else what I typed last time.
  function rememberedName() {
    const fromLink = new URLSearchParams(location.hash.slice(1)).get("name");
    if (fromLink) { try { localStorage.setItem("arena_name", fromLink); } catch (_) { /* private mode */ } return fromLink; }
    try { return localStorage.getItem("arena_name") || ""; } catch (_) { return ""; }
  }
  el("pr-name").value = rememberedName();
  window.addEventListener("storage", (event) => { if (event.key === "arena_name" && !el("pr-name").value) el("pr-name").value = event.newValue || ""; });

  async function api(path, options) {
    const r = await fetch(path, { ...(options || {}), cache: "no-store" });
    const isText = (r.headers.get("content-type") || "").startsWith("text/");
    return { status: r.status, body: isText ? await r.text() : await r.json().catch(() => ({})) };
  }

  function statusLine(generation, sentAt) {
    const waitedMin = sentAt ? (Date.now() - new Date(sentAt).getTime()) / 60000 : 0;
    if (!generation && waitedMin >= 3) {
      return `<span class="tag">not picked up yet</span><div class="k">Sent ${Math.floor(waitedMin)} minutes ago and no engineer has started on it: ask the organiser. Your team's last bot (or the house bot) plays until then.</div>`;
    }
    if (!generation) return `<span class="tag">${STATUS.queued}</span>`;
    const extra = generation.status === "ready" && generation.sha ? ` · <code>${esc(generation.sha.slice(0, 8))}</code>` : "";
    const reason = generation.status === "failed" && generation.reason ? `<div class="k">${esc(generation.reason)}</div>` : "";
    return `<span class="tag ${generation.status === "ready" ? "ok" : generation.status === "failed" ? "bad" : ""}">${esc(STATUS[generation.status] || generation.status)}</span>${extra}${reason}`;
  }

  // One rule for everyone: a bot's code shows once the match it plays has ended (409 until then).
  async function showCode(prompt) {
    const box = el("pr-code-box"), later = el("pr-code-later");
    if (!prompt || !prompt.generation || prompt.generation.status !== "ready") { box.hidden = true; later.hidden = true; return; }
    if (shownCodeFor === prompt.id) return;
    const r = await api(`/api/prompts/code?team=${encodeURIComponent(team)}&prompt_id=${encodeURIComponent(prompt.id)}`);
    if (r.status === 409) {
      box.hidden = true; later.hidden = false;
      later.textContent = `Your bot is ready. Its code appears after the match (round ${prompt.round}), for everyone at the same time.`;
      return;
    }
    if (r.status !== 200) return;
    el("pr-code").textContent = r.body;
    box.hidden = false; later.hidden = true;
    shownCodeFor = prompt.id;
  }

  async function refresh() {
    if (!team) return;
    const r = await api(`/api/prompts?team=${encodeURIComponent(team)}`);
    if (r.status !== 200) return;
    const d = r.body;
    current = d.current;
    const body = (p) => { const t = textOf(p); return t != null ? `<pre class="prompt-text">${esc(t)}</pre>` : `<div class="k">${esc(p.hidden || "")}</div>`; };
    el("pr-round").textContent = `a prompt sent now is for round ${d.next_prompt_round}`;
    el("pr-current").innerHTML = current
      ? `<b>Your prompt for round ${esc(current.round)}</b> · ${esc(current.name || "someone")} at ${when(current.time)}${body(current)}${statusLine(current.generation, current.time)}`
      : `<span class="k">No prompt for round ${esc(d.upcoming_round)} yet: your team plays its last bot (or the starter).</span>`;
    el("pr-reuse").hidden = !(current && textOf(current) != null);
    el("pr-hist").innerHTML = (d.prompts || []).slice(0, 10).map((p) => {
      const status = (p.generation || {}).status || "queued";
      const missed = Number(p.round) < Number(d.upcoming_round) && status !== "ready" && status !== "failed";
      const shown = missed ? `<span class="missed">not built before round ${esc(p.round)} started</span>` : esc(status);
      return `<li>round ${esc(p.round)} · ${esc(p.name || "someone")} at ${when(p.time)} · ${shown} — ${esc((textOf(p) || "(text shown after the match)").slice(0, 90))}</li>`;
    }).join("");
    const ready = (d.prompts || []).find((p) => p.generation && p.generation.status === "ready");
    await showCode(current && current.generation && current.generation.status === "ready" ? current : ready);
  }

  send.addEventListener("click", async () => {
    const name = el("pr-name").value.trim();
    localStorage.setItem("arena_name", name);
    send.disabled = true;
    try {
      const r = await api("/api/prompt", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ team, name, prompt: text.value }) });
      const errors = (r.body && r.body.errors) || [];
      verdict.className = "up-verdict " + (r.status === 200 ? "ok" : "bad");
      verdict.innerHTML = r.status === 200
        ? `Sent by ${esc(r.body.name || "you")} at ${when(r.body.time)}, for round ${esc(r.body.round)}.` +
          `<div class="k">Your team's engineer writes the bot from your team's newest prompt for that round (about 2 to 2.5 minutes). Send another to replace it.</div>`
        : esc(errors.join("; ") || "HTTP " + r.status);
      if (r.status === 200) {
        const mine = sentHere(); mine[r.body.id] = text.value;
        localStorage.setItem("arena_prompts_" + team, JSON.stringify(mine));
        text.value = "";  // the sent prompt now shows read-only above; a new one starts empty
        await refresh();
      }
    } finally { send.disabled = false; }
  });
  el("pr-reuse").addEventListener("click", () => { if (current && textOf(current) != null) text.value = textOf(current); });
  refresh();
  setInterval(refresh, 5000);
})();
