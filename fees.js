// The Fee changes tab. It asks the API's "fee_changes" contract (loadmap_api.js) and draws what comes back: which
// rows fit, their order, their counts, the figures, the labels and the links are all the API's. This script only
// lays the rows out, one card per fund and filing, and writes dates and figures the way the site writes them.
(function () {
  "use strict";
  var LOADMAP = window.LOADMAP, PAGE = 50;
  function $(id) { return document.getElementById(id); }
  var els = { q: $("feeQ"), field: $("feeField"), direction: $("feeDirection"), size: $("feeSize"), clear: $("feeClear"),
              status: $("status"), list: $("fees"), more: $("feeMore"), onFile: $("feeOnFile"), note: $("feeNote") };
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var shown = 0, lastCard = null, lastKey = "", asking = 0, timer = null, menusDrawn = false;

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
  // A figure as the site writes it: two decimals, or as many as the figure has (0.005).
  function figure(v) {
    var two = v.toFixed(2);
    return (Number(two) === v ? two : String(v)).replace("-", "\u2212");
  }
  function percent(v) { return figure(v) + "%"; }
  // The fee line and direction menus are filled from the first answer, so until then a choice named in the
  // address (fees.html?q=balanced&field=total) is what is asked for.
  var at = new URLSearchParams(window.location.search);
  function choice() {
    return { q: els.q.value, field: menusDrawn ? els.field.value : (at.get("field") || ""),
             direction: menusDrawn ? els.direction.value : (at.get("direction") || ""), min_change: els.size.value };
  }
  function chosen(c) { return !!(c.q.trim() || c.field || c.direction || c.min_change); }
  function say(text, kind) { els.status.textContent = text; els.status.className = "notice " + (kind || "info"); els.status.hidden = !text; }

  function menus(m) {
    if (menusDrawn) return;
    [[els.field, m.fields], [els.direction, m.directions]].forEach(function (pair) {
      pair[1].forEach(function (o) {
        var op = el("option", { text: o.label }); op.value = o.id; pair[0].appendChild(op);
      });
    });
    els.field.value = at.get("field") || "";
    els.direction.value = at.get("direction") || "";
    menusDrawn = true;
  }

  // One filing's figure: the number, linked to the filing at that row of the fee table.
  function cell(f, label) {
    var said = label + ": form " + f.form + ", filed " + day(f.filing_date) + ", accession " + f.accession +
      ". Printed in the filing: " + f.printed + (f.row_label ? " (row: " + f.row_label + ")" : "");
    return el("td", { cls: "num" }, [el("a", { text: percent(f.value), href: f.link, title: said }),
      el("span", { cls: "fee-filed", text: "filed " + day(f.filing_date) })]);
  }
  function line(r) {
    var who = [el("span", { cls: "fee-class", text: r.class_name || r.class_contract_id })];
    if (r.ticker) who.push(el("span", { cls: "ticker small", text: r.ticker }));
    var what = [el("span", { text: r.field_label })];
    if (r.note) what.push(el("span", { cls: "fee-note", text: r.note }));
    return el("tr", {}, [el("td", {}, who), el("td", {}, what), cell(r.old_filing, "Earlier filing"),
      cell(r.new_filing, "Newer filing"),
      el("td", { cls: "num delta " + r.direction, text: (r.direction === "up" ? "+" : "") + figure(r.change) + " pts" })]);
  }
  // Rows arrive with a fund's filing kept together, so a card is opened when the fund or the filing changes.
  function draw(rows) {
    rows.forEach(function (r) {
      var key = r.series_id + "|" + r.new_filing.accession;
      if (key !== lastKey) {
        var head = el("tr", {}, [el("th", { text: "Share class" }), el("th", { text: "Fee line" }),
          el("th", { text: "Earlier", cls: "num" }), el("th", { text: "Newer", cls: "num" }), el("th", { text: "Change", cls: "num" })]);
        var body = el("tbody");
        var sub = [r.trust, "series " + r.series_id, "form " + r.new_filing.form + " filed " + day(r.new_filing.filing_date),
          "accession " + r.new_filing.accession].filter(Boolean).join(" \u00b7 ");
        lastCard = body;
        lastKey = key;
        els.list.appendChild(el("article", { cls: "fund-card" }, [el("h2", { text: r.fund_name || r.series_id }),
          el("p", { cls: "sub", text: sub }),
          el("div", { cls: "fee-table-wrap" }, [el("table", { cls: "fee-table" }, [el("thead", {}, [head]), body])])]));
      }
      lastCard.appendChild(line(r));
    });
  }

  function address(c) {
    var parts = [];
    [["q", c.q.trim()], ["field", c.field], ["direction", c.direction], ["min_change", c.min_change]].forEach(function (p) {
      if (p[1]) parts.push(p[0] + "=" + encodeURIComponent(p[1]));
    });
    var api = new URLSearchParams(window.location.search).get("api");
    if (api) parts.push("api=" + encodeURIComponent(api));
    window.history.replaceState(null, "", window.location.pathname + (parts.length ? "?" + parts.join("&") : ""));
  }

  function ask(fresh) {
    var c = choice(), mine = ++asking, any = chosen(c);
    if (fresh) { shown = 0; lastCard = null; lastKey = ""; }
    els.clear.hidden = !any;
    address(c);
    // With no choice made the tab shows no rows: one row is asked for, only for the counts, the date and the menus.
    LOADMAP.ask("fee_changes", LOADMAP.feeChangesQuestion(c, shown, any ? PAGE : 1)).then(function (d) {
      if (mine !== asking) return;
      menus(d.menus);
      els.onFile.textContent = d.all_rows.toLocaleString() + " fee changes on file" +
        (d.about.read_through ? ", from prospectus updates filed through " + day(d.about.read_through) : "") + ".";
      els.note.textContent = d.about.note;
      if (fresh) els.list.textContent = "";
      if (!any) {
        els.more.hidden = true;
        say(d.all_rows ? "Type a fund, trust or ticker, or pick a fee line, to see its changes." : "No fee changes are on file yet.");
        return;
      }
      draw(d.rows);
      shown += d.rows.length;
      els.more.hidden = shown >= d.total;
      say(d.total ? "Showing " + shown.toLocaleString() + " of " + d.total.toLocaleString() + " changes that fit. Check each against the SEC filing."
                  : "No fee change fits. Try fewer words or another fee line.");
    }).catch(function (e) {
      if (mine !== asking) return;
      say(e.said || "Could not load fee changes. Please try again in a moment.", "warn");
    });
  }

  // The address can carry the choices, so a search can be shared.
  els.q.value = at.get("q") || "";
  els.size.value = at.get("min_change") || "";

  els.q.addEventListener("input", function () {
    window.clearTimeout(timer);
    timer = window.setTimeout(function () { ask(true); }, 350);
  });
  [els.field, els.direction, els.size].forEach(function (s) { s.addEventListener("change", function () { ask(true); }); });
  els.clear.addEventListener("click", function () {
    els.q.value = ""; els.field.value = ""; els.direction.value = ""; els.size.value = "";
    ask(true);
  });
  els.more.addEventListener("click", function () { ask(false); });
  ask(true);
})();
