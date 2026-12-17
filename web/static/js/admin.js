(function () {
  let snap = null;
  loopMinimap("map", () => snap, { fog: false, frame: "map" });

  function toast(text) {
    const el = $("toast");
    el.textContent = text;
    el.style.display = "block";
    clearTimeout(toast._t);
    toast._t = setTimeout(() => { el.style.display = "none"; }, 2400);
  }

  function showError(text) {
    const el = $("errbar");
    if (!text) { el.hidden = true; el.textContent = ""; return; }
    el.hidden = false;
    el.textContent = "Action failed: " + text;
  }

  const esc = (x) => String(x == null ? "" : x).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  async function post(path, params) {
    const u = new URL(path, location.origin);
    Object.entries(params || {}).forEach(([k, v]) => u.searchParams.set(k, v));
    try {
      const r = await fetch(u, { method: "POST", headers: { "Authorization": "Bearer " + ARENA_KEY } });
      const d = await r.json().catch(() => ({}));
      if (!r.ok && d.ok === undefined) d.ok = false;
      if (!d.error && d.detail) d.error = typeof d.detail === "string" ? d.detail : JSON.stringify(d.detail);
      return d;
    } catch (e) {
      return { ok: false, error: "web server unreachable: " + e };
    }
  }

  async function run(label, path, params) {
    const d = await post(path, params);
    if (d.ok) { showError(""); toast(d.text || label); }
    else { showError(d.error || label + " failed"); toast("FAILED: " + label); }
    refreshRound();
    return d;
  }

  function act(action) { return run(action, "/api/admin/action/" + action); }

  document.querySelectorAll("[data-act]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const q = btn.getAttribute("data-confirm");
      if (q && !confirm(q)) return;
      act(btn.getAttribute("data-act"));
    });
  });

  document.querySelectorAll("[data-round]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const kind = btn.getAttribute("data-round");
      if (kind === "start" && round && round.phase !== "open" && !confirm("A round is already live. Starting again will fail; continue?")) return;
      run("round " + kind, "/api/admin/round/" + kind);
    });
  });

  $("rd-config").addEventListener("submit", (ev) => {
    ev.preventDefault();
    run("save settings", "/api/admin/round/config", {
      auto_start: $("cfg-auto").checked,
      countdown_s: $("cfg-count").value || 15,
      auto_next_s: $("cfg-next").value || 10,
    });
  });

  let round = null;
  let roundAt = 0;
  const STATUS = { none: "no upload", older: "earlier bot", building: "building", passed: "test passed", failed: "test failed" };

  function ago(iso) {
    if (!iso) return "never";
    const sec = Math.max(0, Math.round((Date.now() - Date.parse(iso)) / 1000));
    if (sec < 60) return sec + "s ago";
    if (sec < 3600) return Math.round(sec / 60) + "m ago";
    return new Date(iso).toLocaleTimeString();
  }

  function setHtml(el, html) {
    if (el._html !== html) { el._html = html; el.innerHTML = html; }
  }

  function paintRound() {
    if (!round) return;
    $("rd-no").textContent = round.round;
    $("rd-phase").textContent = round.phase + (round.locked ? " (uploads locked)" : "");
    setHtml($("rd-teams"), round.teams.map((t) => {
      const err = t.errors && t.errors.length ? esc(t.errors[0]) : "";
      const ext = t.external ? " · " + esc(t.external) : "";
      return `<div class="rteam"><b>${esc(t.name)}</b><span class="chip ${esc(t.status)}">${STATUS[t.status] || esc(t.status)}</span>
        <small>updated ${ago(t.updated)}${t.hash ? " · " + esc(t.hash) : ""}${ext}${err ? " · " + err : ""}</small></div>`;
    }).join(""));
    const left = round.countdown_left == null ? null : Math.max(0, round.countdown_left - (Date.now() - roundAt) / 1000);
    const b = $("rd-banner");
    if (left != null) { b.className = "rd-banner go"; b.textContent = "Starting in " + Math.ceil(left) + "s"; }
    else {
      b.className = "rd-banner";
      b.textContent = round.phase === "live" ? "Round live. Pinned: " + round.pins.map((p) => p.team + "=" + (p.source === "starter" ? "starter" : (p.sha || "").slice(0, 8))).join(", ")
        : round.all_passing ? (round.auto_start ? "All bots pass. Countdown held." : "All bots pass. Auto-start is off.") : "Waiting for every team to pass.";
    }
    $("rd-cancel").disabled = left == null;
    $("rd-start").disabled = round.phase === "starting";
    if (document.activeElement !== $("cfg-count")) $("cfg-count").value = round.countdown_s;
    if (document.activeElement !== $("cfg-next")) $("cfg-next").value = round.auto_next_s;
    if (document.activeElement !== $("cfg-auto")) $("cfg-auto").checked = round.auto_start;
    if (round.error && $("errbar").hidden) showError(round.error);
    const r = round.runner || {};
    paintScrimmage(r.scrimmage, round.stub);
    const el = $("rn-status");
    if (round.stub) { el.className = "rn-status bad"; el.textContent = "STUB MODE: no runner admin configured (ARENA_RUNNER_ADMIN). Buttons do not reach the game."; }
    else if (r.ok === false) { el.className = "rn-status bad"; el.textContent = "runner unreachable: " + (r.error || ""); }
    else {
      el.className = "rn-status";
      const nxt = r.auto_next_in != null ? " · next match in " + Math.ceil(r.auto_next_in) + "s" : "";
      el.textContent = `${r.match || "—"} · ${r.phase}${r.paused ? " (paused)" : ""} · set ${r.speed}x · measured ${r.measured_speed == null ? "—" : r.measured_speed + "x"}${r.winner ? " · winner " + r.winner : ""}${nxt}${r.error ? " · ERROR " + r.error : ""}`;
      if (r.error) el.className = "rn-status bad";
    }
    setHtml($("rd-log"), (round.actions || []).map((a) =>
      `<li class="${a.ok ? "" : "bad"}"><time>${new Date(a.at).toLocaleTimeString()}</time>${esc(a.text)}</li>`).join(""));
  }

  function paintScrimmage(lane, stub) {
    const box = $("sc-status");
    if (!box) return;
    // The practice lane is off by default (ARENA_PRACTICE=0): show its card only when the runner runs it.
    const card = $("sc-card");
    if (card) card.hidden = !(lane && lane.enabled);
    if (stub) { box.className = "rn-status bad"; box.textContent = "STUB MODE: no runner admin configured."; return; }
    if (!lane) { box.className = "rn-status"; box.textContent = "practice lane: the runner does not report it (off or older runner)"; return; }
    const last = lane.last ? ` · last ${lane.last.match || lane.last.id || ""}${lane.last.winner ? " won by " + lane.last.winner : ""}` : "";
    box.className = "rn-status" + (lane.enabled && !lane.paused ? "" : " bad");
    box.textContent = `practice lane ${lane.enabled ? (lane.paused ? "PAUSED" : "running") : "OFF"} · ${lane.played || 0} played` +
      (lane.match ? ` · now ${lane.match}` : "") + last;
  }

  document.querySelectorAll("[data-scrim]").forEach((btn) => {
    btn.addEventListener("click", () => run("practice lane " + btn.getAttribute("data-scrim"), "/api/admin/scrimmage/" + btn.getAttribute("data-scrim")));
  });

  async function refreshRound() {
    try {
      const r = await fetch("/api/admin/round", { headers: { "Authorization": "Bearer " + ARENA_KEY } });
      if (!r.ok) return;
      round = await r.json();
      roundAt = Date.now();
      paintRound();
    } catch (_) { /* next poll */ }
  }
  setInterval(refreshRound, 2000);
  setInterval(paintRound, 500);
  refreshRound();

  $("add-member").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const fd = new FormData(ev.target);
    const u = new URL("/api/admin/member", location.origin);
    u.searchParams.set("player", fd.get("player"));
    u.searchParams.set("name", fd.get("name"));
    u.searchParams.set("github_login", fd.get("github_login") || "");
    const r = await fetch(u, { method: "POST", headers: { "Authorization": "Bearer " + ARENA_KEY } });
    const d = await r.json();
    toast(d.ok ? "member added (stub)" : (d.detail || "failed"));
  });

  function table(s) {
    const teams = s.teams || [];
    table._teams = teams;  // the click handlers read the latest teams
    const html = teams.map((t) => {
      const members = esc((t.members || []).map((m) => m.name + (m.github_login ? " @" + m.github_login : "")).join(", ") || "—");
      const bot = t.bot ? esc(`${t.bot.status} ${t.bot.sha || ""}`) : "—";
      return `<tr>
        <td><span class="sw" style="background:${esc(t.color)}"></span> ${esc(t.name)}</td>
        <td>${esc(t.civ)}</td>
        <td>${esc(t.player)}</td>
        <td>${members}</td>
        <td>${bot}${t.benched ? " · benched" : ""}</td>
        <td><code>${esc(t.key)}</code></td>
        <td>
          <button data-pid="${esc(t.player)}" class="bench">${t.benched ? "restore" : "bench"}</button>
          <button data-pid="${esc(t.player)}" class="starter">starter</button>
        </td>
      </tr>`;
    }).join("");
    // Rebuild only on change: rebuilding every snapshot flickered and swapped buttons out mid-tap.
    if ($("lobby")._html === html) return;
    setHtml($("lobby"), html);
    $("lobby").querySelectorAll(".bench").forEach((b) => {
      b.addEventListener("click", () => {
        const pid = b.getAttribute("data-pid");
        const t = (table._teams || teams).find((x) => String(x.player) === pid);
        act((t && t.benched ? "restore-" : "bench-") + pid);
      });
    });
    $("lobby").querySelectorAll(".starter").forEach((b) => {
      b.addEventListener("click", () => act("starter-" + b.getAttribute("data-pid")));
    });
    const select = $("player-select"), chosen = select.value;
    setHtml(select, teams.map((t) => `<option value="${esc(t.player)}">${esc(t.name)}</option>`).join(""));
    if (chosen) select.value = chosen;
  }

  function qrs(s) {
    const origin = location.origin;
    const cards = [{
      label: "Join (the door)",
      href: origin + "/join",
      sub: "/join",
      note: "public · one QR at the door: groups make their team here"
    }, {
      label: "Spectator",
      href: origin + "/spectator/" + s.spectator_key,
      sub: "/spectator/" + s.spectator_key,
      note: "projector secret · do not share"
    }];
    (s.teams || []).forEach((t) => {
      cards.push({
        label: t.name + (t.slug && t.name !== t.slug ? " · " + t.slug : ""),
        href: origin + "/t/" + t.key,
        sub: "/t/" + t.key,
        note: "private URL = password · do not share"
      });
    });
    // This runs on every snapshot: rebuild the cards only when they change (rebuilding made the
    // page flicker), and fetch each QR once; a failed fetch is retried at most every 10 s.
    const signature = cards.map((c) => c.href).join("|");
    if (signature !== qrs._signature) {
      qrs._signature = signature;
      $("qrs").innerHTML = cards.map((c) =>
        `<div class="qr">
          <img alt="QR ${esc(c.label)}" data-qr="${encodeURIComponent(c.href)}">
          <div><b>${c.label}</b></div>
          <div class="note">${c.note}</div>
          <code>${c.sub}</code>
        </div>`
      ).join("");
    }
    qrs._cache = qrs._cache || {};
    qrs._tried = qrs._tried || {};
    // QR SVGs are admin-only: fetch with the key in a header, never in the img URL.
    $("qrs").querySelectorAll("img[data-qr]:not([src])").forEach(async (img) => {
      const data = img.dataset.qr;
      if (qrs._cache[data]) { img.src = qrs._cache[data]; return; }
      if (Date.now() - (qrs._tried[data] || 0) < 10000) return;
      qrs._tried[data] = Date.now();
      try {
        const r = await fetch("/api/qr?data=" + data, { headers: { "Authorization": "Bearer " + ARENA_KEY } });
        if (!r.ok) return;
        qrs._cache[data] = URL.createObjectURL(await r.blob());
        img.src = qrs._cache[data];
      } catch (_) { /* card still shows the URL */ }
    });
  }

  startArena((d) => {
    snap = d;
    const st = d.status === "ended" ? "ended" : (d.paused ? "paused" : (d.status || "running"));
    $("clock").textContent = fmt(gameTime(d)) + " · " + st + " · " + (d.speed || 1) + "x";
    table(d);
    qrs(d);
    ready();
  });
})();
