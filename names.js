(function () {
  "use strict";

  var ASSET_VERSION = (document.documentElement.getAttribute("data-asset-version") || "1").replace(/[^\w.-]/g, "");
  var DATA_URL = "names_policy80.json?v=" + ASSET_VERSION;
  // The dataset definition lists the filters (shared with the MCP server; see query.js and
  // mcp_server/datasets.py). The page draws its filter controls from it and filters with query.js.
  var DEF_URL = "datasets/names.json?v=" + ASSET_VERSION;
  var DISCLAIMER = "Pilot data, not legal advice";
  var SOURCE_LABEL = "SEC EDGAR public filings";

  var els = {
    status: document.getElementById("status"),
    results: document.getElementById("names"),
    meta: document.getElementById("names-meta"),
    search: document.getElementById("namesSearch"),
    form: document.getElementById("namesSearchForm"),
    filters: document.getElementById("namesFilters"),
  };

  var allRows = [];
  var def = null;          // datasets/names.json
  var controls = {};       // filter id -> input element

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

  function formatScore(score) {
    if (typeof score !== "number") return "—";
    return score.toFixed(2);
  }

  function addMeta(term, value) {
    if (!els.meta) return;
    els.meta.appendChild(el("dt", { text: term }));
    els.meta.appendChild(el("dd", { text: value }));
  }

  function renderMeta(meta) {
    if (!els.meta) return;
    while (els.meta.firstChild) els.meta.removeChild(els.meta.firstChild);
    meta = meta || {};
    // Last updated: the newest daily update applied to the page, else the full rebuild.
    var updates = Array.isArray(meta.daily_updates) ? meta.daily_updates : [];
    var last = meta.generated_at;
    updates.forEach(function (u) { if (u && u.applied_at && (!last || u.applied_at > last)) last = u.applied_at; });
    addMeta("Last updated", formatGeneratedAt(last));
    addMeta("Source", SOURCE_LABEL);
    var review = meta.review_score || {};
    var ver = meta.verification;
    if (ver && typeof ver.rows === "number") {
      // Since the 2 Dec 2026 rebuild the full accuracy wording is in the accuracy box under this card
      // (scripts/site_chrome.py); the card keeps the short form.
      var checked = typeof ver.highlight_checked === "number" ? ver.highlight_checked : 0;
      addMeta(
        "Checks",
        "Every policy sentence was checked word for word against its filing (" + checked.toLocaleString("en-US") +
          " of " + ver.rows.toLocaleString("en-US") + "). " +
          (ver.person_review && typeof ver.person_review.n === "number" && typeof ver.person_review.correct === "number"
            ? "A person's spot check: " + ver.person_review.correct + " of " + ver.person_review.n + " correct."
            : "A person's 20-row review is pending and not yet published as a score.")
      );
      return;
    }
    // Do not present score_both_correct (Nov 18 names grade 0.90) or the
    // Nov 18 gate result as current. Match the accuracy-bar wording.
    var policy = "";
    if (typeof review.policy_sentence_score === "number") {
      var n = review.n != null ? String(review.n) : "20";
      policy = "Policy sentences were graded " + formatScore(review.policy_sentence_score) +
        " on a " + n + "-row sample (Nov 18). ";
    }
    addMeta(
      "Accuracy",
      "Fund names are taken from the linked filing. Where the SEC yearly series list still differs, that list name is noted on the row. Earlier series-list names are shown as “formerly named.” " +
        policy +
        "A new 20-row sample of the changed names is being graded and is not yet published as a score."
    );
  }

  var labelText = {};   // label id -> short label, from meta.labels (rules in the master list)

  function labelsOf(row) {
    return (Array.isArray(row.labels) ? row.labels : []).map(function (id) { return labelText[id] || id; });
  }

  function policyCell(row) {
    var td = el("td", { className: "policy" });
    if (row.row_role === "notice") td.appendChild(el("div", { className: "row-notice", text: "Notice (not the policy itself):" }));
    td.appendChild(el("div", { className: "policy-text", text: row.policy_sentence || "—" }));
    var labels = labelsOf(row);
    if (labels.length) {
      var chips = el("div", { className: "row-labels" });
      labels.forEach(function (name, i) {
        chips.appendChild(el("span", { className: "row-label label-" + row.labels[i], text: name }));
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

  function renderTable(rows, total) {
    while (els.results.firstChild) els.results.removeChild(els.results.firstChild);

    var article = el("article", { className: "card" });
    article.appendChild(el("h2", {
      className: "card-title",
      text: "Showing " + rows.length.toLocaleString("en-US") + " of " + total.toLocaleString("en-US") + " rows"
    }));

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

    var tbody = document.createElement("tbody");
    rows.forEach(function (row) {
      var tr = document.createElement("tr");
      tr.appendChild(fundCell(row));
      tr.appendChild(stackedCell(row.series_id, "series"));
      tr.appendChild(el("td", { className: "date", text: row.filing_date || "—" }));
      tr.appendChild(el("td", { className: "form", text: row.form || "—" }));
      tr.appendChild(policyCell(row));
      var linkCell = el("td", { className: "edgar" });
      linkCell.appendChild(filingLink(row.sec_filing_url));
      tr.appendChild(linkCell);
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
    article.appendChild(wrap);
    els.results.appendChild(article);
  }

  function filterById(id) {
    var found = null;
    (def && def.filters || []).forEach(function (f) { if (f.id === id) found = f; });
    return found;
  }

  function optionsFor(f) {
    if (f.options_from === "labels") {
      return Object.keys(def.labels || {}).map(function (id) { return { value: id, text: def.labels[id].label }; });
    }
    return (f.options || []).map(function (v) { return { value: v, text: v }; });
  }

  // Draw one control per filter in the definition (the text search box already exists on the page).
  function buildControls() {
    if (els.search) controls.q = els.search;
    if (!els.filters || !def) return;
    while (els.filters.firstChild) els.filters.removeChild(els.filters.firstChild);
    (def.filters || []).forEach(function (f) {
      if (f.id === "q" || f.id === "series_id") return;   // search box above; series ID via address only
      var wrap = el("label", { className: "names-filter filter-" + f.type });
      var input;
      if (f.type === "any_of" || f.type === "equals") {
        input = document.createElement("select");
        var any = el("option", { text: "Any" });
        any.value = "";
        input.appendChild(any);
        optionsFor(f).forEach(function (o) {
          var opt = el("option", { text: o.text });
          opt.value = o.value;
          input.appendChild(opt);
        });
      } else if (f.type === "date_min" || f.type === "date_max") {
        input = document.createElement("input");
        input.type = "date";
      } else if (f.type === "exclude_label") {
        input = document.createElement("input");
        input.type = "checkbox";
      } else if (f.type === "token") {
        input = document.createElement("input");
        input.type = "search";
        input.placeholder = "e.g. FIFGX";
        input.autocomplete = "off";
        input.spellcheck = false;
        input.addEventListener("input", applyFilter);
      } else {
        return;
      }
      input.id = "namesFilter-" + f.id;
      input.setAttribute("data-filter", f.id);
      if (f.type === "exclude_label") {
        wrap.appendChild(input);
        wrap.appendChild(el("span", { text: " " + f.label }));
      } else {
        wrap.appendChild(el("span", { text: f.label + " " }));
        wrap.appendChild(input);
      }
      input.addEventListener("change", applyFilter);
      controls[f.id] = input;
      els.filters.appendChild(wrap);
    });
  }

  function readState() {
    var state = {};
    Object.keys(controls).forEach(function (id) {
      var c = controls[id];
      var f = filterById(id);
      if (!f) return;
      if (c.type === "checkbox") { if (c.checked) state[id] = true; }
      else if (f.type === "any_of") { if (c.value) state[id] = c.value.split(MULTI_SEP); }
      else if (c.value && String(c.value).trim()) state[id] = c.value;
    });
    // filters with no control on the page (e.g. series ID) are kept from the address
    Object.keys(urlState).forEach(function (id) { if (!controls[id]) state[id] = urlState[id]; });
    return state;
  }

  var urlState = {};

  function stateFromUrl() {
    var out = {};
    var params = new URLSearchParams(window.location.search);
    params.forEach(function (value, key) {
      var f = filterById(key);
      if (!f) return;
      if (f.type === "any_of" || f.type === "token") (out[key] = out[key] || []).push(value);
      else if (f.type === "exclude_label") out[key] = value === "1" || value === "true";
      else out[key] = value;
    });
    return out;
  }

  // A link may ask for several values of one filter (e.g. ?label=merger&label=liquidating, as the MCP's
  // site_link does). The dropdown holds one choice, so add one choice that stands for all of them;
  // picking any other choice replaces it.
  var MULTI_SEP = "\n";
  function addMultiOption(select, f, values) {
    var names = {};
    optionsFor(f).forEach(function (o) { names[o.value] = o.text; });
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
      else if (Array.isArray(v) && v.length > 1 && c.tagName === "SELECT") c.value = addMultiOption(c, filterById(id), v);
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

  function applyFilter() {
    if (!def) return;
    var state = readState();
    var filtered;
    try {
      filtered = window.DatasetQuery.apply(allRows, def, state);
    } catch (e) {
      setStatus("error", e.message);
      return;
    }
    writeUrl(state);
    renderTable(filtered, allRows.length);
    setStatus("info", DISCLAIMER);
  }

  function render(data, definition) {
    allRows = (data && data.rows) || [];
    def = definition;
    var defs = (def && def.labels) || (data && data.meta && data.meta.labels) || {};
    Object.keys(defs).forEach(function (id) { labelText[id] = defs[id] && defs[id].label ? defs[id].label : id; });
    renderMeta(data && data.meta);
    buildControls();
    urlState = stateFromUrl();
    setControls(urlState);
    applyFilter();
  }

  if (els.form) {
    els.form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      applyFilter();
    });
  }
  if (els.search) {
    els.search.addEventListener("input", applyFilter);
  }

  function getJson(url, what) {
    return fetch(url, { credentials: "same-origin" }).then(function (res) {
      if (!res.ok) throw new Error("Could not load " + what + " (" + res.status + ")");
      return res.json();
    });
  }

  Promise.all([getJson(DATA_URL, "names rule data"), getJson(DEF_URL, "the dataset definition")])
    .then(function (both) { render(both[0], both[1]); })
    .catch(function (err) {
      setStatus("error", err.message || "Could not load names rule data.");
    });
})();
