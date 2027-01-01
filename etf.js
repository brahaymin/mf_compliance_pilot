// The MF to ETF tab. It asks the API's "etf_classes" contract (loadmap_api.js) and draws what comes back: which
// funds fit, their order, their classes and the order of those, the counts, the figures and the links are all the
// API's. This script only lays the funds out, one card per fund with its share classes, and writes dates and
// figures the way the site writes them. It ranks and compares nothing.
(function () {
  "use strict";
  var LOADMAP = window.LOADMAP, FIRST = 10, PAGE = 25;
  function $(id) { return document.getElementById(id); }
  var els = { q: $("etfQ"), clear: $("etfClear"), status: $("status"), list: $("etf"), more: $("etfMore"),
              onFile: $("etfOnFile"), note: $("etfNote") };
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var shown = 0, asking = 0, timer = null;

  function el(tag, opts, kids) {
    var n = document.createElement(tag);
    opts = opts || {};
    if (opts.text != null) n.textContent = opts.text;
    if (opts.cls) n.className = opts.cls;
    if (opts.title) n.title = opts.title;
    if (opts.href) { n.href = opts.href; n.target = "_blank"; n.rel = "noopener"; }
    (kids || []).forEach(function (k) { n.appendChild(k); });
    return n;
  }
  function day(d) {
    var p = String(d || "").split("-");
    return p.length === 3 ? MONTHS[+p[1] - 1] + " " + (+p[2]) + ", " + p[0] : "";
  }
  // A figure as the site writes it: two decimals, or as many as the figure has (0.025).
  function figure(v) {
    var two = v.toFixed(2);
    return (Number(two) === v ? two : String(v)).replace("-", "\u2212");
  }
  function say(text, kind) { els.status.textContent = text; els.status.className = "notice " + (kind || "info"); els.status.hidden = !text; }

  // One figure of one class: the number, linked to the filing at that row of the fee table.
  function cell(g, c, label) {
    if (!g) return el("td", { cls: "num" }, [el("span", { cls: "fee-note", text: "none printed" })]);
    var said = label + ": form " + c.filing.form + ", filed " + day(c.filing.filing_date) + ", accession " + c.filing.accession +
      ". Printed in the filing: " + g.printed + (g.row_label ? " (row: " + g.row_label + ")" : "");
    return el("td", { cls: "num" }, [el("a", { text: figure(g.value) + "%", href: g.link, title: said })]);
  }
  function line(c) {
    var who = [el("span", { cls: "fee-class", text: c.class_name || c.class_contract_id })];
    if (c.etf) who.push(el("span", { cls: "etf-tag", text: "ETF" }));
    var from = [el("span", { text: "Form " + c.filing.form + " filed " + day(c.filing.filing_date) }),
      el("span", { cls: "fee-accession", text: "accession " + c.filing.accession })];
    if (c.note) from.push(el("span", { cls: "fee-note", text: c.note }));
    return el("tr", {}, [el("td", {}, who),
      el("td", {}, [c.ticker ? el("span", { cls: "ticker small", text: c.ticker }) : el("span", { cls: "fee-note", text: "no ticker on file" })]),
      cell(c.total, c, "Total"), cell(c.net, c, "After fee waiver"), el("td", { cls: "fee-src" }, from)]);
  }
  function draw(funds) {
    funds.forEach(function (f) {
      var head = el("tr", {}, [el("th", { text: "Share class" }), el("th", { text: "Ticker" }),
        el("th", { text: "Total", cls: "num" }), el("th", { text: "After fee waiver", cls: "num" }),
        el("th", { text: "Prospectus update" })]);
      var sub = [f.trust, "series " + f.series_id].filter(Boolean).join(" \u00b7 ");
      els.list.appendChild(el("article", { cls: "fund-card" }, [el("h2", { text: f.fund_name || f.series_id }),
        el("p", { cls: "sub", text: sub }),
        el("div", { cls: "fee-table-wrap" }, [el("table", { cls: "etf-classes" }, [el("thead", {}, [head]),
          el("tbody", {}, f.classes.map(line))])])]));
    });
  }

  function address(q) {
    var parts = [];
    if (q) parts.push("q=" + encodeURIComponent(q));
    var api = new URLSearchParams(window.location.search).get("api");
    if (api) parts.push("api=" + encodeURIComponent(api));
    window.history.replaceState(null, "", window.location.pathname + (parts.length ? "?" + parts.join("&") : ""));
  }

  function ask(fresh) {
    var q = els.q.value.trim(), mine = ++asking;
    if (fresh) shown = 0;
    els.clear.hidden = !q;
    address(q);
    // On landing only the first few funds are shown; the rest come with a search or with "Show more".
    LOADMAP.ask("etf_classes", LOADMAP.etfClassesQuestion({ q: q }, shown, !q && !shown ? FIRST : PAGE)).then(function (d) {
      if (mine !== asking) return;
      els.onFile.textContent = d.all_funds.toLocaleString() + " funds on file with " + d.all_classes.toLocaleString() +
        " share classes, " + d.all_etf_classes.toLocaleString() + " of them ETF classes" +
        (d.about.read_through ? ", from prospectus updates filed through " + day(d.about.read_through) : "") + ".";
      els.note.textContent = d.about.note;
      if (fresh) els.list.textContent = "";
      draw(d.funds);
      shown += d.funds.length;
      els.more.hidden = shown >= d.total;
      say(!d.all_funds ? "No funds are on file yet."
        : !d.total ? "No fund fits. Try fewer words, or a ticker."
        : "Showing " + shown.toLocaleString() + " of " + d.total.toLocaleString() + (q ? " funds that fit." : " funds.") +
          " Check each against the SEC filing.");
    }).catch(function (e) {
      if (mine !== asking) return;
      say(e.said || "Could not load the fund list. Please try again in a moment.", "warn");
    });
  }

  // The address can carry the words, so a search can be shared.
  els.q.value = new URLSearchParams(window.location.search).get("q") || "";
  els.q.addEventListener("input", function () {
    window.clearTimeout(timer);
    timer = window.setTimeout(function () { ask(true); }, 350);
  });
  els.clear.addEventListener("click", function () { els.q.value = ""; ask(true); });
  els.more.addEventListener("click", function () { ask(false); });
  ask(true);
})();
