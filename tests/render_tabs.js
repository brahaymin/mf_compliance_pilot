"use strict";
const fs = require("fs");
const path = require("path");
const { JSDOM, VirtualConsole } = require("jsdom");

const ROOT = path.resolve(__dirname, "..");

const TABS = [
  { name: "fees", html: "fees.html", script: "fees.js", pre: ["loadmap_api.js"], selector: "#fees .fund-card", at: "?q=Class%20C" },
  { name: "etf", html: "etf.html", script: "etf.js", pre: ["loadmap_api.js"], selector: "#etf .fund-card" },
  { name: "names", html: "index.html", script: "names.js", pre: ["loadmap_api.js"], selector: "#names tbody tr" },
  { name: "priorities", html: "priorities.html", script: "priorities.js", selector: "#priorityList article, #priorityList .card, #priorityList li, #priorityList .idea" },
  { name: "family-contacts", html: "family-contacts.html", script: "family-contacts.js", selector: "#family-contacts article, #family-contacts .card, #family-contacts section, #family-contacts li" },
  { name: "coverage", html: "coverage.html", script: "coverage.js", pre: ["loadmap_api.js"], selector: "#coverage tbody tr" },
];

// The pages ask the API for their data by name (data.js). Here the test stands in for the API: a data set is
// served from the file it is built as (tests/site_data_files.json; the database is loaded from the same files).
const SITE_DATA = JSON.parse(fs.readFileSync(path.join(__dirname, "site_data_files.json"), "utf8"));

// The Names rule tab asks the API's "names" contract; the test stands in with a locked answer of that contract
// (tests/fixtures/names_contract_answer.json, taken from the API repository's locked answers).
const NAMES_ANSWER = fs.readFileSync(path.join(__dirname, "fixtures", "names_contract_answer.json"), "utf8");

// The Fee changes tab asks the API's "fee_changes" contract; a locked answer of it (the API repository's locked
// answer to q=Class C) stands in the same way.
const FEES_ANSWER = fs.readFileSync(path.join(__dirname, "fixtures", "fee_changes_contract_answer.json"), "utf8");

// The MF to ETF tab asks the API's "etf_classes" contract; a locked answer of it (the API repository's locked
// answer to the tab's landing question) stands in the same way.
const ETF_ANSWER = fs.readFileSync(path.join(__dirname, "fixtures", "etf_classes_contract_answer.json"), "utf8");

// The Coverage tab asks the API's "coverage" contract; a locked answer of it stands in the same way.
const COVERAGE_ANSWER = fs.readFileSync(path.join(__dirname, "fixtures", "coverage_contract_answer.json"), "utf8");

function localFetch(url) {
  const raw = String(url);
  if (/\/api\/v1\/coverage(\?|$)/.test(raw)) {
    return Promise.resolve({ ok: true, status: 200, json: async () => JSON.parse(COVERAGE_ANSWER), text: async () => COVERAGE_ANSWER });
  }
  if (/\/api\/v1\/etf_classes(\?|$)/.test(raw)) {
    return Promise.resolve({ ok: true, status: 200, json: async () => JSON.parse(ETF_ANSWER), text: async () => ETF_ANSWER });
  }
  if (/\/api\/v1\/fee_changes(\?|$)/.test(raw)) {
    return Promise.resolve({ ok: true, status: 200, json: async () => JSON.parse(FEES_ANSWER), text: async () => FEES_ANSWER });
  }
  if (/\/api\/v1\/names(\?|$)/.test(raw)) {
    return Promise.resolve({ ok: true, status: 200, json: async () => JSON.parse(NAMES_ANSWER), text: async () => NAMES_ANSWER });
  }
  const asked = raw.split("?")[0].match(/\/api\/site-data\/([a-z0-9_]+)$/);
  const clean = asked ? (SITE_DATA[asked[1]] || "no-such-data-set") : raw.split("?")[0].replace(/^https?:\/\/[^/]+\//, "");
  const file = path.join(ROOT, path.basename(clean) === clean || clean.startsWith("/")
    ? path.basename(clean)
    : clean);
  // Serve sub-folder paths (e.g. datasets/names.json) from that folder, never outside ROOT; plain names
  // resolve at ROOT as before.
  const rel = path.normalize(clean.replace(/^\/+/, ""));
  const resolved = (rel.includes(path.sep) && !rel.startsWith("..") && !path.isAbsolute(rel))
    ? path.join(ROOT, rel)
    : path.join(ROOT, path.basename(clean));
  if (!fs.existsSync(resolved)) {
    return Promise.resolve({
      ok: false,
      status: 404,
      json: async () => { throw new Error("HTTP 404 " + raw); },
      text: async () => "",
    });
  }
  const text = fs.readFileSync(resolved, "utf8");
  return Promise.resolve({
    ok: true,
    status: 200,
    json: async () => JSON.parse(text),
    text: async () => text,
  });
}

function wait(ms) { return new Promise((r) => setTimeout(r, ms)); }

async function runTab(tab) {
  const errors = [];
  const virtualConsole = new VirtualConsole();
  virtualConsole.on("jsdomError", (err) => errors.push(err));
  virtualConsole.on("error", (err) => errors.push(err));
  const html = fs.readFileSync(path.join(ROOT, tab.html), "utf8");
  const dom = new JSDOM(html, {
    url: "https://pilot.test/" + tab.html + (tab.at || ""),
    runScripts: "outside-only",
    pretendToBeVisual: true,
    virtualConsole,
  });
  const { window } = dom;
  window.fetch = localFetch;
  window.addEventListener("error", (ev) => errors.push(ev.error || ev.message));
  window.addEventListener("unhandledrejection", (ev) => errors.push(ev.reason));
  for (const pre of ["data.js"].concat(tab.pre || [])) window.eval(fs.readFileSync(path.join(ROOT, pre), "utf8"));
  const script = fs.readFileSync(path.join(ROOT, tab.script), "utf8");
  window.eval(script);
  if (window.document.readyState === "loading") {
    window.document.dispatchEvent(new window.Event("DOMContentLoaded"));
  }
  // Allow fetch()+render() promise chains (and their .catch) to settle.
  await wait(200);
  const bodyText = window.document.body.textContent || "";
  const status = (window.document.getElementById("status") ||
    window.document.getElementById("priorityCounts") ||
    { textContent: "" }).textContent || "";
  if (/Could not load/i.test(status) || /Could not load/i.test(bodyText) && window.document.querySelectorAll(tab.selector).length === 0) {
    errors.push(new Error(tab.name + " showed a load error: " + status));
  }
  const hits = window.document.querySelectorAll(tab.selector).length;
  if (hits < 1) {
    errors.push(new Error(tab.name + " rendered 0 nodes for " + tab.selector + "; status=" + JSON.stringify(status)));
  }
  if (tab.name === "etf") {
    // The tab draws the answer and nothing else: every fund and class, in the answer's order, with the answer's links.
    const answer = JSON.parse(ETF_ANSWER);
    const doc = window.document;
    if (hits !== answer.funds.length) errors.push(new Error("etf drew " + hits + " cards; the answer has " + answer.funds.length + " funds"));
    const names = Array.prototype.map.call(doc.querySelectorAll("#etf .fund-card h2"), (n) => n.textContent);
    if (JSON.stringify(names) !== JSON.stringify(answer.funds.map((f) => f.fund_name))) errors.push(new Error("etf cards are not the answer's funds, in its order"));
    const classes = [];
    answer.funds.forEach((f) => f.classes.forEach((c) => classes.push(c)));
    const lines = doc.querySelectorAll("#etf .etf-classes tbody tr");
    if (lines.length !== classes.length) errors.push(new Error("etf drew " + lines.length + " classes; the answer has " + classes.length));
    const links = Array.prototype.map.call(doc.querySelectorAll("#etf .etf-classes tbody a"), (a) => a.getAttribute("href"));
    const want = [];
    classes.forEach((c) => { want.push(c.total.link); if (c.net) want.push(c.net.link); });
    if (JSON.stringify(links) !== JSON.stringify(want)) errors.push(new Error("etf links are not the answer's, in its order"));
    const opens = Array.prototype.filter.call(doc.querySelectorAll("#etf .etf-classes tbody a"), (a) => a.target !== "_blank" || a.rel !== "noopener");
    if (opens.length) errors.push(new Error("an etf link does not open in a new tab"));
    Array.prototype.forEach.call(lines, (tr, i) => {
      const c = classes[i], text = tr.textContent;
      if (!!tr.querySelector(".etf-tag") !== c.etf) errors.push(new Error("etf tag is not the answer's for " + c.class_contract_id));
      [c.class_name, c.filing.accession, c.filing.form].forEach((part) => {
        if (text.indexOf(part) === -1) errors.push(new Error("etf row lacks " + JSON.stringify(part)));
      });
      const cells = tr.querySelectorAll("td");
      if (cells[2].textContent.indexOf(c.total.printed) !== 0) errors.push(new Error("etf total is not the figure printed: " + cells[2].textContent + " / " + c.total.printed));
      if (c.net ? cells[3].textContent.indexOf(c.net.printed) !== 0 : cells[3].textContent !== "none printed") errors.push(new Error("etf net cell wrong for " + c.class_contract_id + ": " + cells[3].textContent));
      if ((c.ticker || "no ticker on file") !== cells[1].textContent) errors.push(new Error("etf ticker is not the answer's: " + cells[1].textContent));
      const note = tr.querySelector(".fee-src .fee-note");
      if ((note ? note.textContent : null) !== c.note) errors.push(new Error("etf note is not the answer's for " + c.class_contract_id));
    });
    const firstOfCard = Array.prototype.map.call(doc.querySelectorAll("#etf .fund-card"), (card) => !!card.querySelector("tbody tr").querySelector(".etf-tag"));
    if (firstOfCard.indexOf(false) !== -1) errors.push(new Error("a card does not start with the ETF class"));
    if (status !== "Showing " + answer.funds.length + " of " + answer.total + " funds. Check each against the SEC filing.") errors.push(new Error("etf status: " + status));
    const onFile = doc.getElementById("etfOnFile").textContent;
    if (onFile.indexOf(answer.all_funds + " funds on file with " + answer.all_classes + " share classes, " + answer.all_etf_classes + " of them ETF classes") !== 0) errors.push(new Error("etf count on file: " + onFile));
    if (doc.getElementById("etfNote").textContent !== answer.about.note) errors.push(new Error("etf note is not the answer's"));
    if (/cheap|saving|lower than|higher than/i.test(doc.getElementById("etf").textContent)) errors.push(new Error("etf ranks or compares"));
  }
  if (tab.name === "coverage") {
    const answer = JSON.parse(COVERAGE_ANSWER), lib = answer.library, doc = window.document;
    const cells = (card) => Array.prototype.map.call(card.querySelectorAll("tbody tr"), (tr) =>
      Array.prototype.map.call(tr.children, (td) => td.textContent));
    const cards = {};
    Array.prototype.forEach.call(doc.querySelectorAll("#coverage article"), (c) => { cards[c.querySelector("h2").textContent] = c; });
    const n = (v) => (v == null ? "—" : Number(v).toLocaleString("en-US"));
    const want = {
      "What this site shows": answer.shown.map((s) => [s.label, n(s.count), n(s.current)]),
      "Filings by year": lib.by_year.map((r) => [String(r.year), n(r.filings)]),
      "Filings by form type": lib.by_form_type.map((r) => [r.form_type, n(r.filings)]),
    };
    Object.keys(want).forEach((title) => {
      if (!cards[title]) errors.push(new Error("coverage has no card " + title));
      else if (JSON.stringify(cells(cards[title])) !== JSON.stringify(want[title])) errors.push(new Error("coverage card " + title + " is not the answer's rows"));
    });
    const top = cards["What the library holds"] ? cards["What the library holds"].textContent : "";
    [lib.counted_at_utc, n(lib.filings) + " filings", lib.first_filing + " to " + lib.newest_filing, n(lib.trusts) + " trusts", n(lib.funds) + " funds"]
      .forEach((piece) => { if (top.indexOf(piece) < 0) errors.push(new Error("coverage top card lacks: " + piece)); });
    if (/share classes/.test(top) !== (lib.share_classes != null)) errors.push(new Error("coverage shows a number the answer does not give"));
    if (doc.getElementById("status").textContent !== answer.note) errors.push(new Error("coverage note is not the answer's"));
  }
  if (tab.name === "names") {
    const answer = JSON.parse(NAMES_ANSWER);
    if (hits !== answer.rows.length) errors.push(new Error("names drew " + hits + " rows; the answer has " + answer.rows.length));
    const title = (window.document.querySelector("#names .card-title") || { textContent: "" }).textContent;
    if (title !== "Showing " + answer.rows.length + " of " + answer.total + " rows") errors.push(new Error("names heading: " + title));
    const quotes = Array.prototype.map.call(window.document.querySelectorAll("#names td.policy .policy-text"), (n) => n.textContent);
    if (JSON.stringify(quotes) !== JSON.stringify(answer.rows.map((r) => r.quote))) errors.push(new Error("names quotes are not the answer's, in its order"));
    const links = Array.prototype.map.call(window.document.querySelectorAll("#names td.edgar a"), (a) => a.getAttribute("href"));
    if (JSON.stringify(links) !== JSON.stringify(answer.rows.map((r) => r.link))) errors.push(new Error("names links are not the answer's"));
    const options = Array.prototype.map.call(window.document.querySelectorAll("#namesFilter-label option"), (o) => o.value).filter(Boolean);
    if (JSON.stringify(options) !== JSON.stringify(answer.menus.labels.map((m) => m.id))) errors.push(new Error("names label menu is not the answer's"));
    if (!/Every policy sentence was checked word for word/.test(window.document.getElementById("names-meta").textContent)) errors.push(new Error("names card lacks its checks line"));
  }
  if (tab.name === "fees") {
    // The tab draws the answer and nothing else: every row, in the answer's order, with the answer's figures' links.
    const answer = JSON.parse(FEES_ANSWER);
    const doc = window.document;
    const lines = doc.querySelectorAll("#fees .fee-table tbody tr");
    if (lines.length !== answer.rows.length) errors.push(new Error("fees drew " + lines.length + " rows; the answer has " + answer.rows.length));
    const links = Array.prototype.map.call(doc.querySelectorAll("#fees .fee-table tbody a"), (a) => a.getAttribute("href"));
    const want = [];
    answer.rows.forEach((r) => { want.push(r.old_filing.link, r.new_filing.link); });
    if (JSON.stringify(links) !== JSON.stringify(want)) errors.push(new Error("fees links are not the answer's, in its order"));
    const opens = Array.prototype.filter.call(doc.querySelectorAll("#fees .fee-table tbody a"), (a) => a.target !== "_blank" || a.rel !== "noopener");
    if (opens.length) errors.push(new Error("a fees link does not open in a new tab"));
    const cards = [];
    answer.rows.forEach((r) => { const k = r.series_id + "|" + r.new_filing.accession; if (cards[cards.length - 1] !== k) cards.push(k); });
    if (hits !== cards.length) errors.push(new Error("fees drew " + hits + " cards; the answer changes fund or filing " + cards.length + " times"));
    const names = Array.prototype.map.call(doc.querySelectorAll("#fees .fund-card h2"), (n) => n.textContent);
    if (names[0] !== answer.rows[0].fund_name) errors.push(new Error("fees first card is not the answer's first fund: " + names[0]));
    const first = lines[0].textContent, r0 = answer.rows[0];
    [r0.class_name, r0.field_label, r0.old_filing.value.toFixed(2) + "%", r0.new_filing.value.toFixed(2) + "%"].forEach((part) => {
      if (first.indexOf(part) === -1) errors.push(new Error("fees first row lacks " + JSON.stringify(part) + ": " + first));
    });
    const tickers = Array.prototype.map.call(doc.querySelectorAll("#fees .fee-table .ticker"), (n) => n.textContent);
    if (JSON.stringify(tickers) !== JSON.stringify(answer.rows.filter((r) => r.ticker).map((r) => r.ticker))) errors.push(new Error("fees tickers are not the answer's"));
    if (status !== "Showing " + answer.rows.length + " of " + answer.total + " changes that fit. Check each against the SEC filing.") errors.push(new Error("fees status: " + status));
    const onFile = doc.getElementById("feeOnFile").textContent;
    if (onFile.indexOf(answer.all_rows.toLocaleString() + " fee changes on file") !== 0) errors.push(new Error("fees count on file: " + onFile));
    if (doc.getElementById("feeNote").textContent !== answer.about.note) errors.push(new Error("fees note is not the answer's"));
    const fields = Array.prototype.map.call(doc.querySelectorAll("#feeField option"), (o) => o.value).filter(Boolean);
    if (JSON.stringify(fields) !== JSON.stringify(answer.menus.fields.map((m) => m.id))) errors.push(new Error("fees fee-line menu is not the answer's"));
    const ways = Array.prototype.map.call(doc.querySelectorAll("#feeDirection option"), (o) => o.value).filter(Boolean);
    if (JSON.stringify(ways) !== JSON.stringify(answer.menus.directions.map((m) => m.id))) errors.push(new Error("fees direction menu is not the answer's"));
  }
  if (errors.length) {
    const msg = errors.map((e) => (e && e.stack) || String(e)).join("\n");
    throw new Error(tab.name + " failed:\n" + msg);
  }
  return hits;
}

(async () => {
  let failed = 0;
  for (const tab of TABS) {
    try {
      const n = await runTab(tab);
      console.log("PASS", tab.name, n, "nodes");
    } catch (err) {
      failed += 1;
      console.error("FAIL", tab.name, err && err.message ? err.message : err);
    }
  }
  if (failed) process.exit(1);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
