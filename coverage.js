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

  // The API's "coverage" answer, shown as it came: the library's size as last counted, and how much of each kind
  // the website shows. Every number, name and date is the API's; this only writes them out.
  function render(answer) {
    els.results.innerHTML = "";
    var lib = answer.library, families = answer.families.join(" and ");

    els.results.appendChild(card("What the library holds", function (article) {
      var p = el("p", { className: "coverage-meta" });
      text(p, (lib.counted_at_utc ? "Counted from the database on " + lib.counted_at_utc + " UTC. " : "") +
        (lib.filings != null ? fmt(lib.filings) + " filings" : "Filings unavailable") +
        (lib.first_filing && lib.newest_filing ? " dated " + lib.first_filing + " to " + lib.newest_filing : "") +
        (lib.trusts != null ? " · " + fmt(lib.trusts) + " trusts" : "") +
        (lib.funds != null ? " · " + fmt(lib.funds) + " funds" : "") +
        (lib.share_classes != null ? " · " + fmt(lib.share_classes) + " share classes" : "") +
        ".");
      article.appendChild(p);
    }));

    els.results.appendChild(card("What this site shows", function (article) {
      if (families) {
        article.appendChild(el("p", { className: "coverage-meta",
          text: "Waiver and breakpoint passages are read trust by trust; so far from " + families + "." }));
      }
      article.appendChild(table(
        [
          { label: "What", key: "label" },
          { label: "On file", key: "count", numeric: true },
          { label: "Filed in the past 12 months", key: "current", numeric: true }
        ],
        answer.shown
      ));
    }));

    els.results.appendChild(card("Filings by year", function (article) {
      article.appendChild(table(
        [{ label: "Year", key: "year" }, { label: "Filings", key: "filings", numeric: true }],
        lib.by_year
      ));
    }));

    els.results.appendChild(card("Filings by form type", function (article) {
      article.appendChild(table(
        [{ label: "Form type", key: "form_type" }, { label: "Filings", key: "filings", numeric: true }],
        lib.by_form_type
      ));
    }));

    setStatus("info", answer.note);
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
        // one date per tab (CEO, 31 Dec): the day its new filings have been read through, where the API gives it
        // (t.checked_through), else the newest filing its data comes from
        [{ label: "Tab", key: "label" }, { label: "Data through", key: "through" }, { label: "What that date is", key: "basis" }],
        answer.tabs.map(function (t) {
          return t.checked_through
            ? { label: t.label, through: day(t.checked_through), basis: "Every new filing through that day has been read for this tab." }
            : { label: t.label, through: day(t.data_through) || null, basis: t.basis };
        })
      ));
    });
    box.id = "fresh-card";
    var holder = document.getElementById("fresh-tabs");
    holder.innerHTML = "";
    holder.appendChild(box);
  }
  if (window.MF_FRESH) window.MF_FRESH.answer.then(freshness).catch(function () {});

  // One question to the API's "coverage" contract (loadmap_api.js); the page keeps no data and counts nothing.
  window.LOADMAP.ask("coverage")
    .then(render)
    .catch(function (err) {
      setStatus("error", err.message || "Could not load coverage.");
    });
})();
