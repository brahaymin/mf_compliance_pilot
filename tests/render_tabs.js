"use strict";
const fs = require("fs");
const path = require("path");
const { JSDOM, VirtualConsole } = require("jsdom");

const ROOT = path.resolve(__dirname, "..");

const TABS = [
  { name: "fees", html: "fees.html", script: "fees.js", pre: ["loadmap_api.js"], selector: "#fees .fund-card", at: "?q=Class%20C" },
  { name: "etf", html: "etf.html", script: "etf.js", selector: "#etf .fund-card" },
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

// The Coverage tab asks the API's "coverage" contract; a locked answer of it stands in the same way.
const COVERAGE_ANSWER = fs.readFileSync(path.join(__dirname, "fixtures", "coverage_contract_answer.json"), "utf8");

function localFetch(url) {
  const raw = String(url);
  if (/\/api\/v1\/coverage(\?|$)/.test(raw)) {
    return Promise.resolve({ ok: true, status: 200, json: async () => JSON.parse(COVERAGE_ANSWER), text: async () => COVERAGE_ANSWER });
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
    const totals = window.document.querySelectorAll(".fee-total");
    if (totals.length !== 289) {
      errors.push(new Error("etf expected 289 fee totals, got " + totals.length));
    }
    let waiverExample = false;
    window.document.querySelectorAll("#etf .etf-classes tbody tr").forEach(function (tr) {
      if (tr.querySelector(".fee-total") && tr.querySelector(".fee-net") && tr.querySelector(".fee-waiver")) {
        waiverExample = true;
      }
    });
    if (!waiverExample) errors.push(new Error("etf missing a waiver example with Total, Net, and waiver amount"));
    const reasons = window.document.querySelectorAll(".fee-reason");
    if (reasons.length !== 6) {
      errors.push(new Error("etf expected 6 blank reasons, got " + reasons.length));
    }
    const reasonText = Array.prototype.map.call(reasons, function (n) { return (n.textContent || "").trim(); });
    ["not yet effective, no final prospectus", "older class, no usable fee table in filings"].forEach(function (r) {
      if (reasonText.indexOf(r) < 0) errors.push(new Error("etf missing blank reason: " + r));
    });
    window.document.querySelectorAll("td.blank").forEach(function (td) {
      if (/\d+(?:\.\d+)?\s*%/.test(td.textContent || "")) {
        errors.push(new Error("etf blank reason cell contains a fee number"));
      }
    });
    const disclosure = window.document.body.textContent || "";
    if (!/Read the full filing/i.test(disclosure)) {
      errors.push(new Error("etf missing read-the-full-filing disclosure"));
    }
    const filter = window.document.getElementById("etf-status");
    if (!filter || filter.value !== "active") {
      errors.push(new Error("etf Active filter is not the default"));
    }
    const shown = Array.prototype.filter.call(window.document.querySelectorAll("#etf .fund-card"), function (c) {
      return !c.hidden;
    });
    const closedShown = shown.filter(function (c) { return c.dataset.status === "closed"; });
    if (closedShown.length !== 0) {
      errors.push(new Error("etf default view shows closed series"));
    }
    if (shown.length !== 93) {
      errors.push(new Error("etf default Active view expected 93 series, got " + shown.length));
    }
    const totalLines = window.document.querySelectorAll(".fee-total-line");
    if (totalLines.length !== 289) {
      errors.push(new Error("etf expected 289 exact total lines, got " + totalLines.length));
    }
    let waiverLines = false;
    window.document.querySelectorAll("#etf .etf-classes tbody tr").forEach(function (tr) {
      if (tr.querySelector(".fee-waiver") && tr.querySelector(".fee-total-line") && tr.querySelector(".fee-net-line")) {
        waiverLines = true;
      }
    });
    if (!waiverLines) errors.push(new Error("etf waiver row missing both exact filing lines"));
    const notes = window.document.querySelectorAll(".fee-note");
    const noteText = Array.prototype.map.call(notes, function (n) { return (n.textContent || "").trim(); });
    const noWaiver = noteText.filter(function (s) { return s === "no waiver in filing"; }).length;
    if (noWaiver !== 233) {
      errors.push(new Error("etf expected 233 'no waiver in filing' notes, got " + noWaiver));
    }
    function rowByTicker(ticker) {
      return Array.prototype.find.call(window.document.querySelectorAll("#etf .etf-classes tbody tr"), function (tr) {
        const td = tr.querySelectorAll("td")[1];
        const t = ((td && td.textContent) || "").trim();
        return t === ticker || t.indexOf(ticker + " ") === 0;
      });
    }
    function assertFeeRow(ticker, total, net, wantsWaiver) {
      const tr = rowByTicker(ticker);
      if (!tr) { errors.push(new Error("etf missing row for " + ticker)); return; }
      const tot = tr.querySelector(".fee-total");
      const n = tr.querySelector(".fee-net");
      const w = tr.querySelector(".fee-waiver");
      const line = tr.querySelector(".fee-total-line");
      const a = tr.querySelector("a.fee-filing");
      if (!tot || (tot.textContent || "").trim() !== total) errors.push(new Error(ticker + " total: " + JSON.stringify(tot && tot.textContent)));
      if (!n || (n.textContent || "").trim() !== net) errors.push(new Error(ticker + " net: " + JSON.stringify(n && n.textContent)));
      if (wantsWaiver) {
        if (!w) errors.push(new Error(ticker + " missing waiver amount"));
      } else if (w) {
        errors.push(new Error(ticker + " unexpected waiver amount"));
      }
      if (!line || !(line.textContent || "").trim()) errors.push(new Error(ticker + " missing exact filing line"));
      const href = a && a.getAttribute("href") || "";
      const pending = (tr.textContent || "").indexOf("exact-spot link pending verified landing check") >= 0;
      if (pending) {
        if (href.indexOf("#:~:text=") >= 0) errors.push(new Error(ticker + " has an unverified fragment link"));
        if (!tr.querySelector("a.index-link")) errors.push(new Error(ticker + " missing EDGAR index link"));
        if (!tr.querySelector(".currency-note")) errors.push(new Error(ticker + " missing currency note"));
        if (!tr.querySelector(".fee-date")) errors.push(new Error(ticker + " missing filing date"));
      } else if (href.indexOf("#:~:text=") < 0) {
        errors.push(new Error(ticker + " missing class-specific highlight link"));
      }
    }
    assertFeeRow("FLTMX", "0.39%", "0.37%", true);
    assertFeeRow("FSHBX", "0.30%", "0.30%", false);
    assertFeeRow("FRIFX", "0.65%", "0.65%", false);
    assertFeeRow("NUDG", "0.75%", "0.61%", true);
    // Dimensional pro forma (reorganization) and cap labels; a cap is never rendered as an exact Net.
    const dfeox = rowByTicker("DFEOX");
    if (!dfeox || !dfeox.querySelector(".fee-pending") || dfeox.querySelector(".fee-label"))
      errors.push(new Error("etf DFEOX should show February figures with a pending note"));
    const dfsv = rowByTicker("DFSV");
    const dl = dfsv && dfsv.querySelector(".fee-label");
    if (!dl || dl.textContent.trim() !== "net capped at 0.27% from 1 Nov 2026" || dfsv.querySelector(".fee-net"))
      errors.push(new Error("etf DFSV cap label wrong or rendered as exact Net"));
    [["DCOR","0.14%"],["DFAC","0.17%"]].forEach(function (pair) {
      const tr = rowByTicker(pair[0]);
      const lab = tr && tr.querySelector(".fee-label");
      if (!lab || lab.textContent.trim() !== "net capped at " + pair[1] + " from 1 Nov 2026" || tr.querySelector(".fee-net") || tr.querySelector(".fee-pending"))
        errors.push(new Error("etf " + pair[0] + " cap row wrong"));
    });
    let proForma = 0, capLabels = 0, capAsNet = 0;
    window.document.querySelectorAll("#etf .etf-classes tbody tr").forEach(function (tr) {
      const labs = Array.prototype.map.call(tr.querySelectorAll(".fee-label"), function (n) { return (n.textContent || "").trim(); });
      labs.forEach(function (s) {
        if (s === "pro forma (reorganization)") proForma++;
        if (/^net capped at \d+(?:\.\d+)?% from 1 Nov 2026$/.test(s)) capLabels++;
      });
      const net = tr.querySelector(".fee-net");
      const lab = tr.querySelector(".fee-label");
      if (net && lab && /^net capped at /.test((lab.textContent || "").trim())) {
        const ntxt = (net.textContent || "").trim();
        const m = (lab.textContent || "").match(/net capped at ([\d.]+)%/);
        if (m && ntxt === m[1] + "%") capAsNet++;
      }
    });
    if (proForma !== 0) errors.push(new Error("etf expected no pro forma labels, got " + proForma));
    // Count the existing Dimensional pending wording exactly (8). Extra currency
    // labels, if a later publish go adds them, may use other text and must not
    // break this check. The 7 cap labels stay an exact count of that wording.
    const DIMENSIONAL_PENDING = "Fee update pending: a later filing may change this fee; not yet tied to this share class by ID or ticker.";
    let dimensionalPend = 0;
    window.document.querySelectorAll(".fee-pending").forEach(function (n) {
      if ((n.textContent || "").trim() === DIMENSIONAL_PENDING) dimensionalPend++;
    });
    if (dimensionalPend !== 8) errors.push(new Error("etf expected 8 Dimensional fee-pending notes, got " + dimensionalPend));
    if (capLabels !== 7) errors.push(new Error("etf expected 7 cap labels, got " + capLabels));
    if (capAsNet) errors.push(new Error("etf rendered a cap as an exact Net"));
    const frifx = rowByTicker("FRIFX");
    const frifxHref = frifx && frifx.querySelector("a.fee-filing") && frifx.querySelector("a.fee-filing").getAttribute("href") || "";
    if (frifxHref.indexOf("000075451026000241") < 0) {
      errors.push(new Error("FRIFX href is not the stored fallback filing: " + JSON.stringify(frifxHref)));
    }
    let blankOk = 0;
    window.document.querySelectorAll("#etf .fund-card").forEach(function (card) {
      const q = card.dataset.q || "";
      if (q.indexOf("s000006325") < 0 && q.indexOf("s000006335") < 0) return;
      card.querySelectorAll(".etf-classes tbody tr").forEach(function (tr) {
        if (!tr.querySelector(".etf-tag")) return;
        const reason = tr.querySelector(".fee-reason");
        const txt = (reason && reason.textContent || "").trim();
        if (txt !== "not yet effective, no final prospectus") {
          errors.push(new Error("TCW ETF class missing not-yet-effective reason: " + JSON.stringify(txt)));
          return;
        }
        if (tr.querySelector(".fee-total") || tr.querySelector("a.fee-filing") || /\d+(?:\.\d+)?\s*%/.test(tr.textContent || "")) {
          errors.push(new Error("TCW ETF blank row has a fee number or link"));
          return;
        }
        blankOk += 1;
      });
    });
    if (blankOk !== 2) errors.push(new Error("etf expected 2 TCW not-yet-effective blank ETF rows, got " + blankOk));
    const metaText = (window.document.getElementById("etf-meta") && window.document.getElementById("etf-meta").textContent) || "";
    if (metaText.indexOf("288 of 297") < 0 || metaText.indexOf("labeled net cap") < 0) {
      errors.push(new Error("etf meta missing active fee counts: " + JSON.stringify(metaText.slice(0, 400))));
    }
    // Sisters in one fee table may share a highlight; different exact lines must not.
    const fragLines = {};
    window.document.querySelectorAll("#etf a.fee-filing").forEach(function (a) {
      const href = a.getAttribute("href") || "";
      const m = href.match(/(\d{18})\/[^#]+(?:#:~:text=.+)$/);
      if (!m) return;
      const key = m[1] + " " + href.split("#")[1];
      const lineEl = a.closest("tr") && a.closest("tr").querySelector(".fee-total-line");
      // Sisters share the highlight; each shows only its own figure under the same filing label.
      const line = (lineEl && lineEl.textContent || "").trim().replace(/\s*[\d.]+%$/, "");
      (fragLines[key] || (fragLines[key] = [])).push(line);
    });
    Object.keys(fragLines).forEach(function (key) {
      if (new Set(fragLines[key]).size !== 1) {
        errors.push(new Error("etf shared fragment has different filing lines: " + key));
      }
    });
    // Source lines show only the class's own figure (one % figure per line).
    window.document.querySelectorAll("#etf .fee-line").forEach(function (n) {
      const figs = n.textContent.match(/\d+(?:\.\d+)?%/g) || [];
      if (figs.length !== 1) errors.push(new Error("etf source line is not a single figure: " + n.textContent));
    });
    // Every card's prospectus link is a filing its fees were read from (one source of truth).
    let linkChecked = 0, mixedNotes = 0;
    window.document.querySelectorAll("#etf .fund-card").forEach(function (card) {
      const feeAccs = new Set();
      card.querySelectorAll("a.fee-filing").forEach(function (a) {
        const m = (a.getAttribute("href") || "").match(/\/(\d{18})\//);
        if (m) feeAccs.add(m[1]);
      });
      const pl = card.querySelector("p.filing a");
      const note = card.querySelector(".filing-note");
      if (note) mixedNotes++;
      if (!feeAccs.size) return;
      const m = pl && (pl.getAttribute("href") || "").match(/\/(\d{18})\//);
      if (!m || !feeAccs.has(m[1])) errors.push(new Error("etf prospectus link is not a fee-source accession: " + card.querySelector("h2").textContent));
      if (!!note !== (feeAccs.size > 1)) errors.push(new Error("etf mixed-filing note mismatch: " + card.querySelector("h2").textContent));
      linkChecked++;
    });
    if (linkChecked !== 94 || mixedNotes !== 81) errors.push(new Error("etf expected 94 linked cards / 81 mixed notes, got " + linkChecked + "/" + mixedNotes));
    // Every displayed filing date equals the v1 DB filings.filing_date for the linked accession.
    const dbDates = JSON.parse(fs.readFileSync(path.join(ROOT, "tests", "fixtures", "etf_filing_dates_db.json"), "utf8"));
    let dateChecked = 0;
    function accOf(a) { const m = (a.getAttribute("href") || "").match(/\/(\d{18})\//); return m && (m[1].slice(0, 10) + "-" + m[1].slice(10, 12) + "-" + m[1].slice(12)); }
    window.document.querySelectorAll("#etf .fund-card").forEach(function (card) {
      const pl = card.querySelector("p.filing a");
      if (pl) {
        const m = card.querySelector("p.filing").textContent.match(/filed (\d{4}-\d{2}-\d{2})/);
        if (!m || m[1] !== dbDates[accOf(pl)]) errors.push(new Error("etf card date != DB date: " + card.querySelector("h2").textContent));
        dateChecked++;
      }
      card.querySelectorAll("td.fee-src").forEach(function (td) {
        const a = td.querySelector("a.fee-filing"), dEl = td.querySelector(".fee-date");
        if (!a) return;
        if (!dEl || dEl.textContent.trim() !== "filed " + dbDates[accOf(a)]) errors.push(new Error("etf fee source date != DB date: " + td.textContent));
        dateChecked++;
      });
    });
    if (dateChecked !== 94 + 296) errors.push(new Error("etf expected 390 displayed dates checked, got " + dateChecked));
    // The four Vanguard cards now link their newest stored fee filing, all dated 2026: Growth 2026-02-02 (497 supplement),
    // Mega Cap Index and Value 2026-06-30 (497), Small-Cap Value 2026-04-28 (485BPOS). No older-year label remains.
    const newer = { "Vanguard Mega Cap 300 Growth Index Fund": ["497", "2026-02-02"], "Vanguard Mega Cap 300 Index Fund": ["497", "2026-06-30"],
      "Vanguard Mega Cap 300 Value Index Fund": ["497", "2026-06-30"], "Vanguard Small-Cap Value Index Fund": ["485BPOS", "2026-04-28"] };
    let newerSeen = 0;
    window.document.querySelectorAll("#etf .fund-card").forEach(function (card) {
      const name = card.querySelector("h2").textContent.replace(/\s+(Active|Closed.*)$/, "").trim();
      if (card.querySelector(".filing-stale")) errors.push(new Error("etf older-year label still shown: " + name));
      if (newer[name]) {
        newerSeen++;
        const t = card.querySelector("p.filing").textContent;
        if (t.indexOf(newer[name][0] + " ") < 0 || t.indexOf("filed " + newer[name][1]) < 0)
          errors.push(new Error("etf newer Vanguard filing wrong: " + name + " " + t));
        if (newer[name][0] === "497") card.querySelectorAll("td.fee-src").forEach(function (td) {
          if (td.textContent.indexOf("filed " + newer[name][1]) < 0) errors.push(new Error("etf Mega Cap fee source date wrong: " + name));
        });
        if (newer[name][0] === "497" && card.querySelector(".fee-total").textContent !== "0.05%") errors.push(new Error("etf Mega Cap total not 0.05%: " + name));
      }
    });
    if (newerSeen !== 4) errors.push(new Error("etf expected 4 newer Vanguard cards, got " + newerSeen));
    // Six further Vanguard ETF classes restaged from their newest stored fee filing. EDV joins its
    // sisters on the 2026-06-30 497 (card prospectus already that filing). The other five keep a
    // mixed-filing card (sisters already on Apr 28 497Ks) and link their own Apr 28 497K.
    const v6 = { EDV: ["0.05%", "497", "2026-06-30"], VUG: ["0.03%", "497K", "2026-04-28"],
      VV: ["0.03%", "497K", "2026-04-28"], VOT: ["0.05%", "497K", "2026-04-28"],
      VOE: ["0.05%", "497K", "2026-04-28"], VTV: ["0.03%", "497K", "2026-04-28"] };
    Object.keys(v6).forEach(function (tk) {
      const tr = rowByTicker(tk);
      if (!tr) { errors.push(new Error("etf missing restaged row for " + tk)); return; }
      const tot = (tr.querySelector(".fee-total") && tr.querySelector(".fee-total").textContent || "").trim();
      if (tot !== v6[tk][0]) errors.push(new Error("etf " + tk + " total " + tot));
      const src = tr.querySelector("td.fee-src");
      const st = src ? src.textContent : "";
      if (!src || st.indexOf(v6[tk][1]) < 0 || st.indexOf("filed " + v6[tk][2]) < 0)
        errors.push(new Error("etf " + tk + " fee source wrong: " + st));
      const href = (tr.querySelector("a.fee-filing") && tr.querySelector("a.fee-filing").getAttribute("href")) || "";
      if (href.indexOf("#:~:text=") < 0) errors.push(new Error("etf " + tk + " missing text fragment"));
    });
    let fimuHref = null;
    const fimuRow = rowByTicker("FIMU");
    if (fimuRow && fimuRow.querySelector("a.fee-filing")) {
      fimuHref = fimuRow.querySelector("a.fee-filing").getAttribute("href") || "";
    }
    if (!fimuHref || fimuHref.indexOf("filing12344.htm") < 0 || fimuHref.indexOf("index.htm") >= 0) {
      errors.push(new Error("etf FIMU href is not the stored document: " + JSON.stringify(fimuHref)));
    }
    if (!fimuHref || fimuHref.indexOf("#:~:text=") < 0) {
      errors.push(new Error("etf FIMU href missing text fragment"));
    }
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
