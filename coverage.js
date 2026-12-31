(function () {
  "use strict";

  var ASSET_VERSION = (document.documentElement.getAttribute("data-asset-version") || "1").replace(/[^\w.-]/g, "");

  var els = {
    status: document.getElementById("status"),
    results: document.getElementById("coverage"),
  };

  function text(node, value) {
    node.textContent = value == null ? "" : String(value);
  }

  function el(tag, opts) {
    var node = document.createElement(tag);
    opts = opts || {};
    if (opts.className) node.className = opts.className;
    if (opts.text != null) text(node, opts.text);
    return node;
  }

  function fmt(n) {
    if (n == null || n === "") return "—";
    var num = Number(n);
    if (!isFinite(num)) return String(n);
    return num.toLocaleString("en-US");
  }

  function setStatus(kind, message) {
    if (!els.status) return;
    els.status.className = "notice " + kind;
    els.status.textContent = message;
    els.status.hidden = !message;
  }

  function table(headers, rows) {
    var wrap = el("div", { className: "coverage-table-wrap" });
    var t = el("table", { className: "coverage-table" });
    var thead = document.createElement("thead");
    var tr = document.createElement("tr");
    headers.forEach(function (h) {
      var th = el("th", { text: h.label });
      if (h.numeric) th.className = "num";
      tr.appendChild(th);
    });
    thead.appendChild(tr);
    t.appendChild(thead);
    var tbody = document.createElement("tbody");
    rows.forEach(function (row) {
      var r = document.createElement("tr");
      headers.forEach(function (h) {
        var td = document.createElement("td");
        if (h.numeric) {
          td.className = "num";
          text(td, fmt(row[h.key]));
        } else {
          text(td, row[h.key] == null ? "—" : row[h.key]);
        }
        r.appendChild(td);
      });
      tbody.appendChild(r);
    });
    t.appendChild(tbody);
    wrap.appendChild(t);
    return wrap;
  }

  function card(title, bodyFn) {
    var article = el("article", { className: "card coverage-card" });
    article.appendChild(el("h2", { className: "card-title", text: title }));
    bodyFn(article);
    return article;
  }

  // What the database holds, counted from the database itself (the data set "coverage", through the API).
  function render(data) {
    els.results.innerHTML = "";
    var meta = (data && data.meta) || {};
    var filings = (data && data.filings) || {};
    var trusts = (data && data.trusts) || {};
    var rules = (data && data.rules) || {};

    els.results.appendChild(card("What the database holds", function (article) {
      var p = el("p", { className: "coverage-meta" });
      text(p, (meta.counted_at_utc ? "Counted from the database on " + meta.counted_at_utc + " UTC. " : "") +
        (filings.count != null ? fmt(filings.count) + " filings" : "Filings unavailable") +
        (filings.filing_date_min && filings.filing_date_max
          ? " dated " + filings.filing_date_min + " to " + filings.filing_date_max
          : "") +
        (trusts.count != null ? " · " + fmt(trusts.count) + " trusts" : "") +
        (data.funds && data.funds.count != null ? " · " + fmt(data.funds.count) + " funds" : "") +
        (data.share_classes && data.share_classes.count != null ? " · " + fmt(data.share_classes.count) + " share classes" : "") +
        (rules.count != null ? " · " + fmt(rules.count) + " rules on this site" : "") +
        ".");
      article.appendChild(p);
      if (meta.coverage_note) article.appendChild(el("p", { className: "coverage-meta", text: meta.coverage_note }));
    }));

    els.results.appendChild(card("Filings by year", function (article) {
      article.appendChild(table(
        [{ label: "Year", key: "year" }, { label: "Filings", key: "count", numeric: true }],
        filings.by_year || []
      ));
    }));

    els.results.appendChild(card("Filings by form type", function (article) {
      article.appendChild(table(
        [{ label: "Form type", key: "form_type" }, { label: "Filings", key: "count", numeric: true }],
        filings.by_form_type || []
      ));
    }));

    els.results.appendChild(card("Rules on this site", function (article) {
      var p = el("p", { className: "coverage-meta" });
      text(p, fmt(rules.count) + " rules, each quoted word for word from a filing, from " + fmt(rules.trusts) +
        " trusts and " + fmt(rules.filings) + " filings." +
        (data.sales_charge_tables && data.sales_charge_tables.count != null
          ? " " + fmt(data.sales_charge_tables.count) + " sales charge tables." : ""));
      article.appendChild(p);
      article.appendChild(table(
        [
          { label: "Kind of rule", key: "topic_label" },
          { label: "Rules", key: "count", numeric: true },
          { label: "Trusts", key: "trusts", numeric: true }
        ],
        rules.by_topic || []
      ));
    }));

    var note = meta.privacy_note || "Aggregated public-filing counts only; not legal advice.";
    setStatus("info", note);
  }

  // How current each tab is: the API's freshness answer (freshness.js asked it), shown as it came. The dates and
  // their order are the API's; this only writes them out.
  function freshness(answer) {
    var lib = answer.library || {}, day = window.MF_FRESH.day;
    var box = card("How current each tab is", function (article) {
      var p = el("p", { className: "coverage-meta" });
      text(p, lib.newest_filing
        ? "Newest filing in the library: " + day(lib.newest_filing) +
          (lib.filings != null ? " (" + fmt(lib.filings) + " filings" + (lib.counted_on ? ", counted " + day(lib.counted_on) : "") + ")." : ".")
        : "The library's newest filing is not on file.");
      article.appendChild(p);
      article.appendChild(table(
        [{ label: "Tab", key: "label" }, { label: "Data through", key: "through" }, { label: "What that date is", key: "basis" },
         { label: "New filings checked through", key: "checked" }],
        answer.tabs.map(function (t) {
          return { label: t.label, through: day(t.data_through) || null, basis: t.basis, checked: day(t.checked_through) || null };
        })
      ));
    });
    box.id = "fresh-card";
    var holder = document.getElementById("fresh-tabs");
    holder.innerHTML = "";
    holder.appendChild(box);
  }
  if (window.MF_FRESH) window.MF_FRESH.answer.then(freshness).catch(function () {});

  // The data comes from the database through the API (data.js); the page keeps no data file.
  window.MF_DATA.get("coverage", "coverage")
    .then(render)
    .catch(function (err) {
      setStatus("error", err.message || "Could not load coverage.");
    });
})();
