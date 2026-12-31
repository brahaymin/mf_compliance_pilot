// Breakpoints tab. Shows each filing's Class A sales charge table exactly as printed (heading, rows, footnotes),
// asked from the API's breakpoints contract through loadmap_api.js. Typing an amount asks the API which printed row
// holds it; this file works nothing out. Every link was checked in a browser to land on that row (or, where the
// same row repeats in another table, on its own table).
(function () {
  "use strict";
  var asking = 0, typing = 0;
  function el(tag, attrs, kids) {
    var n = document.createElement(tag);
    if (attrs) for (var k in attrs) {
      if (k === "text") n.textContent = attrs[k]; else if (k === "class") n.className = attrs[k]; else n.setAttribute(k, attrs[k]);
    }
    (kids || []).forEach(function (c) { if (c) n.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return n;
  }
  function fmtDate(d) {
    var p = d.split("-");
    return ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][+p[1] - 1] + " " + (+p[2]) + ", " + p[0];
  }
  function link(href, text) { return el("a", { href: href, target: "_blank", rel: "noopener", text: text }); }
  function failed() { document.getElementById("bp-out").textContent = "The sales charge tables did not load from the database. Try again in a minute."; }

  function render(t) {
    var out = document.getElementById("bp-out");
    out.textContent = "";
    if (t.intro) out.appendChild(el("p", { class: "bp-intro", text: t.intro }));
    out.appendChild(el("p", { class: "bp-head", text: t.heading }));
    var head = el("tr", null, t.columns.map(function (c, i) { return el("th", { scope: "col", class: i ? "n" : "", text: c }); }).concat([el("th", { scope: "col", text: "" })]));
    var body = el("tbody");
    t.rows.forEach(function (r) {
      body.appendChild(el("tr", { class: r.holds_amount ? "on" : "" }, [
        el("td", { text: r.label }), el("td", { class: "n", text: r.offering }), el("td", { class: "n", text: r.nav }),
        el("td", { class: "n", text: r.dealer }),
        el("td", { class: "go" }, [r.link ? link(r.link, "Open on EDGAR") : null])
      ]));
    });
    out.appendChild(el("div", { class: "bp-wrap" }, [el("table", { class: "bp" }, [el("thead", null, [head]), body])]));
    if (t.footnotes.length) out.appendChild(el("ul", { class: "bp-notes" }, t.footnotes.map(function (n) { return el("li", { text: n }); })));
    out.appendChild(el("p", { class: "cite bp-cite" }, [
      t.trust + " \u00b7 " + t.form_type + " filed " + fmtDate(t.filing_date) + " \u00b7 accession " + t.accession + " \u00b7 ",
      t.link ? link(t.link, "Open the table on EDGAR") : null
    ]));
  }

  // Ask for the chosen table with the amount typed. An amount the API cannot read marks no row.
  function ask() {
    var mine = ++asking, table = document.getElementById("bp-table").value, amount = document.getElementById("bp-amt").value;
    LOADMAP.ask("breakpoints", LOADMAP.breakpointsQuestion(table, amount))
      .catch(function (e) { if (e.status !== 400) throw e; return LOADMAP.ask("breakpoints", LOADMAP.breakpointsQuestion(table, "")); })
      .then(function (d) { if (mine === asking) render(d.tables[0]); })
      .catch(function () { if (mine === asking) failed(); });
  }

  LOADMAP.ask("breakpoints").then(function (d) {
    var sel = document.getElementById("bp-table");
    if (!d.tables.length) throw new Error("no tables");
    d.tables.forEach(function (t) {
      sel.appendChild(el("option", { value: String(t.table_id), text: t.label.length > 120 ? t.label.slice(0, 117) + "\u2026" : t.label }));
    });
    sel.addEventListener("change", ask);
    document.getElementById("bp-amt").addEventListener("input", function () { window.clearTimeout(typing); typing = window.setTimeout(ask, 250); });
    ask();
  }).catch(failed);
})();
