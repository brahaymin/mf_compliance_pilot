// The one way a Loadmap tab asks the API. The questions and their answers are the contracts (API repository,
// contracts/): summary, passages, changes, breakpoints, freshness, search, names, coverage, fee_changes, etf_classes. A tab shows what comes back. It does not filter, count,
// name, order or date anything itself, so the website and the MCP server give the same answer.
// Also loaded by the same-answer check (scripts/same_answer_check.py, through node) to build the very addresses
// the tabs ask.
(function (root) {
  "use strict";
  if (root.LOADMAP) return;   // loaded once per page, however many script tags name it
  var DEFAULT = "https://mf-api-ochre.vercel.app";

  // The address of one question: /api/v1/<contract>?<what was chosen>, leaving out what was not chosen.
  function address(base, name, params) {
    var parts = [];
    Object.keys(params || {}).forEach(function (k) {
      var v = params[k];
      if (v === undefined || v === null || v === "") return;
      parts.push(encodeURIComponent(k) + "=" + encodeURIComponent(String(v)));
    });
    return base.replace(/\/$/, "") + "/api/v1/" + name + (parts.length ? "?" + parts.join("&") : "");
  }

  // What Find a passage asks for the choices on screen. The menu's "the fund's own waivers only" is firm=none.
  function passagesQuestion(choice, offset, limit) {
    return { when: choice.when || "current", situation: choice.situation, family: choice.family,
             firm: choice.firm === "_fund" ? "none" : choice.firm, benefit: choice.charge,
             q: (choice.q || "").trim(), offset: offset || 0, limit: limit || 10 };
  }
  function changesQuestion(offset, limit) { return { offset: offset || 0, limit: limit || 5 }; }
  function breakpointsQuestion(table, amount) { return { table: table, amount: (amount || "").trim() }; }
  // What the Search tab asks: the words typed, one kind or everything, wording filed in the past 12 months.
  function searchQuestion(q, scope, offset, limit) {
    return { q: (q || "").trim(), scope: scope || "all", when: "current", offset: offset || 0, limit: limit || 20 };
  }

  // What the Names rule tab asks for the choices on screen. Several tickers or labels go as one list.
  function namesQuestion(choice, offset, limit) {
    choice = choice || {};
    function list(v) { return Array.isArray(v) ? v.join(",") : (v || ""); }
    return { q: (choice.q || "").trim(), ticker: list(choice.ticker).trim(), label: list(choice.label), form: choice.form,
             role: choice.role, filed_from: choice.filed_from, filed_to: choice.filed_to,
             latest_only: choice.latest_only ? "true" : undefined, series_id: choice.series_id,
             accession: choice.accession, offset: offset || 0, limit: limit || 100 };
  }

  // What the Fee changes tab asks for the choices on screen: words (a fund, trust, class or ticker), one fee
  // line, up or down, and how large a change at least.
  function feeChangesQuestion(choice, offset, limit) {
    choice = choice || {};
    return { q: (choice.q || "").trim(), field: choice.field, direction: choice.direction, min_change: choice.min_change,
             series_id: choice.series_id, accession: choice.accession, offset: offset || 0, limit: limit || 50 };
  }

  // What the MF to ETF tab asks for the words on screen (a fund, trust, class or ticker).
  function etfClassesQuestion(choice, offset, limit) {
    choice = choice || {};
    return { q: (choice.q || "").trim(), ticker: choice.ticker, series_id: choice.series_id, cik: choice.cik,
             offset: offset || 0, limit: limit || 25 };
  }

  var api = { DEFAULT: DEFAULT, address: address, passagesQuestion: passagesQuestion, changesQuestion: changesQuestion,
              breakpointsQuestion: breakpointsQuestion, searchQuestion: searchQuestion, namesQuestion: namesQuestion,
              feeChangesQuestion: feeChangesQuestion, etfClassesQuestion: etfClassesQuestion };

  if (typeof module !== "undefined" && module.exports) { module.exports = api; return; }

  // In the browser. ?api= points at another copy of the same API (for testing).
  var base = (new URLSearchParams(root.location.search).get("api") || DEFAULT).replace(/\/$/, "");
  var asked = {}, busy = 0;
  function mark(n) { busy += n; if (busy > 0) document.body.setAttribute("data-busy", ""); else document.body.removeAttribute("data-busy"); }
  // After a quiet spell the API takes 8 to 12 seconds to wake up (measured 31 Dec 2026), and a question sent in
  // that time can fail at once. So a failed question is asked again after 1, 3 and then 6 seconds before giving up.
  var WAITS = [1000, 3000, 6000];
  function get(url, tried) {
    tried = tried || 0;
    return fetch(url).then(function (r) {
      if (r.ok) return r.json();
      // The API says in a plain sentence why it refuses a question; the error carries it as .said.
      return r.json().catch(function () { return {}; }).then(function (b) {
        var e = new Error("status " + r.status); e.status = r.status; e.said = b && b.error; throw e;
      });
    }).catch(function (e) {
      // A question the API refuses (400, 404) is not asked again.
      if ((e.status >= 400 && e.status < 500) || tried >= WAITS.length) throw e;
      return new Promise(function (ok) { root.setTimeout(ok, WAITS[tried]); }).then(function () { return get(url, tried + 1); });
    });
  }
  // Ask one question. The same question asked again on this visit is answered from the first answer.
  api.ask = function (name, params) {
    var url = address(base, name, params);
    if (!asked[url]) {
      mark(1);
      asked[url] = get(url).then(function (d) { mark(-1); return d; }, function (e) { mark(-1); delete asked[url]; throw e; });
    }
    return asked[url];
  };
  root.LOADMAP = api;
})(typeof window !== "undefined" ? window : this);
