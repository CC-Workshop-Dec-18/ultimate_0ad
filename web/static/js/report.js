/* /report: the bug form. Prefills the page from ?from= (or the referrer), lists the teams, shows the
   device, sends multipart to POST /api/report and shows the issue id (e.g. CC-42) when Linear took it.
   Every value is shown with textContent, never as HTML. */
(function () {
  const el = (id) => document.getElementById(id);
  const TEAMS = [
    ["rome", "Rome"], ["athens", "Athens"], ["sparta", "Sparta"], ["gaul", "Gaul"],
    ["carthage", "Carthage"], ["persia", "Persia"], ["maurya", "Maurya"], ["britain", "Britain"],
  ];
  const MAX_SCREENSHOT = 3 * 1024 * 1024;

  /** Pure: phone, tablet or desktop from the user agent plus what the browser says about its screen.
      hints = { mobile: navigator.userAgentData.mobile, coarse: a touch-first pointer, width: screen width, touch: maxTouchPoints }. */
  function deviceKind(ua, hints = {}) {
    if (hints.mobile === true || /iPhone|iPod|Android.+Mobile|Windows Phone|Mobi\b/i.test(ua)) return "phone";
    if (/iPad|Android|Tablet/i.test(ua) || (/Macintosh/.test(ua) && hints.touch > 1)) return "tablet";
    if (hints.coarse && hints.width) return hints.width < 600 ? "phone" : hints.width <= 1366 ? "tablet" : "desktop";
    return "desktop";
  }

  function deviceHints() {
    const data = navigator.userAgentData;
    return {
      mobile: data ? data.mobile : undefined,
      coarse: !!(window.matchMedia && matchMedia("(pointer: coarse)").matches),
      width: Math.min(screen.width || 0, screen.height || screen.width || 0) || window.innerWidth,
      touch: navigator.maxTouchPoints || 0,
    };
  }

  /** Name and team this browser joined with (join.js keeps them), to prefill an empty form. */
  function joinedAs() {
    try { return { name: localStorage.getItem("arena_name") || "", team: localStorage.getItem("arena_team") || "" }; }
    catch (_) { return { name: "", team: "" }; }
  }

  function prefillWho() {
    const who = joinedAs();
    if (who.name && !el("name").value) el("name").value = who.name.slice(0, 64);
    if (who.team && TEAMS.some(([slug]) => slug === who.team) && !el("team").value) el("team").value = who.team;
  }

  function fromPage() {
    const from = new URLSearchParams(location.search).get("from");
    if (from) return from.slice(0, 300);
    try {
      const ref = document.referrer ? new URL(document.referrer) : null;
      if (ref && ref.origin === location.origin && ref.pathname !== "/report") {
        return window.ArenaFooter ? window.ArenaFooter.safePage(ref.pathname) : ref.pathname;
      }
    } catch (_) { /* not a URL */ }
    return "";
  }

  function showError(text) {
    const box = el("report-error");
    box.textContent = text;
    box.hidden = !text;
  }

  function showThanks(answer) {
    el("report-step").hidden = true;
    el("thanks").hidden = false;
    const link = el("thanks-issue");
    if (answer.issue) {
      el("thanks-text").textContent = "Your report is filed as";
      link.textContent = answer.issue;
      link.href = answer.url || "#";
      el("thanks-link").hidden = false;
    } else {
      el("thanks-text").textContent = answer.report_id
        ? `Your report is saved (report #${answer.report_id}) and will reach the organiser's bug list in a minute or two.`
        : "Your report is in.";
      el("thanks-link").hidden = true;
    }
    const page = el("page").value;
    el("thanks-back").href = page && page.startsWith("/") && !page.includes("…") ? page : "/";
    window.scrollTo(0, 0);
  }

  function init() {
    const select = el("team");
    TEAMS.forEach(([slug, name]) => {
      const option = document.createElement("option");
      option.value = slug;
      option.textContent = name;
      select.appendChild(option);
    });
    el("page").value = fromPage();
    prefillWho();
    el("device").textContent = deviceKind(navigator.userAgent, deviceHints());
    const what = el("what");
    const count = () => { el("what-count").textContent = `${what.value.length} / 4000`; };
    what.addEventListener("input", count);
    count();

    el("again").addEventListener("click", () => {
      el("report-form").reset();
      el("page").value = fromPage();
      prefillWho();
      count();
      el("thanks").hidden = true;
      el("report-step").hidden = false;
    });

    el("report-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      showError("");
      if (!what.value.trim()) { showError("Please say what happened."); what.focus(); return; }
      const file = el("screenshot").files[0];
      if (file && file.size > MAX_SCREENSHOT) { showError("The screenshot is over 3 MB. Crop it or send it without one."); return; }
      if (file && !/^image\/(png|jpeg)$/.test(file.type)) { showError("The screenshot must be a PNG or JPEG."); return; }
      const button = el("send");
      button.disabled = true;
      button.textContent = "Sending…";
      try {
        const response = await fetch("/api/report", { method: "POST", body: new FormData(el("report-form")) });
        const answer = await response.json().catch(() => ({}));
        if (!response.ok) { showError(answer.error || `Could not send (HTTP ${response.status}). Try again.`); return; }
        showThanks(answer);
      } catch (_) {
        showError("Could not reach the server. Check your connection and try again.");
      } finally {
        button.disabled = false;
        button.textContent = "Send report";
      }
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
})();
