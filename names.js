/* Names rule page: asks the API's "names" contract (loadmap_api.js), the same question the MCP's Names tools ask,
   and shows what comes back. Which rows fit the choices, how many, in what order and under which labels is the
   API's answer; this script draws the table and the choices, nothing more. */
(function () {
  "use strict";

  var PAGE = 100;            // rows asked for at a time; "Show more" asks for the next ones
  var DISCLAIMER = "Pilot data, not legal advice";
  var SOURCE_LABEL = "SEC EDGAR public filings";

  var els = {
    status: document.getElementById("status"),
    results: document.getElementById("names"),
    meta: document.getElementById("names-meta"),
    search: document.getElementById("namesSearch"),
    form: document.getElementById("namesSearchForm"),
    filters: document.getElementById("namesFilters"),
    more: document.getElementById("more"),
  };

  var controls = {};       // choice id -> input element
  var menus = null;        // the choices that exist, from the API's answer
  var offset = 0;          // where the rows on screen end
  var seq = 0;             // only the newest question's answer is drawn
  var tbody = null, title = null;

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

  function setStatus(kind, message) {
    if (!els.status) return;
    els.status.className = "notice " + kind;
    els.status.textContent = message;
    els.status.hidden = !message;
  }

  function isSecUrl(url) {
    return typeof url === "string" && (
      url.indexOf("https://www.sec.gov/") === 0 ||
      url.indexOf("https://sec.gov/") === 0
    );
  }

  function formatGeneratedAt(value) {
    if (!value) return "—";
    var d = new Date(value);
    if (isNaN(d.getTime())) return String(value);
    try {
      return new Intl.DateTimeFormat("en-US", {
        timeZone: "America/Chicago",
        year: "numeric",
        month: "short",
        day: "numeric",
        hour: "numeric",
        minute: "2-digit",
        timeZoneName: "short"
      }).format(d);
    } catch (e) {
      return String(value);
    }
  }

  function addMeta(term, value) {
    if (!els.meta) return;
    els.meta.appendChild(el("dt", { text: term }));
    els.meta.appendChild(el("dd", { text: value }));
  }

  // The card at the top: when the rows were last updated and how they were checked (the answer's "about").
  function renderMeta(about) {
    if (!els.meta) return;
    while (els.meta.firstChild) els.meta.removeChild(els.meta.firstChild);
    about = about || {};
    addMeta("Last updated", formatGeneratedAt(about.last_updated));
    addMeta("Source", SOURCE_LABEL);
    if (typeof about.rows_checked !== "number" || typeof about.links_checked !== "number") return;
    var person = about.person_review;
    addMeta(
      "Checks",
      "Every policy sentence was checked word for word against its filing (" + about.links_checked.toLocaleString("en-US") +
        " of " + about.rows_checked.toLocaleString("en-US") + "). " +
        (person ? "A person's spot check: " + person.correct + " of " + person.n + " correct."
                : "A person's 20-row review is pending and not yet published as a score.")
    );
  }

  function policyCell(row) {
    var td = el("td", { className: "policy" });
    if (row.row_role === "notice") td.appendChild(el("div", { className: "row-notice", text: "Notice (not the policy itself):" }));
    td.appendChild(el("div", { className: "policy-text", text: row.quote || "—" }));
    if (row.labels.length) {
      var chips = el("div", { className: "row-labels" });
      row.labels.forEach(function (label) {
        chips.appendChild(el("span", { className: "row-label label-" + label.id, text: label.label }));
      });
      td.appendChild(chips);
    }
    if (row.status_note) td.appendChild(el("div", { className: "status-note", text: row.status_note }));
    return td;
  }




  function splitItems(value) {
    if (value == null || value === "") return [];
    return String(value).split(";").map(function (part) { return part.trim(); }).filter(Boolean);
  }

  function stackedCell(value, className) {
    var td = el("td", { className: className });
    var items = splitItems(value);
    if (!items.length) {
      text(td, "—");
      return td;
    }
    items.forEach(function (item) {
      td.appendChild(el("div", { className: "names-item", text: item }));
    });
    return td;
  }


  function fundCell(row) {
    var td = el("td", { className: "fund" });
    var name = row && row.fund_name != null ? String(row.fund_name).trim() : "";
    td.appendChild(el("div", { className: "names-item", text: name || "—" }));
    // SEC identifiers (blank when the fund could not be tied to its series; never guessed)
    if (Array.isArray(row.tickers) && row.tickers.length) {
      td.appendChild(el("div", {
        className: "fund-tickers",
        text: (row.tickers.length === 1 ? "Ticker: " : "Tickers: ") + row.tickers.join(", ")
      }));
    }
    var ids = [];
    if (row.trust) ids.push(String(row.trust));
    if (row.cik) ids.push("CIK " + row.cik);
    if (row.file_no_811) ids.push(String(row.file_no_811));
    if (ids.length) td.appendChild(el("div", { className: "fund-trust", text: "Trust: " + ids.join(" · ") }));
    var others = row && row.other_funds_count;
    if (typeof others === "number" && others > 0) {
      td.appendChild(el("div", {
        className: "fund-others",
        text: "and " + others + " other funds in this filing"
      }));
    }
    var nameNote = row && row.name_note;
    if (typeof nameNote === "string" && nameNote.trim()) {
      td.appendChild(el("div", { className: "fund-note fund-name-note", text: nameNote }));
    }
    if (Array.isArray(row.formerly_named) && row.formerly_named.length) {
      var parts = row.formerly_named.map(function (item) {
        var nm = item && item.name ? String(item.name) : "";
        var yrs = item && item.years ? String(item.years) : "";
        return yrs ? (nm + " (" + yrs + ")") : nm;
      }).filter(Boolean);
      if (parts.length) {
        td.appendChild(el("div", {
          className: "fund-formerly",
          text: "Formerly named: " + parts.join("; ")
        }));
      }
    }
    var note = row && row.note;
    if (typeof note === "string" && note.trim()) {
      td.appendChild(el("div", { className: "fund-note", text: note }));
    }
    return td;
  }

  function filingLink(url) {
    if (!isSecUrl(url)) return el("span", { text: "—" });
    var a = el("a", { text: "View" });
    a.href = url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    return a;
  }

  // An empty table under its heading; the rows are added as the API hands them over.
  function startTable() {
    while (els.results.firstChild) els.results.removeChild(els.results.firstChild);

    var article = el("article", { className: "card" });
    title = el("h2", { className: "card-title" });
    article.appendChild(title);

    var wrap = el("div", { className: "names-table-wrap" });
    var table = el("table", { className: "names-table" });
    var thead = document.createElement("thead");
    var headRow = document.createElement("tr");
    [
      { label: "Fund name", className: "fund" },
      { label: "Series ID", className: "series" },
      { label: "Filing date", className: "date" },
      { label: "Form", className: "form" },
      { label: "Policy sentence or notice", className: "policy" },
      { label: "EDGAR", className: "edgar" }
    ].forEach(function (h) {
      headRow.appendChild(el("th", { className: h.className, text: h.label }));
    });
    thead.appendChild(headRow);

    var colgroup = document.createElement("colgroup");
    ["fund", "series", "date", "form", "policy", "edgar"].forEach(function (name) {
      colgroup.appendChild(el("col", { className: name }));
    });
    table.appendChild(colgroup);
    table.appendChild(thead);
    tbody = document.createElement("tbody");
    table.appendChild(tbody);
    wrap.appendChild(table);
    article.appendChild(wrap);
    els.results.appendChild(article);
  }

  function addRows(rows) {
    rows.forEach(function (row) {
      var tr = document.createElement("tr");
      tr.appendChild(fundCell(row));
      tr.appendChild(stackedCell(row.series_id, "series"));
      tr.appendChild(el("td", { className: "date", text: row.filing_date || "—" }));
      tr.appendChild(el("td", { className: "form", text: row.form_type || "—" }));
      tr.appendChild(policyCell(row));
      var linkCell = el("td", { className: "edgar" });
      linkCell.appendChild(filingLink(row.link));
      tr.appendChild(linkCell);
      tbody.appendChild(tr);
    });
  }

  // The choices on the page, in the order they have always been shown. Which labels, forms and row types exist
  // comes from the API's answer (menus).
  var CHOICES = [
    { id: "ticker", kind: "words", style: "token", label: "Ticker" },
    { id: "label", kind: "menu", style: "any_of", label: "Label", many: true },
    { id: "form", kind: "menu", style: "equals", label: "Form" },
    { id: "role", kind: "menu", style: "equals", label: "Row type" },
    { id: "filed_from", kind: "date", style: "date_min", label: "Filed on or after" },
    { id: "filed_to", kind: "date", style: "date_max", label: "Filed on or before" },
    { id: "latest_only", kind: "tick", style: "exclude_label", label: "Latest filing per fund only" },
    { id: "series_id", kind: "address" }      // no control: a link may carry it
  ];

  function choiceById(id) {
    var found = null;
    CHOICES.forEach(function (c) { if (c.id === id) found = c; });
    return id === "q" ? { id: "q", kind: "words" } : found;
  }

  function optionsFor(c) {
    if (!menus) return [];
    if (c.id === "label") return menus.labels.map(function (m) { return { value: m.id, text: m.label }; });
    if (c.id === "form") return menus.forms.map(function (v) { return { value: v, text: v }; });
    return menus.roles.map(function (m) { return { value: m.id, text: m.id }; });
  }

  // Draw one control per choice (the text search box already exists on the page).
  function buildControls() {
    if (els.search) controls.q = els.search;
    if (!els.filters) return;
    while (els.filters.firstChild) els.filters.removeChild(els.filters.firstChild);
    CHOICES.forEach(function (c) {
      if (c.kind === "address") return;
      var wrap = el("label", { className: "names-filter filter-" + c.style });
      var input;
      if (c.kind === "menu") {
        input = document.createElement("select");
        var any = el("option", { text: "Any" });
        any.value = "";
        input.appendChild(any);
        optionsFor(c).forEach(function (o) {
          var opt = el("option", { text: o.text });
          opt.value = o.value;
          input.appendChild(opt);
        });
      } else if (c.kind === "date") {
        input = document.createElement("input");
        input.type = "date";
      } else if (c.kind === "tick") {
        input = document.createElement("input");
        input.type = "checkbox";
      } else {
        input = document.createElement("input");
        input.type = "search";
        input.placeholder = "e.g. FIFGX";
        input.autocomplete = "off";
        input.spellcheck = false;
        input.addEventListener("input", askSoon);
      }
      input.id = "namesFilter-" + c.id;
      input.setAttribute("data-filter", c.id);
      if (c.kind === "tick") {
        wrap.appendChild(input);
        wrap.appendChild(el("span", { text: " " + c.label }));
      } else {
        wrap.appendChild(el("span", { text: c.label + " " }));
        wrap.appendChild(input);
      }
      input.addEventListener("change", askNow);
      controls[c.id] = input;
      els.filters.appendChild(wrap);
    });
  }

  function readState() {
    var state = {};
    Object.keys(controls).forEach(function (id) {
      var c = controls[id];
      var choice = choiceById(id);
      if (c.type === "checkbox") { if (c.checked) state[id] = true; }
      else if (choice.many) { if (c.value) state[id] = c.value.split(MULTI_SEP); }
      else if (c.value && String(c.value).trim()) state[id] = c.value;
    });
    // choices with no control on the page (e.g. series ID) are kept from the address
    Object.keys(urlState).forEach(function (id) { if (!controls[id]) state[id] = urlState[id]; });
    return state;
  }

  var urlState = {};

  function stateFromUrl() {
    var out = {};
    var params = new URLSearchParams(window.location.search);
    params.forEach(function (value, key) {
      var c = choiceById(key);
      if (!c) return;
      if (c.many) (out[key] = out[key] || []).push(value);
      else if (key === "ticker") out[key] = (out[key] ? out[key] + ", " : "") + value;   // as the box holds them
      else if (c.kind === "tick") out[key] = value === "1" || value === "true";
      else out[key] = value;
    });
    return out;
  }

  // A link may ask for several values of one choice (e.g. ?label=merger&label=liquidating, as the MCP's
  // site_link does). The dropdown holds one choice, so add one choice that stands for all of them;
  // picking any other choice replaces it.
  var MULTI_SEP = "\n";
  function addMultiOption(select, c, values) {
    var names = {};
    optionsFor(c).forEach(function (o) { names[o.value] = o.text; });
    var opt = el("option", { text: values.map(function (v) { return names[v] || v; }).join(" + ") });
    opt.value = values.join(MULTI_SEP);
    select.appendChild(opt);
    return opt.value;
  }

  function setControls(state) {
    Object.keys(state).forEach(function (id) {
      var c = controls[id];
      if (!c) return;
      var v = state[id];
      if (c.type === "checkbox") c.checked = !!v;
      else if (Array.isArray(v) && v.length > 1 && c.tagName === "SELECT") c.value = addMultiOption(c, choiceById(id), v);
      else if (Array.isArray(v) && c.tagName === "INPUT") c.value = v.join(", ");
      else c.value = Array.isArray(v) ? (v[0] || "") : v;
    });
  }

  function writeUrl(state) {
    if (!window.history || !window.history.replaceState) return;
    var params = new URLSearchParams();
    Object.keys(state).forEach(function (id) {
      var v = state[id];
      if (Array.isArray(v)) v.forEach(function (x) { params.append(id, x); });
      else if (v === true) params.append(id, "1");
      else if (v) params.append(id, v);
    });
    var q = params.toString();
    window.history.replaceState(null, "", window.location.pathname + (q ? "?" + q : ""));
  }

  // Ask the API for the rows that fit the choices on screen and draw its answer. append: the next rows of the
  // same question, added under the ones already shown.
  function ask(state, append) {
    var mine = ++seq;
    if (!append) offset = 0;
    return window.LOADMAP.ask("names", window.LOADMAP.namesQuestion(state, offset, PAGE)).then(function (d) {
      if (mine !== seq) return d;
      if (!menus) {                       // the first answer: draw the choices and the card at the top
        menus = d.menus;
        renderMeta(d.about);
        buildControls();
        setControls(urlState);
      }
      if (!append || !tbody) startTable();
      addRows(d.rows);
      offset = d.offset + d.rows.length;
      text(title, "Showing " + offset.toLocaleString("en-US") + " of " + d.total.toLocaleString("en-US") + " rows" +
        (d.total < d.all_rows ? " that fit (" + d.all_rows.toLocaleString("en-US") + " rows in all)" : ""));
      if (els.more) els.more.hidden = offset >= d.total;
      setStatus("info", DISCLAIMER);
      return d;
    });
  }

  function failed(err) {
    if (els.more) els.more.hidden = true;
    setStatus("error", err && err.said ? "That choice could not be used: " + err.said + "."
                                       : "Could not load names rule data. Please try again shortly.");
  }

  function askNow() {
    window.clearTimeout(timer);
    if (!menus) return;
    var state = readState();
    writeUrl(state);
    ask(state, false).catch(failed);
  }

  // While someone types, wait for a pause before asking.
  var timer = 0;
  function askSoon() {
    window.clearTimeout(timer);
    timer = window.setTimeout(askNow, 300);
  }

  if (els.form) {
    els.form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      askNow();
    });
  }
  if (els.search) {
    els.search.addEventListener("input", askSoon);
  }
  if (els.more) {
    els.more.addEventListener("click", function () { ask(readState(), true).catch(failed); });
  }

  // The first question is the one in the address (none: every row). If the address holds a choice that does not
  // exist, say so and show every row.
  urlState = stateFromUrl();
  ask(urlState, false).catch(function (err) {
    failed(err);
    if (!(err && err.said)) return;
    var said = els.status.textContent;
    urlState = {};
    return ask({}, false).then(function () { setStatus("error", said); }).catch(failed);
  });
})();
