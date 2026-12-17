/* Team page: paste or pick general.py (or a .zip), POST /api/submit, show the verdict and GET /api/bot. */
(function () {
  const g = window;
  const el = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const key = () => g.ARENA_KEY || "";
  const short = (h) => (h ? String(h).slice(0, 12) : "—");
  const when = (iso) => {
    const d = new Date(iso);
    return isNaN(d) ? esc(iso) : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  };

  const code = el("up-code");
  const file = el("up-file");
  const send = el("up-send");
  const verdict = el("up-verdict");
  if (!code || !file || !send) return;

  function showVerdict(status, body) {
    const errs = (body && (body.errors || (body.error ? [body.error] : []))) || [];
    let head;
    let cls;
    if (status === 200 && body && body.status === "accepted") {
      const queued = body.queued_for_round != null ? `queued for round ${esc(body.queued_for_round)}` : "your bot for the next round";
      head = `Accepted · <code>${esc(short(body.hash))}</code> · <span class="queued">${queued}</span>` +
        (body.note ? `<div class="k">${esc(body.note)}</div>` : "") +
        `<div class="k">The practice lane plays it within minutes: see Practice games.</div>`;
      cls = "ok";
    } else if (status === 423) {
      head = "Round is live: bots are locked. Submit again when the next round opens."; cls = "warn";
    } else if (status === 429) {
      head = "Too many uploads. Wait a minute and try again."; cls = "warn";
    } else if (status === 0) {
      head = "Could not reach the server."; cls = "bad";
    } else {
      head = `Rejected (HTTP ${status}). Your previous bot stays live.`; cls = "bad";
    }
    verdict.className = "up-verdict " + cls;
    verdict.innerHTML = `<div>${head}</div>` +
      (errs.length ? `<ul>${errs.map((e) => `<li>${esc(e)}</li>`).join("")}</ul>` : "");
  }

  async function refresh() {
    if (!key()) return;
    let body;
    try {
      const r = await fetch("/api/bot", { headers: { "X-Team-Key": key() }, cache: "no-store" });
      if (!r.ok) return;
      body = await r.json();
    } catch (_) {
      return;
    }
    const cur = body.current;
    const queuedFor = body.queued_for_round;
    el("up-open").textContent = queuedFor != null ? `uploads open · newest bot queued for round ${queuedFor}`
      : (body.uploads_open ? "uploads open" : "round live · locked");
    el("up-open").className = "tag " + (body.uploads_open !== false ? "live" : "rejected");
    el("up-live").innerHTML = cur
      ? `<span class="k">live bot</span> <code>${esc(short(cur.hash))}</code> · ${when(cur.time)} · ${esc((cur.files || []).join(", "))}`
      : `<span class="k">live bot</span> none yet: the starter bot plays for you`;
    el("up-load").hidden = !cur;
    el("up-hist").innerHTML = (body.history || []).map((h) =>
      `<li class="${h.status === "accepted" ? "ok" : "bad"}"><time>${when(h.time)}</time>` +
      `<code>${esc(short(h.hash))}</code> <span class="tag ${h.status === "accepted" ? "live" : "rejected"}">${esc(h.status)}</span>` +
      (h.errors && h.errors.length ? `<div class="up-err">${esc(h.errors[0])}${h.errors.length > 1 ? ` (+${h.errors.length - 1} more)` : ""}</div>` : "") +
      "</li>").join("") || "<li class='k'>no uploads yet</li>";
  }

  async function submit() {
    const picked = file.files && file.files[0];
    const text = code.value;
    if (!picked && !text.trim()) {
      showVerdict(400, { errors: ["paste your general.py or choose a file first"] });
      return;
    }
    const form = new FormData();
    if (picked) form.append("bot", picked, picked.name);
    else form.append("bot", new Blob([text], { type: "text/x-python" }), "general.py");
    send.disabled = true;
    verdict.className = "up-verdict";
    verdict.textContent = "Checking…";
    let status = 0;
    let body = null;
    try {
      const r = await fetch("/api/submit", { method: "POST", headers: { "X-Team-Key": key() }, body: form });
      status = r.status;
      body = await r.json().catch(() => ({ errors: ["server reply was not JSON"] }));
    } catch (_) {
      status = 0;
    }
    send.disabled = false;
    showVerdict(status, body);
    if (status === 200) { file.value = ""; el("up-fname").textContent = ""; document.dispatchEvent(new Event("arena:upload")); }
    refresh();
  }

  async function loadInto(url, headers) {
    try {
      const r = await fetch(url, { headers: headers || {}, cache: "no-store" });
      if (r.ok) { code.value = await r.text(); file.value = ""; el("up-fname").textContent = ""; }
    } catch (_) { /* offline: leave the box as is */ }
  }

  file.addEventListener("change", () => {
    const f = file.files && file.files[0];
    el("up-fname").textContent = f ? `${f.name} · ${f.size} bytes (sent instead of the text box)` : "";
    if (f && /\.py$/i.test(f.name) && f.size < 1024 * 1024) f.text().then((t) => { code.value = t; });
  });
  code.addEventListener("input", () => { if (file.value) { file.value = ""; el("up-fname").textContent = ""; } });
  send.addEventListener("click", submit);
  el("up-load").addEventListener("click", () => loadInto("/api/bot/source", { "X-Team-Key": key() }));
  el("up-starter").addEventListener("click", () => loadInto("/bot/starter/general.py"));

  refresh();
  setInterval(refresh, 15000);
})();
