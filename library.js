/* Search page: asks the API's "search" contract (loadmap_api.js), the same question the MCP tool search_library
   asks, and shows what comes back. It does not filter, count, order or date anything itself. */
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
  // Addresses saved before 31 Dec 2026 named the old sample's kinds.
  var OLD_SCOPE = { "library:waivers": "waivers", "library:breakpoints": "breakpoints", "library:privileges": "breakpoints",
                    "library": "" };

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
    top.appendChild(marked(el("h3"), r.title, terms));
    var k = el("span", "hit-kind", r.kind_label);
    k.setAttribute("data-kind", r.kind);
    top.appendChild(k);
    c.appendChild(top);
    var sub = [r.trust, r.firm !== r.title ? r.firm : null, r.share_classes ? "Share classes: " + r.share_classes : null,
               (r.tickers || []).slice(0, 6).join(", "),
               r.form_type ? r.form_type + " filed " + r.filing_date : r.filing_date]
      .filter(Boolean).join(" · ");
    if (sub) c.appendChild(el("p", "hit-sub", sub));
    c.appendChild(marked(el("blockquote"), r.snippet, terms));
    var foot = el("div", "hit-foot");
    var a = el("a", null, "Open the SEC filing at these words");
    a.href = r.link;
    a.target = "_blank";
    a.rel = "noopener";
    foot.appendChild(a);
    foot.appendChild(el("span", "hit-sub", "Accession " + r.accession));
    foot.appendChild(el("span", "hit-status", "Quote and link checked against the filing"));
    c.appendChild(foot);
    return c;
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
    window.LOADMAP.ask("search", window.LOADMAP.searchQuestion(state.q, state.scope, state.offset, PAGE))
      .then(function (b) {
        if (mine !== seq) return;
        if (!append) list.textContent = "";
        b.results.forEach(function (x) { list.appendChild(card(x, b.question.terms)); });
        var shown = b.offset + b.results.length;
        status.textContent = b.total
          ? "Showing " + shown.toLocaleString("en-US") + " of " + b.total.toLocaleString("en-US") + " results."
          : "No results. Try fewer words, a ticker, or part of the fund name.";
        more.hidden = shown >= b.total;
      })
      .catch(function (e) {
        if (mine !== seq) return;
        list.textContent = "";
        status.textContent = e && e.said ? "That search could not be run: " + e.said + "."
                                         : "Search is not available right now. Please try again shortly.";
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
      state.q = input.value.trim();          // a chip searches what is typed now
      state.offset = 0;
      syncAddress();
      run(false);
    });
  });
  more.addEventListener("click", function () { state.offset += PAGE; run(true); });

  var start = new URLSearchParams(window.location.search);
  input.value = state.q = (start.get("q") || "").trim();
  var asked = start.get("scope") || "";
  setScope(Object.prototype.hasOwnProperty.call(OLD_SCOPE, asked) ? OLD_SCOPE[asked] : asked);
  run(false);
})();
