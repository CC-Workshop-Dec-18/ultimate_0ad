(function () {
  "use strict";
  var key = decodeURIComponent(location.pathname.split("/").filter(Boolean)[1] || "");
  var hdr = { "Authorization": "Bearer " + key, "Content-Type": "application/json" };
  var $ = function (id) { return document.getElementById(id); };
  var lastRev = null;

  function cell(tag, text) {
    var el = document.createElement(tag);
    el.textContent = text === null || text === undefined ? "" : String(text);
    return el;
  }

  function render(res) {
    var out = $("out");
    out.textContent = "";
    var table = document.createElement("table");
    var head = document.createElement("tr");
    res.columns.forEach(function (c) { head.appendChild(cell("th", c)); });
    table.appendChild(head);
    res.rows.forEach(function (r) {
      var tr = document.createElement("tr");
      r.forEach(function (v) { tr.appendChild(cell("td", v)); });
      table.appendChild(tr);
    });
    out.appendChild(table);
    $("status").textContent = res.row_count + " rows" + (res.truncated ? " (truncated)" : "") + " in " + res.elapsed_s + " s";
  }

  function showError(msg) {
    var out = $("out");
    out.textContent = "";
    var d = cell("div", msg);
    d.className = "err";
    out.appendChild(d);
    $("status").textContent = "";
  }

  function csvUrl() {
    return "/api/data/query?format=csv&key=" + encodeURIComponent(key) + "&q=" + encodeURIComponent($("sql").value);
  }

  function run() {
    $("status").textContent = "running…";
    $("csv").href = csvUrl();
    fetch("/api/data/sql", { method: "POST", headers: hdr, body: JSON.stringify({ sql: $("sql").value }) })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, body: j }; }); })
      .then(function (x) { x.ok ? render(x.body) : showError(x.body.error || "query failed"); })
      .catch(function () { showError("could not reach the server"); });
  }

  function loadSchema() {
    fetch("/api/data/schema", { headers: hdr }).then(function (r) { return r.json(); }).then(function (s) {
      if (!s.tables) {
        $("tables").textContent = "No data yet: the tables fill in when the first match ends.";
        $("exports-box").hidden = true;
        return;
      }
      $("exports-box").hidden = false;
      var box = $("tables");
      box.textContent = "";
      s.tables.forEach(function (t) {
        var d = document.createElement("div");
        d.className = "tbl";
        var b = cell("button", t.name + " (" + t.rows + (t.rows === 1 ? " row)" : " rows)"));
        b.type = "button";
        b.className = "tname";
        b.title = "Show the first 50 rows";
        if (!t.rows) d.className += " empty";
        b.onclick = function () { $("sql").value = "SELECT * FROM " + t.name + " LIMIT 50"; run(); };
        d.appendChild(b);
        d.appendChild(cell("div", t.columns.join(", ")));
        d.lastChild.className = "cols";
        box.appendChild(d);
      });
      var ex = $("exports");
      ex.textContent = "";
      s.tables.forEach(function (t) {
        ["csv", "parquet"].forEach(function (ext) {
          var a = document.createElement("a");
          a.href = "/api/data/export/" + t.name + "." + ext + "?key=" + encodeURIComponent(key);
          a.textContent = t.name + "." + ext;
          ex.appendChild(a);
        });
      });
      $("rev").textContent = "data revision " + s.revision;
      lastRev = s.revision;
    });
  }

  function poll() {
    fetch("/api/data/revision", { headers: hdr }).then(function (r) { return r.json(); }).then(function (j) {
      if (j.revision !== undefined && lastRev !== null && j.revision !== lastRev) { loadSchema(); }
    }).catch(function () {});
  }

  $("run").onclick = run;
  $("sql").addEventListener("keydown", function (e) { if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { run(); } });
  loadSchema();
  setInterval(poll, 5000);
})();
