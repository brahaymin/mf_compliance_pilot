// Breakpoint calculator. Shows each filing's Class A sales charge table exactly as printed (heading, rows,
// footnotes) from breakpoints.json, built by scripts/build_breakpoints.py. Typing an amount only highlights the
// printed row whose range holds it; every link was checked in a browser to land on that row (or, where the same
// row repeats in another table, on its own table).
(function () {
  "use strict";
  var COLS = {
    DWS: ["Amount of Purchase", "Sales Charge As a Percentage of Offering Price*", "Sales Charge As a Percentage of Net Asset Value**", "Allowed to Dealers as a Percentage of Offering Price"],
    Alger: ["Purchase Amount", "Sales Charge as a % of Offering Price", "Sales Charge as a % of Net Asset Value", "Dealer Allowance as a % of Offering Price"]
  };
  var tables = [];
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

  function render() {
    var t = tables[+document.getElementById("bp-table").value];
    var raw = document.getElementById("bp-amt").value.replace(/[$,\s]/g, "");
    var amt = raw === "" || isNaN(+raw) ? null : +raw;
    var out = document.getElementById("bp-out");
    out.textContent = "";
    if (t.src.intro) out.appendChild(el("p", { class: "bp-intro", text: t.src.intro }));
    out.appendChild(el("p", { class: "bp-head", text: t.table.heading }));
    var cols = COLS[t.src.family];
    var head = el("tr", null, cols.map(function (c, i) { return el("th", { scope: "col", class: i ? "n" : "", text: c }); }).concat([el("th", { scope: "col", text: "" })]));
    var body = el("tbody");
    t.table.rows.forEach(function (r) {
      var on = amt !== null && amt >= r.low && (r.high === null || amt < r.high);
      body.appendChild(el("tr", { class: on ? "on" : "" }, [
        el("td", { text: r.label }), el("td", { class: "n", text: r.offering }), el("td", { class: "n", text: r.nav }),
        el("td", { class: "n", text: r.dealer }),
        el("td", { class: "go" }, [r.link ? link(r.link, "Open on EDGAR") : null])
      ]));
    });
    out.appendChild(el("div", { class: "bp-wrap" }, [el("table", { class: "bp" }, [el("thead", null, [head]), body])]));
    var notes = t.table.footnotes.length ? t.table.footnotes : t.notes;
    if (notes && notes.length) out.appendChild(el("ul", { class: "bp-notes" }, notes.map(function (n) { return el("li", { text: n }); })));
    out.appendChild(el("p", { class: "cite bp-cite" }, [
      t.src.trust + " · " + t.src.form + " filed " + fmtDate(t.src.date) + " · accession " + t.src.accession + " · ",
      t.table.link ? link(t.table.link, "Open the table on EDGAR") : null
    ]));
  }

  fetch("breakpoints.json").then(function (r) { return r.json(); }).then(function (d) {
    var sel = document.getElementById("bp-table");
    d.sources.forEach(function (s) {
      // DWS prints its footnotes once, under the last table; they apply to every table above them.
      var shared = [];
      s.tables.forEach(function (t) { if (t.footnotes.length) shared = t.footnotes; });
      s.tables.forEach(function (t) {
        var name = s.family === "DWS" ? "DWS · " + t.heading : "Alger · " + s.trust;
        sel.appendChild(el("option", { value: String(tables.length), text: name.length > 120 ? name.slice(0, 117) + "…" : name }));
        tables.push({ src: s, table: t, notes: shared });
      });
    });
    sel.addEventListener("change", render);
    document.getElementById("bp-amt").addEventListener("input", render);
    render();
  }).catch(function () { document.getElementById("bp-out").textContent = "The breakpoint tables did not load."; });
})();
