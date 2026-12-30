// Waiver sample page. Shows filing passages exactly as stored; every link is a primary document with a
// #:~:text= fragment built and checked by scripts/build_waiver_sample.py. Nothing here rewrites a passage.
(function () {
  "use strict";
  var CATS = [
    ["large_purchase", "Large purchases"], ["ira", "IRAs and rollovers"], ["retirement_plan", "Retirement plans"],
    ["required_distribution", "Required minimum distributions"], ["death_disability", "Death or disability"],
    ["systematic_withdrawal", "Systematic withdrawals"], ["wrap_fee", "Advisory and fee-based programs"],
    ["reinvestment", "Reinstatement and reinvestment"], ["exchange", "Exchanges"], ["employee", "Employees and affiliates"],
    ["intermediary_platform", "Platforms and intermediaries"], ["other", "Other"]
  ];
  var FIRMS = [
    [/^merrill/i, "Merrill"], [/baird/i, "Baird"], [/^stifel/i, "Stifel"], [/^janney/i, "Janney"],
    [/^(oppenheimer|opco)/i, "Oppenheimer"], [/^morgan stanley/i, "Morgan Stanley"], [/^j\.?p\.? morgan/i, "J.P. Morgan"],
    [/^ameriprise/i, "Ameriprise"], [/^raymond james/i, "Raymond James"], [/^edward jones/i, "Edward Jones"],
    [/^wells fargo/i, "Wells Fargo"], [/^lpl/i, "LPL"]
  ];
  var PAGE = 10;
  // Nothing is listed until the reader makes a choice (CEO, 30 Dec): all = "Everything" was pressed.
  // when: "current" lists only wording filed within 12 months of its trust's newest filing; "all" adds older wording.
  var state = { cat: "", fam: "", firm: "", charge: "", q: "", when: "current", all: false, shown: PAGE };
  // What the waiver is of, as the database records it for each rule.
  var CHARGE = { waive_front_end: "Front-end sales charge", waive_cdsc: "CDSC" };
  var data = null;

  function firmName(f) {
    if (!f) return "";
    for (var i = 0; i < FIRMS.length; i++) if (FIRMS[i][0].test(f)) return FIRMS[i][1];
    return f;
  }
  function el(tag, attrs, kids) {
    var n = document.createElement(tag);
    if (attrs) for (var k in attrs) {
      if (k === "text") n.textContent = attrs[k];
      else if (k === "class") n.className = attrs[k];
      else n.setAttribute(k, attrs[k]);
    }
    (kids || []).forEach(function (c) { if (c) n.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return n;
  }
  function fmtDate(d) {
    if (!d) return "";
    var p = d.split("-");
    var m = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][+p[1] - 1];
    return m + " " + (+p[2]) + ", " + p[0];
  }
  function link(c) {
    return el("a", { href: c.url + c.fragment, target: "_blank", rel: "noopener" }, ["Open on EDGAR"]);
  }
  function citeLine(c, cls) {
    return el("div", { class: cls || "cite" }, [c.form + " filed " + fmtDate(c.date) + " · accession " + c.accession + " · ", link(c)]);
  }

  function matches(p) {
    if (state.when === "current" && !p.current) return false;
    if (state.cat && p.cat !== state.cat) return false;
    if (state.fam && p.family !== state.fam) return false;
    if (state.firm === "_fund" && p.firmName) return false;
    if (state.firm && state.firm !== "_fund" && p.firmName !== state.firm) return false;
    if (state.charge && p.benefit !== state.charge) return false;
    if (state.q && p.quote.toLowerCase().indexOf(state.q) < 0) return false;
    return true;
  }

  function card(p) {
    // Newest filing first; the rest are the filing lineage, newest to oldest, grouped by year.
    p.cites.sort(function (a, b) { return a.date < b.date ? 1 : a.date > b.date ? -1 : 0; });
    var top = p.cites[0];
    var meta = el("div", { class: "meta" }, [
      el("strong", { text: p.heading || (p.firmName ? p.firmName : "Fund waiver") }),
      el("span", { text: p.trust }),
      p.classes ? el("span", { text: p.classes }) : null,
      CHARGE[p.benefit] ? el("span", { class: "charge", text: CHARGE[p.benefit] }) : null
    ]);
    var kids = [meta, el("blockquote", { class: "quote" }, [el("mark", { text: "\u201c" + p.quote + "\u201d" })]), citeLine(top)];
    // Facts only: when the wording was last filed, and any newer filing whose link has not passed its check.
    if (!p.current) kids.splice(1, 0, el("div", { class: "aged", text: "Last filed " + fmtDate(p.lastFiled) + (p.ended ? "; not in later filings" : "") }));
    if (p.newer) kids.push(el("div", { class: "cite pending", text: "Also in the " + p.newer.form + " filed " + fmtDate(p.newer.date) +
      " (accession " + p.newer.accession + "); the link to that spot has not passed its check yet." }));
    // Version timeline, as on the rules page: every filing that prints these words, oldest first. The newest is
    // "Current" while the wording is still filed; a filing whose link has not passed its check is named, not linked.
    kids.push(el("div", { class: "span" }, [el("b", { text: "Filed: " }), fmtDate(p.firstFiled) + " \u2192 " +
      (p.current ? "current" : fmtDate(p.lastFiled))]));
    if (p.timeline.length > 1) {
      var lastAcc = p.timeline[p.timeline.length - 1].accession;
      var items = p.timeline.map(function (f) {
        var label = f.date + " \u00b7 " + f.form + " \u00b7 " + f.accession;
        var now = p.current && f.accession === lastAcc;
        return el("li", { class: now ? "now" : "" }, [
          f.link ? el("a", { href: f.link, target: "_blank", rel: "noopener" }, [label]) : el("span", { text: label }),
          " \u2014 " + (now ? "Current" : "Historical") + (f.link ? "" : " (link not checked yet)")]);
      });
      kids.push(el("details", { class: "others" }, [el("summary", { text: "Version timeline (" + p.timeline.length + " filings)" }),
        el("ul", { class: "timeline" }, items)]));
    }
    return el("article", { class: "card" }, kids);
  }

  function renderResults() {
    // Most recently filed wording first.
    var hits = data.passages.filter(matches).sort(function (a, b) { return a.lastFiled < b.lastFiled ? 1 : a.lastFiled > b.lastFiled ? -1 : 0; });
    var box = document.getElementById("results");
    box.textContent = "";
    var chosen = !!(state.all || state.cat || state.fam || state.firm || state.charge || state.q);
    document.getElementById("clear").hidden = !chosen && state.when === "current";
    if (!chosen) {
      var pool = data.passages.filter(function (p) { return state.when !== "current" || p.current; }).length;
      document.getElementById("count").textContent = pool.toLocaleString("en-US") + (state.when === "current"
        ? " passages in filings of the past 12 months." : " passages filed since 2020, including wording no longer filed.") +
        " Pick a situation, a fund family or a firm, or type a few words, to see them.";
      document.getElementById("more").hidden = true;
      return;
    }
    hits.slice(0, state.shown).forEach(function (p) { box.appendChild(card(p)); });
    document.getElementById("count").textContent = hits.length.toLocaleString("en-US") + " passage" + (hits.length === 1 ? "" : "s");
    document.getElementById("more").hidden = hits.length <= state.shown;
  }

  function chip(label, pressed, onClick) {
    var b = el("button", { type: "button", class: "chip", "aria-pressed": String(pressed) }, [label]);
    b.addEventListener("click", onClick);
    return b;
  }
  function renderCats() {
    var box = document.getElementById("cats");
    box.textContent = "";
    box.appendChild(chip("Everything", state.all && !state.cat, function () { state.cat = ""; state.all = true; state.shown = PAGE; renderCats(); renderResults(); }));
    CATS.forEach(function (c) {
      if (!data.passages.some(function (p) { return p.cat === c[0]; })) return;
      box.appendChild(chip(c[1], state.cat === c[0], function () { state.cat = c[0]; state.shown = PAGE; renderCats(); renderResults(); }));
    });
  }

  // Word-level marks of what differs between the two sides; the words themselves are never changed.
  function diffMarks(a, b) {
    var x = a.split(/\s+/), y = b.split(/\s+/), n = x.length, m = y.length, i, j;
    var L = [];
    for (i = 0; i <= n; i++) { L.push(new Array(m + 1).fill(0)); }
    for (i = n - 1; i >= 0; i--) for (j = m - 1; j >= 0; j--)
      L[i][j] = x[i] === y[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
    var keepA = new Array(n).fill(false), keepB = new Array(m).fill(false);
    i = 0; j = 0;
    while (i < n && j < m) {
      if (x[i] === y[j]) { keepA[i] = keepB[j] = true; i++; j++; }
      else if (L[i + 1][j] >= L[i][j + 1]) i++; else j++;
    }
    return [toNodes(x, keepA), toNodes(y, keepB)];
  }
  function toNodes(ws, keep) {
    var out = [], run = [], marked = null;
    function flush() {
      if (!run.length) return;
      var t = run.join(" ");
      out.push(marked ? el("mark", { text: t }) : document.createTextNode(t));
      out.push(document.createTextNode(" "));
      run = [];
    }
    ws.forEach(function (w, k) {
      var m = !keep[k];
      if (marked !== null && m !== marked) flush();
      marked = m; run.push(w);
    });
    flush();
    return out;
  }

  var changesShown = 0;
  function renderChanges() {
    var box = document.getElementById("changelist");
    box.textContent = "";
    var rows = data.changes.slice().sort(function (a, b) {
      return ((b.new && b.new.date) || "").localeCompare((a.new && a.new.date) || "");
    });
    rows.slice(0, changesShown).forEach(function (c) {
      var nodes = c.old && c.new ? diffMarks(c.old.quote, c.new.quote) : [null, null];
      function side(s, cls, label, ns) {
        if (!s) return el("div", { class: "side " + cls }, [el("div", { class: "label", text: label }), el("p", { text: cls === "old" ? "Not in the earlier filing." : "No longer in the later filing." })]);
        return el("div", { class: "side " + cls }, [el("div", { class: "label", text: label }), el("p", {}, ns || [s.quote]), citeLine(s)]);
      }
      var when = (c.new && c.new.date) || (c.old && c.old.date);
      box.appendChild(el("article", { class: "change" }, [
        el("div", { class: "when" }, [el("div", { text: fmtDate(when) }), el("div", { text: [firmName(c.firm), c.family].filter(Boolean).join(" · ") }), el("div", { class: "cite", text: c.trust })]),
        el("div", { class: "body" }, [side(c.old, "old", "Before", nodes[0]), side(c.new, "new", "After", nodes[1])])
      ]));
    });
    if (!rows.length) { box.appendChild(el("p", { class: "sub", text: "No wording changes on file." })); return; }
    // Closed until asked for (CEO, 30 Dec): a count and a button, then 5 more at a time, newest first.
    box.appendChild(el("p", { class: "count", text: changesShown
      ? "Showing the " + Math.min(changesShown, rows.length) + " most recent of " + rows.length.toLocaleString("en-US") + " wording changes."
      : rows.length.toLocaleString("en-US") + " wording changes on file." }));
    if (changesShown < rows.length) {
      var more = el("button", { type: "button", class: "more", text: changesShown ? "Show 5 more" : "Show the latest changes" });
      more.addEventListener("click", function () { changesShown += 5; renderChanges(); });
      box.appendChild(more);
    }
  }

  function renderFirms() {
    var counts = {};
    data.passages.forEach(function (p) { if (p.firmName && p.current) counts[p.firmName] = (counts[p.firmName] || 0) + 1; });
    var names = Object.keys(counts).sort();
    var sel = document.getElementById("firm");
    var o = el("option", { value: "_fund" }, ["The fund's own waivers only"]);
    sel.appendChild(o);
    var box = document.getElementById("firmchips");
    names.forEach(function (n) {
      sel.appendChild(el("option", { value: n }, [n]));
      box.appendChild(chip(n + " (" + counts[n] + ")", false, function () {
        state.firm = n; sel.value = n; state.shown = PAGE; renderResults();
        go("find", true);
      }));
    });
  }

  function init(d) {
    data = d;
    data.passages.forEach(function (p) { p.firmName = firmName(p.firm); });
    var fams = Array.from(new Set(data.passages.map(function (p) { return p.family; }))).sort();
    var famSel = document.getElementById("fam");
    fams.forEach(function (f) { famSel.appendChild(el("option", { value: f }, [f])); });
    var filings = new Set();
    data.passages.forEach(function (p) { p.cites.forEach(function (c) { filings.add(c.accession); }); });
    var facts = document.getElementById("facts");
    [[data.passages.filter(function (p) { return p.current; }).length.toLocaleString("en-US"), "passages in filings of the past 12 months, word for word"], [filings.size, "SEC filings linked"], [fams.length, "fund families: " + fams.join(" and ")], [data.changes.length, "changes with before and after"]]
      .forEach(function (f) { facts.appendChild(el("div", { class: "fact" }, [el("b", { text: String(f[0]) }), el("span", { text: f[1] })])); });
    document.getElementById("gen").textContent = "Read from the database " + data.generated.slice(0, 10) + ".";
    famSel.addEventListener("change", function () { state.fam = famSel.value; state.shown = PAGE; renderResults(); });
    var firmSel = document.getElementById("firm");
    firmSel.addEventListener("change", function () { state.firm = firmSel.value; state.shown = PAGE; renderResults(); });
    var whenSel = document.getElementById("when");
    whenSel.addEventListener("change", function () { state.when = whenSel.value; state.shown = PAGE; renderCats(); renderResults(); });
    var q = document.getElementById("q");
    q.addEventListener("input", function () { state.q = q.value.trim().toLowerCase(); state.shown = PAGE; renderResults(); });
    document.getElementById("more").addEventListener("click", function () { state.shown += PAGE; renderResults(); });
    // Front-end or CDSC: offered once the API says which each rule is.
    var chargeSel = document.getElementById("charge");
    document.getElementById("chargeLabel").hidden = !data.passages.some(function (p) { return CHARGE[p.benefit]; });
    chargeSel.addEventListener("change", function () { state.charge = chargeSel.value; state.shown = PAGE; renderResults(); });
    document.getElementById("clear").addEventListener("click", function () {
      state.cat = state.fam = state.firm = state.charge = state.q = ""; state.when = "current"; state.all = false; state.shown = PAGE;
      famSel.value = firmSel.value = chargeSel.value = q.value = ""; whenSel.value = "current";
      renderCats(); renderResults(); q.focus();
    });
    renderCats(); renderFirms(); renderResults(); renderChanges();
  }

  // Everything comes from the database through the API (CEO, 30 Dec): published rules only, each with every filing
  // whose link was checked to land on the rule's words. ?api= points at another copy of the same API (for testing).
  var API = (new URLSearchParams(location.search).get("api") || "https://mf-api-ochre.vercel.app").replace(/\/$/, "");
  var FAMILY = function (trust) { return /alger/i.test(trust) ? "Alger" : /dws/i.test(trust) ? "DWS" : null; };
  // One page of rules; a request that fails is tried twice more before the page gives up.
  function getPage(url, triesLeft) {
    return fetch(url).then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .catch(function (e) {
        if (!triesLeft) throw e;
        return new Promise(function (ok) { window.setTimeout(ok, 900); }).then(function () { return getPage(url, triesLeft - 1); });
      });
  }
  function getAll(after, acc) {
    return getPage(API + "/api/rules?topic=waivers,intermediary_variations&limit=500" + (after ? "&after=" + after : ""), 2)
      .then(function (page) { acc = acc.concat(page.rules); return page.next_after ? getAll(page.next_after, acc) : acc; });
  }
  function cite(f) { return { form: f.form_type, date: f.filing_date, accession: f.accession, url: f.exact_link, fragment: "" }; }
  function fromApi(rules) {
    var mine = rules.filter(function (r) { return FAMILY(r.trust); }), byId = {}, trustNewest = {};
    function dates(r) { return r.filings.map(function (f) { return f.filing_date; }).concat(r.filing_date || []).sort(); }
    mine.forEach(function (r) {
      byId[r.rule_id] = r;
      var d = dates(r); r._first = d[0]; r._last = d[d.length - 1];
      if (!trustNewest[r.trust] || r._last > trustNewest[r.trust]) trustNewest[r.trust] = r._last;
    });
    var passages = [], changes = [];
    mine.forEach(function (r) {
      var cites = r.filings.filter(function (f) { return f.exact_link; }).map(cite);
      // The rule's own link (its first filing) was checked before the rule was published; use it if the filing
      // list does not carry it yet.
      if (/#:~:text=/.test(r.sec_filing_url || "") && !cites.some(function (c) { return c.accession === r.accession; }))
        cites.push({ form: r.form_type, date: r.filing_date, accession: r.accession, url: r.sec_filing_url, fragment: "" });
      cites.sort(function (a, b) { return a.date < b.date ? 1 : a.date > b.date ? -1 : 0; });
      if (!cites.length) return;
      r._cites = cites;
      // Old wording with its new wording on file is shown under "What changed". Where the "old" wording is still in
      // the filing that first carries the "new" wording, nothing was replaced: it stays in the list on its own dates.
      var to = r.replaced_by_rule_id && byId[r.replaced_by_rule_id];
      var stillFiled = !!(to && r._last >= to._first);
      if (r.replaced && to && !stillFiled) return;
      // Current = still filed: no end date, and in a filing within 12 months of its trust's newest filing.
      var cut = (+trustNewest[r.trust].slice(0, 4) - 1) + trustNewest[r.trust].slice(4);
      var ended = !stillFiled && !!(r.replaced || r.effective_to);
      var newer = r.filings.filter(function (f) { return !f.exact_link && f.filing_date > cites[0].date; })
        .sort(function (a, b) { return a.filing_date < b.filing_date ? 1 : -1; })[0];
      passages.push({ family: FAMILY(r.trust), trust: r.trust, firm: r.intermediary || "", heading: r.section_heading || "",
                      classes: r.class_scope || "", cat: r.waiver_category || "other", benefit: r.benefit || "", quote: r.quote, cites: cites,
                      lastFiled: r._last, firstFiled: r._first, ended: ended, current: !ended && r._last > cut,
                      timeline: r.filings.map(function (f) { return { date: f.filing_date, form: f.form_type, accession: f.accession, link: f.exact_link || "" }; })
                        .sort(function (x, y) { return x.date < y.date ? -1 : x.date > y.date ? 1 : 0; }),
                      newer: newer ? { form: newer.form_type, date: newer.filing_date, accession: newer.accession } : null });
    });
    mine.forEach(function (r) {
      var to = r.replaced_by_rule_id && byId[r.replaced_by_rule_id];
      if (!r._cites || !to || !to._cites) return;
      // A change is old wording that stopped and new wording that started. Where the old wording is still in the
      // filing that first carries the new wording, both are in force together: not shown as a change.
      if (r._last >= to._first) return;
      var oldC = r._cites[0], newC = to._cites[to._cites.length - 1];   // last filing with the old words; first with the new
      changes.push({ family: FAMILY(r.trust), trust: r.trust, firm: to.intermediary || r.intermediary || "",
                     old: Object.assign({ quote: r.quote }, oldC), new: Object.assign({ quote: to.quote }, newC) });
    });
    return { generated: new Date().toISOString(), passages: passages, changes: changes };
  }
  // Four views, one at a time (CEO, 30 Dec: each is a tab of its own, no scrolling up and down one long page).
  // The address says which (waivers.html#calc); the tab of the view on screen is marked in the top bar.
  var VIEWS = ["find", "calc", "changes", "firms"], HOME_TITLE = document.title;
  function viewNow() { var v = location.hash.slice(1); return VIEWS.indexOf(v) < 0 ? "find" : v; }
  function show(toPanel) {
    var v = viewNow();
    [].forEach.call(document.querySelectorAll("[data-view]"), function (n) { n.hidden = n.getAttribute("data-view") !== v; });
    [].forEach.call(document.querySelectorAll('#navbar nav a[href^="waivers.html#"]'), function (a) {
      if (a.getAttribute("href") === "waivers.html#" + v) {
        a.setAttribute("aria-current", "page");
      } else a.removeAttribute("aria-current");
    });
    var h1 = document.querySelector('.top [data-view="' + v + '"] h1');
    document.title = v === "find" ? HOME_TITLE : h1.textContent + " \u2014 Loadmap";
    if (toPanel) document.getElementById("view-" + v).scrollIntoView();
    else window.scrollTo(0, 0);
  }
  var nextToPanel = false;
  function go(v, toPanel) {
    if (viewNow() === v) { show(toPanel); return; }
    nextToPanel = !!toPanel; location.hash = "#" + v;
  }
  window.addEventListener("hashchange", function () { var p = nextToPanel; nextToPanel = false; show(p); });
  show(false);

  getAll(0, []).then(fromApi).then(init).catch(function () {
    document.getElementById("count").textContent = "The waiver data did not load from the database. Try again in a minute.";
  });
})();
