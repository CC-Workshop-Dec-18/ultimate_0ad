/* Team page: send the team's prompt (POST /api/prompt), show "your prompt for round N", its status
 * (queued, writing, ready, failed) and the code it became (GET /api/prompts, /api/prompts/code). */
(function () {
  const g = window;
  const el = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const key = () => g.ARENA_KEY || "";
  const when = (iso) => { const d = new Date(iso); return isNaN(d) ? esc(iso) : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); };
  const STATUS = {
    queued: "waiting for your engineer", writing: "your engineer is writing the bot", checking: "checking the bot",
    ready: "ready: this bot plays", failed: "failed: your last good bot plays",
  };
  const text = el("pr-text"), send = el("pr-send"), verdict = el("pr-verdict");
  if (!text || !send) return;
  let team = "", current = null, shownCodeFor = "";
  el("pr-name").value = localStorage.getItem("arena_name") || "";

  async function api(path, options) {
    const r = await fetch(path, { ...(options || {}), headers: { "X-Team-Key": key(), ...((options || {}).headers || {}) }, cache: "no-store" });
    const isText = (r.headers.get("content-type") || "").startsWith("text/");
    return { status: r.status, body: isText ? await r.text() : await r.json().catch(() => ({})) };
  }

  function statusLine(generation) {
    if (!generation) return `<span class="tag">${STATUS.queued}</span>`;
    const extra = generation.status === "ready" && generation.sha ? ` · <code>${esc(generation.sha.slice(0, 8))}</code>` : "";
    const reason = generation.status === "failed" && generation.reason ? `<div class="k">${esc(generation.reason)}</div>` : "";
    return `<span class="tag ${generation.status === "ready" ? "ok" : generation.status === "failed" ? "bad" : ""}">${esc(STATUS[generation.status] || generation.status)}</span>${extra}${reason}`;
  }

  async function showCode(prompt) {
    const box = el("pr-code-box");
    if (!prompt || !prompt.generation || prompt.generation.status !== "ready") { box.hidden = true; return; }
    if (shownCodeFor === prompt.id) return;
    const r = await api(`/api/prompts/code?prompt_id=${encodeURIComponent(prompt.id)}`);
    if (r.status !== 200) return;
    el("pr-code").textContent = r.body;
    box.hidden = false;
    shownCodeFor = prompt.id;
  }

  async function refresh() {
    const r = await api("/api/prompts");
    if (r.status !== 200) return;
    const d = r.body;
    team = d.team;
    current = d.current;
    el("pr-round").textContent = `a prompt sent now is for round ${d.next_prompt_round}`;
    el("pr-current").innerHTML = current
      ? `<b>Your prompt for round ${esc(current.round)}</b> · ${esc(current.name || "someone")} at ${when(current.time)}<pre class="prompt-text">${esc(current.text)}</pre>${statusLine(current.generation)}`
      : `<span class="k">No prompt for round ${esc(d.upcoming_round)} yet: your team plays its last bot (or the starter).</span>`;
    el("pr-reuse").hidden = !current;
    el("pr-hist").innerHTML = (d.prompts || []).slice(0, 10).map((p) =>
      `<li>round ${esc(p.round)} · ${esc(p.name || "someone")} at ${when(p.time)} · ${esc((p.generation || {}).status || "queued")} — ${esc(p.text.slice(0, 90))}${p.text.length > 90 ? "…" : ""}</li>`).join("");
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
      verdict.innerHTML = r.status === 200 ? `Sent · for round ${esc(r.body.round)}<div class="k">${esc(r.body.note)}</div>` : esc(errors.join("; ") || "HTTP " + r.status);
      if (r.status === 200) await refresh();
    } finally { send.disabled = false; }
  });
  el("pr-reuse").addEventListener("click", () => { if (current) text.value = current.text; });
  refresh();
  setInterval(refresh, 5000);
})();
