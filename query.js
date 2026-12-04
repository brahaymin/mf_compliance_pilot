/* Dataset filter engine shared by the site's pages (and the twin of mcp/datasets.py).
 *
 * It applies the filters listed in a dataset definition (datasets/<id>.json) and nothing else, so the
 * page and the MCP server answer a question the same way. tests/test_dataset_parity.py runs the same
 * questions through this file (in Node) and through mcp/datasets.py and fails on any difference.
 * Rows keep the data file's order. Works in the browser (window.DatasetQuery) and in Node (require).
 */
(function (root) {
  "use strict";

  function str(v) {
    if (v === null || v === undefined) return "";
    if (Array.isArray(v)) return v.map(str).join(" ");
    return String(v);
  }

  // "field", "field[].sub" (sub-field of each item of a list), "field@label" (label ids -> label text)
  function fieldText(row, spec, def) {
    var at = spec.indexOf("@");
    if (at !== -1) {
      var labels = (def && def.labels) || {};
      var ids = row[spec.slice(0, at)];
      if (!Array.isArray(ids)) return "";
      return ids.map(function (id) { return labels[id] && labels[id].label ? labels[id].label : id; }).join(" ");
    }
    var br = spec.indexOf("[].");
    if (br !== -1) {
      var items = row[spec.slice(0, br)];
      var sub = spec.slice(br + 3);
      if (!Array.isArray(items)) return "";
      return items.map(function (it) { return it && typeof it === "object" ? str(it[sub]) : ""; }).join(" ");
    }
    return str(row[spec]);
  }

  function asList(v) {
    if (v === null || v === undefined || v === "") return [];
    return Array.isArray(v) ? v.filter(function (x) { return x !== "" && x !== null; }).map(String) : [String(v)];
  }

  function isEmpty(v) {
    return v === null || v === undefined || v === "" || v === false || (Array.isArray(v) && v.length === 0);
  }

  function makeTest(f, value, def) {
    var t = f.type;
    if (t === "text") {
      var q = String(value).trim().toLowerCase();
      if (!q) return null;
      return function (row) {
        var hay = f.fields.map(function (s) { return fieldText(row, s, def); }).join(" ").toLowerCase();
        return hay.indexOf(q) !== -1;
      };
    }
    if (t === "any_of") {
      var wanted = asList(value);
      if (!wanted.length) return null;
      return function (row) {
        var have = asList(row[f.field]);
        return wanted.some(function (w) { return have.indexOf(w) !== -1; });
      };
    }
    if (t === "token") {
      // whole-word match on a list field (e.g. tickers), ignoring case; "a, b c" asks for any of them
      var tokens = [];
      asList(value).forEach(function (v) {
        v.split(/[ \t\r\n,]+/).forEach(function (w) { if (w) tokens.push(w.toUpperCase()); });
      });
      if (!tokens.length) return null;
      return function (row) {
        var have = asList(row[f.field]).map(function (x) { return x.toUpperCase(); });
        return tokens.some(function (w) { return have.indexOf(w) !== -1; });
      };
    }
    if (t === "equals") {
      var eq = String(value);
      return function (row) { return str(row[f.field]) === eq; };
    }
    if (t === "date_min") {
      var lo = String(value);
      return function (row) { var d = str(row[f.field]); return d !== "" && d >= lo; };
    }
    if (t === "date_max") {
      var hi = String(value);
      return function (row) { var d = str(row[f.field]); return d !== "" && d <= hi; };
    }
    if (t === "exclude_label") {
      return function (row) { return asList(row[f.field]).indexOf(f.value) === -1; };
    }
    throw new Error("unknown filter type: " + t);
  }

  // state: {filter id: value}. Unknown ids are an error (never silently ignored), so a question the
  // page cannot ask is refused in the same way by both engines.
  function apply(rows, def, state) {
    state = state || {};
    var byId = {};
    (def.filters || []).forEach(function (f) { byId[f.id] = f; });
    var tests = [];
    Object.keys(state).forEach(function (id) {
      if (!byId[id]) throw new Error("unknown filter: " + id);
      if (isEmpty(state[id])) return;
      var t = makeTest(byId[id], state[id], def);
      if (t) tests.push(t);
    });
    return rows.filter(function (row) { return tests.every(function (t) { return t(row); }); });
  }

  function keyOf(row, def) {
    return (def.key || []).map(function (k) { return str(row[k]); }).join("|");
  }

  var api = { apply: apply, keyOf: keyOf, fieldText: fieldText };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.DatasetQuery = api;
})(typeof window !== "undefined" ? window : this);
