/* Search page: asks /api/search (the same engine as the MCP tool search_library) and shows the results. */
(function () {
  "use strict";
  var PAGE = 20;
  var form = document.getElementById("searchForm");
  var input = document.getElementById("q");
  var status = document.getElementById("status");
  var list = document.getElementById("results");
  var more = document.getElementById("more");
  var chips = Array.prototype.slice.call(document.querySelectorAll(".chip"));
  var state = { q: "", scope: "", offset: 0 };
  var seq = 0;

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  // Highlight the searched words inside text, without innerHTML.
  function marked(parent, text, terms) {
    var words = terms.filter(function (t) { return t.length > 2; })
      .map(function (t) { return t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"); });
    if (!words.length) { parent.appendChild(document.createTextNode(text)); return parent; }
    var re = new RegExp("(" + words.join("|") + ")", "ig");
    var last = 0, m;
    while ((m = re.exec(text))) {
      parent.appendChild(document.createTextNode(text.slice(last, m.index)));
      parent.appendChild(el("mark", null, m[0]));
      last = m.index + m[0].length;
      if (m[0].length === 0) re.lastIndex++;
    }
    parent.appendChild(document.createTextNode(text.slice(last)));
    return parent;
  }

  function card(r, terms) {
    var c = el("article", "hit");
    var top = el("div", "hit-top");
    top.appendChild(marked(el("h3"), r.title || "(fund not named)", terms));
    var k = el("span", "hit-kind", r.kind || r.dataset_title);
    k.setAttribute("data-dataset", r.dataset);
    top.appendChild(k);
    c.appendChild(top);
    var sub = [r.trust, (r.tickers || []).slice(0, 6).join(", "), r.form && r.filing_date ? r.form + " filed " + r.filing_date : r.filing_date]
      .filter(Boolean).join(" · ");
    if (sub) c.appendChild(el("p", "hit-sub", sub));
    if (r.summary) c.appendChild(el("p", "hit-summary", r.summary));
    if (r.snippet) c.appendChild(marked(el("blockquote"), r.snippet, terms));
    var foot = el("div", "hit-foot");
    if (r.sec_filing_url) {
      var a = el("a", null, "Open the SEC filing");
      a.href = r.sec_filing_url;
      a.target = "_blank";
      a.rel = "noopener";
      foot.appendChild(a);
    }
    if (r.accession) foot.appendChild(el("span", "hit-sub", "Accession " + r.accession));
    var st = el("span", "hit-status", r.status || "");
    st.setAttribute("data-dataset", r.dataset);
    foot.appendChild(st);
    c.appendChild(foot);
    return c;
  }

  function params() {
    var p = new URLSearchParams();
    p.set("q", state.q);
    if (state.scope) {
      var parts = state.scope.split(":");
      p.set("dataset", parts[0]);
      if (parts[1]) p.set("kind", parts[1]);
    }
    p.set("limit", String(PAGE));
    p.set("offset", String(state.offset));
    return p;
  }

  function syncAddress() {
    var p = new URLSearchParams();
    if (state.q) p.set("q", state.q);
    if (state.scope) p.set("scope", state.scope);
    var s = p.toString();
    history.replaceState(null, "", "library.html" + (s ? "?" + s : ""));
  }

  function run(append) {
    var mine = ++seq;
    if (!state.q.trim()) {
      list.textContent = "";
      more.hidden = true;
      status.textContent = "Type a fund name, a ticker or a few words of a rule.";
      return;
    }
    status.textContent = "Searching…";
    fetch("api/search?" + params().toString(), { headers: { Accept: "application/json" } })
      .then(function (res) { return res.json().then(function (b) { return { ok: res.ok, body: b }; }); })
      .then(function (r) {
        if (mine !== seq) return;
        if (!r.ok) throw new Error(r.body && r.body.error || "search failed");
        var b = r.body;
        if (!append) list.textContent = "";
        b.results.forEach(function (x) { list.appendChild(card(x, b.terms || [])); });
        var shown = b.offset + b.returned;
        status.textContent = b.total_matching
          ? "Showing " + shown.toLocaleString("en-US") + " of " + b.total_matching.toLocaleString("en-US") + " results."
          : "No results. Try fewer words, a ticker, or part of the fund name.";
        more.hidden = !b.more;
      })
      .catch(function (e) {
        if (mine !== seq) return;
        status.textContent = "Search is not available right now (" + e.message + "). Please try again shortly.";
        more.hidden = true;
      });
  }

  function setScope(scope) {
    state.scope = scope;
    chips.forEach(function (c) { c.setAttribute("aria-pressed", String(c.getAttribute("data-scope") === scope)); });
  }

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    state.q = input.value.trim();
    state.offset = 0;
    syncAddress();
    run(false);
  });
  chips.forEach(function (c) {
    c.addEventListener("click", function () {
      setScope(c.getAttribute("data-scope"));
      state.offset = 0;
      syncAddress();
      run(false);
    });
  });
  more.addEventListener("click", function () { state.offset += PAGE; run(true); });

  var start = new URLSearchParams(window.location.search);
  input.value = state.q = (start.get("q") || "").trim();
  setScope(start.get("scope") || "");
  run(false);
})();
