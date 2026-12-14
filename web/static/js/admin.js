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

  async function act(action) {
    try {
      const d = await adminPost(action);
      toast((d && d.text) || action);
    } catch (e) {
      toast("failed: " + action);
    }
  }

  document.querySelectorAll("[data-act]").forEach((btn) => {
    btn.addEventListener("click", () => act(btn.getAttribute("data-act")));
  });

  $("add-member").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const fd = new FormData(ev.target);
    const u = new URL("/api/admin/member", location.origin);
    u.searchParams.set("key", ARENA_KEY);
    u.searchParams.set("player", fd.get("player"));
    u.searchParams.set("name", fd.get("name"));
    u.searchParams.set("github_login", fd.get("github_login") || "");
    const r = await fetch(u, { method: "POST" });
    const d = await r.json();
    toast(d.ok ? "member added (stub)" : (d.detail || "failed"));
  });

  function table(s) {
    const teams = s.teams || [];
    $("lobby").innerHTML = teams.map((t) => {
      const members = (t.members || []).map((m) => m.name + (m.github_login ? " @" + m.github_login : "")).join(", ") || "—";
      const bot = t.bot ? `${t.bot.status} ${t.bot.sha || ""}` : "—";
      return `<tr>
        <td><span class="sw" style="background:${t.color}"></span> ${t.name}</td>
        <td>${t.civ}</td>
        <td>${t.player}</td>
        <td>${members}</td>
        <td>${bot}${t.benched ? " · benched" : ""}</td>
        <td><code>${t.key}</code></td>
        <td>
          <button data-pid="${t.player}" class="bench">${t.benched ? "restore" : "bench"}</button>
          <button data-pid="${t.player}" class="starter">starter</button>
        </td>
      </tr>`;
    }).join("");
    $("lobby").querySelectorAll(".bench").forEach((b) => {
      b.addEventListener("click", () => {
        const pid = b.getAttribute("data-pid");
        const t = teams.find((x) => String(x.player) === pid);
        act((t && t.benched ? "restore-" : "bench-") + pid);
      });
    });
    $("lobby").querySelectorAll(".starter").forEach((b) => {
      b.addEventListener("click", () => act("starter-" + b.getAttribute("data-pid")));
    });
    $("player-select").innerHTML = teams.map((t) => `<option value="${t.player}">${t.name}</option>`).join("");
  }

  function qrs(s) {
    const origin = location.origin;
    const cards = [{
      label: "Spectator",
      href: origin + "/spectator/" + s.spectator_key,
      sub: "/spectator/" + s.spectator_key,
      note: "projector secret · do not share"
    }];
    (s.teams || []).forEach((t) => {
      cards.push({
        label: t.name,
        href: origin + "/t/" + t.key,
        sub: "/t/" + t.key,
        note: "private URL = password · do not share"
      });
    });
    $("qrs").innerHTML = cards.map((c) =>
      `<div class="qr">
        <img alt="QR ${c.label}" src="/api/qr?data=${encodeURIComponent(c.href)}">
        <div><b>${c.label}</b></div>
        <div class="note">${c.note}</div>
        <code>${c.sub}</code>
      </div>`
    ).join("");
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
