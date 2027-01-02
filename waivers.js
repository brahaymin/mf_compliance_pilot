// Loadmap's four tabs: Find a passage, Breakpoints (breakpoints.js), What changed, Firms.
// Every answer comes from the API's contracts through loadmap_api.js (CEO, 31 Dec: one answer, whoever asks).
// This file only shows what the API says: it does not filter, count, name, order or date anything, and it never
// rewrites a passage. Every link is a primary document, checked to open on the quoted words.
(function () {
  "use strict";
  var root = window, PAGE = 10, STEP = 5;
  // Nothing is listed until the reader makes a choice (CEO, 30 Dec): all = "Everything" was pressed.
  var state = { situation: "", family: "", firm: "", charge: "", q: "", when: "current", all: false };
  var summary = null, shown = [], total = 0, asking = 0;
  var changes = [], changesAsked = false;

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
  function cite(c, cls) {
    return el("div", { class: cls || "cite" }, [c.form_type + " filed " + fmtDate(c.filing_date) + " \u00b7 accession " + c.accession + " \u00b7 ",
      el("a", { href: c.link, target: "_blank", rel: "noopener" }, ["Open on EDGAR"])]);
  }
  function failed() {
    document.getElementById("count").textContent = "The waiver data did not load from the database. Try again in a minute.";
  }

  function card(p) {
    // Every charge the passage is found under, as the API lists them (a paragraph that covers two shows both).
    var charges = p.charge_labels || (p.charge_label ? [p.charge_label] : []);
    var kids = [el("div", { class: "meta" }, [
      el("strong", { text: p.title }),
      el("span", { text: p.trust }),
      p.share_classes ? el("span", { text: p.share_classes }) : null
    ].concat(charges.map(function (c) { return el("span", { class: "charge", text: c }); })))];
    // Facts only: when the wording was last filed, and any newer filing whose link has not passed its check.
    if (!p.current) kids.push(el("div", { class: "aged", text: "Last filed " + fmtDate(p.last_filed) + (p.ended ? "; not in later filings" : "") }));
    kids.push(el("blockquote", { class: "quote" }, [el("mark", { text: "\u201c" + p.quote + "\u201d" })]), cite(p.source));
    var newer = p.newer_filing_link_not_checked;
    if (newer) kids.push(el("div", { class: "cite pending", text: "Also in the " + newer.form_type + " filed " + fmtDate(newer.filing_date) +
      " (accession " + newer.accession + "); the link to that spot has not passed its check yet." }));
    // Version timeline: every filing that prints these words, oldest first.
    kids.push(el("div", { class: "span" }, [el("b", { text: "Filed: " }), fmtDate(p.first_filed) + " \u2192 " +
      (p.current ? "current" : fmtDate(p.last_filed))]));
    if (p.filings.length > 1) {
      var items = p.filings.map(function (f) {
        var label = f.filing_date + " \u00b7 " + f.form_type + " \u00b7 " + f.accession;
        var now = f.role === "current";
        return el("li", { class: now ? "now" : "" }, [
          f.link ? el("a", { href: f.link, target: "_blank", rel: "noopener" }, [label]) : el("span", { text: label }),
          " \u2014 " + (now ? "Current" : "Historical") + (f.link ? "" : " (link not checked yet)")]);
      });
      kids.push(el("details", { class: "others" }, [el("summary", { text: "Version timeline (" + p.filings.length + " filings)" }),
        el("ul", { class: "timeline" }, items)]));
    }
    return el("article", { class: "card" }, kids);
  }

  function chosen() { return !!(state.all || state.situation || state.family || state.firm || state.charge || state.q); }
  function question(offset) { return LOADMAP.passagesQuestion(state, offset, PAGE); }
  function draw() {
    var box = document.getElementById("results");
    box.textContent = "";
    document.getElementById("clear").hidden = !chosen() && state.when === "current";
    if (!chosen()) {
      var pool = state.when === "current" ? summary.counts.current_passages : summary.counts.all_passages;
      document.getElementById("count").textContent = pool.toLocaleString("en-US") + (state.when === "current"
        ? " passages in filings of the past 12 months." : " passages filed since 2020, including wording no longer filed.") +
        " Pick a situation, a fund family or a firm, or type a few words, to see them.";
      document.getElementById("more").hidden = true;
      return;
    }
    shown.forEach(function (p) { box.appendChild(card(p)); });
    document.getElementById("count").textContent = total.toLocaleString("en-US") + " passage" + (total === 1 ? "" : "s");
    document.getElementById("more").hidden = total <= shown.length;
  }
  // A choice changed: ask again from the top. An answer that arrives after a newer question is dropped.
  function refresh() {
    var mine = ++asking;
    if (!chosen()) { shown = []; total = 0; draw(); return; }
    LOADMAP.ask("passages", question(0)).then(function (d) {
      if (mine !== asking) return;
      shown = d.passages; total = d.total; draw();
    }).catch(function () { if (mine === asking) failed(); });
  }
  function more() {
    var mine = asking;
    LOADMAP.ask("passages", question(shown.length)).then(function (d) {
      if (mine !== asking) return;
      shown = shown.concat(d.passages); total = d.total; draw();
    }).catch(function () { if (mine === asking) failed(); });
  }

  function chip(label, pressed, onClick) {
    var b = el("button", { type: "button", class: "chip", "aria-pressed": String(pressed) }, [label]);
    b.addEventListener("click", onClick);
    return b;
  }
  function renderSituations() {
    var box = document.getElementById("cats");
    box.textContent = "";
    box.appendChild(chip("Everything", state.all && !state.situation, function () { state.situation = ""; state.all = true; renderSituations(); refresh(); }));
    summary.situations.forEach(function (s) {
      box.appendChild(chip(s.label, state.situation === s.situation, function () { state.situation = s.situation; renderSituations(); refresh(); }));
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

  function renderChanges() {
    var box = document.getElementById("changelist"), all = summary.counts.changes;
    box.textContent = "";
    changes.forEach(function (c) {
      var nodes = diffMarks(c.before.quote, c.after.quote);
      function side(s, cls, label, ns) {
        return el("div", { class: "side " + cls }, [el("div", { class: "label", text: label }), el("p", {}, ns), cite(s)]);
      }
      box.appendChild(el("article", { class: "change" }, [
        el("div", { class: "when" }, [el("div", { text: fmtDate(c.changed_on) }), el("div", { text: [c.firm, c.family].filter(Boolean).join(" \u00b7 ") }), el("div", { class: "cite", text: c.trust })]),
        el("div", { class: "body" }, [side(c.before, "old", "Before", nodes[0]), side(c.after, "new", "After", nodes[1])])
      ]));
    });
    if (!all) { box.appendChild(el("p", { class: "sub", text: "No wording changes on file." })); return; }
    // Closed until asked for (CEO, 30 Dec): a count and a button, then 5 more at a time, newest first.
    box.appendChild(el("p", { class: "count", text: changes.length
      ? "Showing the " + changes.length + " most recent of " + all.toLocaleString("en-US") + " wording changes."
      : all.toLocaleString("en-US") + " wording changes on file." }));
    if (changes.length < all) {
      var btn = el("button", { type: "button", class: "more", text: changes.length ? "Show 5 more" : "Show the latest changes" });
      btn.addEventListener("click", function () {
        if (changesAsked) return;
        changesAsked = true;
        LOADMAP.ask("changes", LOADMAP.changesQuestion(changes.length, STEP)).then(function (d) {
          changesAsked = false; changes = changes.concat(d.changes); renderChanges();
        }).catch(function () { changesAsked = false; btn.textContent = "The changes did not load. Try again"; });
      });
      box.appendChild(btn);
    }
  }

  function renderFirms() {
    var sel = document.getElementById("firm");
    sel.appendChild(el("option", { value: "_fund" }, ["The fund's own waivers only"]));
    var box = document.getElementById("firmchips");
    summary.firms.forEach(function (f) {
      sel.appendChild(el("option", { value: f.firm }, [f.firm]));
      box.appendChild(chip(f.firm + " (" + f.current_passages + ")", false, function () {
        state.firm = f.firm; sel.value = f.firm; refresh();
        go("find", true);
      }));
    });
  }

  function init(d) {
    summary = d;
    var fams = summary.families.map(function (f) { return f.family; });
    var famSel = document.getElementById("fam");
    fams.forEach(function (f) { famSel.appendChild(el("option", { value: f }, [f])); });
    var facts = document.getElementById("facts");
    [[summary.counts.current_passages.toLocaleString("en-US"), "passages in filings of the past 12 months, word for word"],
     [summary.counts.filings_linked, "SEC filings linked"], [fams.length, "fund families: " + fams.join(" and ")],
     [summary.counts.changes, "changes with before and after"]]
      .forEach(function (f) { facts.appendChild(el("div", { class: "fact" }, [el("b", { text: String(f[0]) }), el("span", { text: f[1] })])); });
    throughSummary = summary.data_through;
    stamp();
    famSel.addEventListener("change", function () { state.family = famSel.value; refresh(); });
    var firmSel = document.getElementById("firm");
    firmSel.addEventListener("change", function () { state.firm = firmSel.value; refresh(); });
    var whenSel = document.getElementById("when");
    whenSel.addEventListener("change", function () { state.when = whenSel.value; refresh(); });
    var q = document.getElementById("q"), typing = 0;
    q.addEventListener("input", function () {
      root.clearTimeout(typing);
      typing = root.setTimeout(function () { state.q = q.value.trim(); refresh(); }, 250);
    });
    document.getElementById("more").addEventListener("click", more);
    // Front-end or CDSC: offered when the API says which each passage is.
    var chargeSel = document.getElementById("charge");
    document.getElementById("chargeLabel").hidden = !summary.charges.length;
    chargeSel.addEventListener("change", function () { state.charge = chargeSel.value; refresh(); });
    document.getElementById("clear").addEventListener("click", function () {
      root.clearTimeout(typing);
      state.situation = state.family = state.firm = state.charge = state.q = ""; state.when = "current"; state.all = false;
      famSel.value = firmSel.value = chargeSel.value = q.value = ""; whenSel.value = "current";
      renderSituations(); refresh(); q.focus();
    });
    renderSituations(); renderFirms(); refresh(); renderChanges();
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
    stamp();
  }
  // The line under the page: how current the tab on screen is. The API says it (contract "freshness": the newest
  // filing the tab's data comes from, and, for a tab whose new filings are checked on a schedule, the day that check
  // ran through). The newest filings may print nothing for the tab, so the check's day is the one date shown: without
  // it the tab looks weeks behind when it is not, and two dates side by side confuse (CEO, 31 Dec). This page dates
  // nothing itself.
  var throughSummary = "", fresh = null;
  function stamp() {
    var gen = document.getElementById("gen"), page = "waivers.html#" + viewNow(), text = "";
    ((fresh && fresh.tabs) || []).forEach(function (t) {
      // one date (CEO, 31 Dec), and the API picks it: current_through and the sentence saying what it is
      if (t.page === page && t.current_through) text = "Data through " + fmtDate(t.current_through) + ". " + t.current_basis;
    });
    if (!text && throughSummary) text = "Data through " + fmtDate(throughSummary) + ", the newest filing read.";
    gen.textContent = text;
  }
  LOADMAP.ask("freshness").then(function (answer) { fresh = answer; stamp(); }).catch(function () { /* the summary's date stays */ });
  var nextToPanel = false;
  function go(v, toPanel) {
    if (viewNow() === v) { show(toPanel); return; }
    nextToPanel = !!toPanel; location.hash = "#" + v;
  }
  window.addEventListener("hashchange", function () { var p = nextToPanel; nextToPanel = false; show(p); });
  show(false);

  LOADMAP.ask("summary").then(init).catch(failed);
})();
