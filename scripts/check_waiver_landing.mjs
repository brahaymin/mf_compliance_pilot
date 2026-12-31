#!/usr/bin/env node
/**
 * Real-browser landing check for the waiver sample's links.
 *
 * Serves the saved filing documents at their EDGAR paths (/Archives/edgar/data/<cik>/<acc>/<doc>) from a local
 * server, opens each link's #:~:text= fragment in headless Chromium, and checks that the k-th occurrence of the
 * fragment's start term (the occurrence the builder intended) is on screen after Chrome scrolls to the fragment,
 * and that the visible text from there on begins with the passage itself.
 *
 *   node scripts/check_waiver_landing.mjs <report.json> <docs-dir> <out.json>
 */
import fs from "node:fs";
import http from "node:http";
import zlib from "node:zlib";
import path from "node:path";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
let playwright;
try { playwright = require("playwright"); } catch { playwright = require(path.join(process.env.NODE_PATH || "", "playwright")); }

const [reportPath, docsDir, outPath] = process.argv.slice(2);
const report = JSON.parse(fs.readFileSync(reportPath, "utf8"));
const jobs = report.browser_jobs;

const server = http.createServer((req, res) => {
  const m = req.url.split("#")[0].match(/^\/Archives\/edgar\/data\/\d+\/(\d{10})(\d{2})(\d{6})\/([^/?]+)$/);
  if (!m) { res.writeHead(404); return res.end(); }
  const acc = `${m[1]}-${m[2]}-${m[3]}`;
  const p = path.join(docsDir, acc, decodeURIComponent(m[4]) + ".gz");
  if (!fs.existsSync(p)) { res.writeHead(404); return res.end(); }
  res.writeHead(200, { "content-type": "text/html" });
  res.end(zlib.gunzipSync(fs.readFileSync(p)));
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const base = `http://127.0.0.1:${server.address().port}`;

// LANDING_CHANNEL names an installed browser to use instead of Playwright's own download ("msedge" on the PC:
// Edge is Chromium and handles text fragments the same way).
const LAUNCH = process.env.LANDING_CHANNEL ? { channel: process.env.LANDING_CHANNEL } : {};
let browser = await playwright.chromium.launch(LAUNCH);
let relaunching = null;
async function liveBrowser() {
  if (browser.isConnected()) return browser;
  if (!relaunching) relaunching = playwright.chromium.launch(LAUNCH).then((b) => { browser = b; relaunching = null; return b; });
  return relaunching;
}
const out = [];
let n = 0, next = 0;
const WORKERS = Number(process.env.LANDING_WORKERS || 3);
async function worker() {
async function newPage() {
  const p = await (await liveBrowser()).newPage({ viewport: { width: 1280, height: 900 } });
  // Only the filing's own HTML is served; images and other outside requests are dropped so pages load at once.
  await p.route("**/*", (route) => (route.request().url().startsWith(base) ? route.continue() : route.abort()));
  return p;
}
let page = await newPage();
while (next < jobs.length) {
  const j = jobs[next++];
  n++;
  const local = j.url.replace("https://www.sec.gov", base);
  let r;
  try {
    await page.goto("about:blank");
    const t0 = Date.now(); await page.goto(local + j.fragment, { waitUntil: "load", timeout: 60000 }); if (process.env.DBG) console.error("loaded", Date.now() - t0);
    await page.waitForTimeout(350);
    r = await page.evaluate(({ start, ordinal, passage }) => {
      const norm = (s) => s.replace(/[\u00a0\s]+/g, " ").toLowerCase();
      const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
      const chars = [], mapNode = [], mapOff = [], nodes = [];
      const seen = new Map();
      let node, lastSpace = true;
      while ((node = walker.nextNode())) {
        const el = node.parentElement;
        if (!el) continue;
        let vis = seen.get(el);
        if (vis === undefined) { vis = el.checkVisibility ? el.checkVisibility() : true; seen.set(el, vis); }
        if (!vis) continue;
        const ni = nodes.push(node) - 1;
        const d = node.data;
        for (let i = 0; i < d.length; i++) {
          const c = d.charCodeAt(i);
          const sp = c === 32 || c === 160 || (c >= 9 && c <= 13);
          if (sp) { if (lastSpace) continue; chars.push(" "); lastSpace = true; }
          else { chars.push(d[i]); lastSpace = false; }
          mapNode.push(ni); mapOff.push(i);
        }
        if (!lastSpace) { chars.push(" "); mapNode.push(ni); mapOff.push(d.length); lastSpace = true; }
      }
      const text = chars.join("").toLowerCase();
      const map = { length: mapNode.length };
      const at2 = (k) => [nodes[mapNode[k]], mapOff[k]];
      const want = norm(start).trim();
      const plen = norm(passage).trim().length;
      // Every occurrence of the start term, each with the rectangle of a passage-length range from it.
      // A footnote number printed tight against the first word sits in its own node (<sup>1</sup>Investments), and
      // this text has a space between nodes: look for the start term that way when it is not found as written.
      const tight = want.replace(/^(\d{1,3})(?=[a-z])/, "$1 ");
      const term = text.indexOf(want) < 0 && tight !== want ? tight : want;
      const occ = [];
      for (let from = 0; occ.length < 200; ) {
        const i = text.indexOf(term, from);
        if (i < 0) break;
        const range = document.createRange();
        range.setStart(...at2(i));
        range.setEnd(...at2(Math.min(i + plen, map.length - 1)));
        const r = range.getBoundingClientRect();
        occ.push({ i, top: r.top, bottom: r.bottom, h: r.height });
        from = i + 1;
      }
      if (occ.length < ordinal) return { found: false, occurrences: occ.length };
      const mine = occ[ordinal - 1];
      const H = window.innerHeight;
      const inView = mine.bottom > 0 && mine.top < H && mine.h > 0;
      // Chrome scrolls the matched passage to the middle of the window (or as near as the page allows):
      // the intended copy must be the one nearest the middle among those on screen.
      const dist = (o) => Math.abs((o.top + o.bottom) / 2 - H / 2);
      const rivals = occ.filter((o, k) => k !== ordinal - 1 && o.bottom > 0 && o.top < H && o.h > 0);
      const centred = rivals.every((o) => dist(o) > dist(mine));
      const p = norm(passage).trim().replace(/\s/g, "");
      const after = text.slice(mine.i, mine.i + passage.length * 2 + 200).replace(/\s/g, "");
      return { found: true, inView, centred, rivals_on_screen: rivals.length, top: Math.round(mine.top),
               scrollY: Math.round(window.scrollY),
               passageFollows: after.startsWith(p.slice(0, Math.min(p.length, 400))) };
    }, { start: j.start, ordinal: j.ordinal, passage: j.passage });
  } catch (e) {
    r = { error: String(e.message || e) };
    // A crashed page or browser is not a verdict on the link: start a fresh page and try this link once more.
    if (!j.retried) { j.retried = true; jobs.push(j); n--; try { await page.close(); } catch {} page = await newPage(); continue; }
  }
  const landed = !!(r.found && r.inView && r.centred && r.passageFollows);
  out.push({ accession: j.accession, quote: j.quote, url: j.url, fragment: j.fragment, landed, ...r });
  if (n % 100 === 0) process.stderr.write(`${n}/${jobs.length}\n`);
}
try { await page.close(); } catch {}
}
await Promise.all(Array.from({ length: WORKERS }, worker));
await browser.close();
server.closeAllConnections(); server.close();
const bad = out.filter((x) => !x.landed);
fs.writeFileSync(outPath, JSON.stringify({ checked: out.length, landed: out.length - bad.length, not_landed: bad,
  landed_links: out.filter((x) => x.landed).map((x) => ({ accession: x.accession, quote: x.quote, link: x.url + x.fragment })) }, null, 1));
console.log(`checked ${out.length}, landed ${out.length - bad.length}, not landed ${bad.length}`);
process.exit(bad.length ? 1 : 0);
