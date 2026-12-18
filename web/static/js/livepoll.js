/* Live pages without a refresh (Mason: nobody should ever have to reload). One small helper the tournament
   pages share (tournaments.js, tsidebar.js, teamview.js, livestate.js):
   - ArenaLive.getJson(url) -> {data, changed}: remembers each URL's ETag and sends If-None-Match, so unchanged
     data comes back as a 304 with no body (the last body is reused, changed = false). Routes without an ETag
     compare the body instead. Gives up after 12 s.
   - ArenaLive.every(ms, task): runs task every ms while the tab is visible, never two at once, and once right
     away when the tab becomes visible again. Returns {run, stop, setEvery(ms)}.
   Pure parts are exported for node tests. */
(function (root) {
  const MEMO_MAX = 64;

  /** The ETag to send for a remembered answer ("" when none). Pure. */
  function ifNoneMatch(prior) {
    return prior && prior.etag ? prior.etag : "";
  }

  /** Whether a new body differs from the last one (for routes without an ETag). Pure. */
  function isChanged(prior, data) {
    return !prior || JSON.stringify(prior.data) !== JSON.stringify(data);
  }

  const api = { ifNoneMatch, isChanged };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; return; }

  const memo = new Map();  // url -> {etag, data}

  function remember(url, entry) {
    memo.delete(url);
    memo.set(url, entry);
    if (memo.size > MEMO_MAX) memo.delete(memo.keys().next().value);
  }

  async function getJson(url, timeoutMs = 12000) {
    const prior = memo.get(url);
    const headers = {};
    if (ifNoneMatch(prior)) headers["If-None-Match"] = ifNoneMatch(prior);
    const controller = typeof AbortController === "function" ? new AbortController() : null;
    const timer = controller ? setTimeout(() => controller.abort(), timeoutMs) : 0;
    let response;
    try {
      // no-store: the browser's own cache stays out of it, so a 304 reaches this code and the memo answers it.
      response = await fetch(url, { headers, cache: "no-store", signal: controller ? controller.signal : undefined });
    } catch (error) {
      throw new Error(error && error.name === "AbortError" ? "the server took too long" : "the server could not be reached");
    } finally {
      clearTimeout(timer);
    }
    if (response.status === 304 && prior) return { data: prior.data, changed: false };
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(body.error || "HTTP " + response.status);
      error.status = response.status;
      throw error;
    }
    const changed = isChanged(prior, body);
    remember(url, { etag: response.headers.get("ETag") || "", data: body });
    return { data: body, changed };
  }

  function every(ms, task) {
    let period = ms, timer = 0, running = false;
    const run = async () => {
      if (running || document.hidden) return;
      running = true;
      try { await task(); } catch (_) { /* the task shows its own errors */ } finally { running = false; }
    };
    const start = () => { clearInterval(timer); timer = setInterval(run, period); };
    document.addEventListener("visibilitychange", () => { if (!document.hidden) run(); });
    start();
    return { run, stop() { clearInterval(timer); }, setEvery(next) { if (next !== period) { period = next; start(); } } };
  }

  root.ArenaLive = { ...api, getJson, every };
})(typeof window !== "undefined" ? window : globalThis);
