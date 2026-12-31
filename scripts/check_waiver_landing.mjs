#!/usr/bin/env node
/**
 * Real-browser landing check for the waiver sample's links.
 *
 * Serves the saved filing documents at their EDGAR paths (/Archives/edgar/data/<cik>/<acc>/<doc>) from a local
 * server, opens each link's #:~:text= fragment in headless Chromium, and checks that the k-th occurrence of the
 * fragment's start term (the occurrence the builder intended) is on screen after Chrome scrolls to the fragment,
 * and that the visible text from there on begins with the passage itself.
 *
 * What decides (since 31 Dec 2026) is the browser's own highlight. Chrome paints the text a link matched; the check
 * turns that paint a colour no filing uses and looks at the screen: the passage's first and last words must be
 * painted, the words just before and just after it must not be, and its first line must be on screen as the page
 * opens. That is the reader's own experience, so a link Chrome cannot match, or one that opens on an earlier
 * look-alike sentence, can never count as landed, wherever the passage sits on the page. Where a filing prints the
 * passage more than once, the painted copy must also be the one the builder's start-term number points at.
 * The older position-based ways (the start term's number; the passage sitting where Chrome scrolls to, byPassage)
 * are still measured and reported, and decide only if this browser turns out not to paint a highlight at all
 * (a self-test at the start says so; the output's "decided_by" names what was used).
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
  if (req.url.split("#")[0] === "/__selftest") { res.writeHead(200, { "content-type": "text/html" }); return res.end(SELFTEST); }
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
// ---------------------------------------------------------------- the browser's own highlight
const PAINT = "::target-text{background-color:#ff00ff !important;color:#000 !important}";
function decodePng(buf) {          // 8-bit RGB or RGBA, not interlaced: what a Chromium screenshot is
  let p = 8, w = 0, h = 0, type = 0; const parts = [];
  while (p < buf.length) {
    const len = buf.readUInt32BE(p), name = buf.toString("latin1", p + 4, p + 8), d = buf.subarray(p + 8, p + 8 + len);
    if (name === "IHDR") { w = d.readUInt32BE(0); h = d.readUInt32BE(4); type = d[9]; if (d[8] !== 8 || (type !== 2 && type !== 6) || d[12]) throw new Error("unexpected PNG"); }
    else if (name === "IDAT") parts.push(d);
    p += 12 + len;
  }
  const ch = type === 6 ? 4 : 3, raw = zlib.inflateSync(Buffer.concat(parts)), row = w * ch, px = Buffer.alloc(h * row);
  for (let y = 0; y < h; y++) {
    const f = raw[y * (row + 1)], a = y * (row + 1) + 1, o = y * row;
    for (let x = 0; x < row; x++) {
      const left = x >= ch ? px[o + x - ch] : 0, up = y ? px[o + x - row] : 0, ul = y && x >= ch ? px[o + x - row - ch] : 0;
      let v = raw[a + x];
      if (f === 1) v += left; else if (f === 2) v += up; else if (f === 3) v += (left + up) >> 1;
      else if (f === 4) { const q = left + up - ul, pa = Math.abs(q - left), pb = Math.abs(q - up), pc = Math.abs(q - ul); v += pa <= pb && pa <= pc ? left : pb <= pc ? up : ul; }
      px[o + x] = v & 255;
    }
  }
  return { w, h, ch, px };
}
function painted(img, r) {         // "painted" | "plain" | "unclear": is the background behind these letters the highlight's colour?
  // Read the middle third of the box's height (on tightly set lines the paint of the line above or below laps over
  // its edge) and leave a pixel off each side (the paint's own edge falls part-way across a pixel). The letters
  // are black on a painted line, so dark pixels say nothing; of the rest, count the highlight's colour (and its
  // blends with black at the letters' edges) against the light pixels of an unpainted background.
  const x0 = Math.max(0, Math.ceil(r.x) + 1), x1 = Math.min(img.w, Math.floor(r.x + r.w) - 1);
  const y0 = Math.max(0, Math.ceil(r.y + r.h / 3)), y1 = Math.min(img.h, Math.floor(r.y + r.h * 2 / 3));
  if (x1 - x0 < 2 || y1 - y0 < 2) return "unclear";
  let hit = 0, light = 0;
  for (let y = y0; y < y1; y++) for (let x = x0; x < x1; x++) {
    const k = (y * img.w + x) * img.ch, R = img.px[k], G = img.px[k + 1], B = img.px[k + 2];
    if (G < 100 && R > 100 && B > 100 && Math.abs(R - B) < 40) hit++; else if (G >= 150) light++;
  }
  if (hit + light < 4) return "unclear";
  const share = hit / (hit + light);
  return share >= 0.6 ? "painted" : share <= 0.1 ? "plain" : "unclear";
}
// Where the passage's edges are on the page: for each copy of the passage in the visible text (compared without
// spaces), boxes round its first three characters, the three before it, its last three and the three after.
const EDGES = ({ passage, want }) => {
  const GAP = /[\s\u00ad\u200b-\u200d\u2060\ufeff]/;
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const nodes = [], pos = []; let T = "", node; const seen = new Map();
  while ((node = walker.nextNode())) {
    const el = node.parentElement; if (!el) continue;
    let vis = seen.get(el); if (vis === undefined) { vis = el.checkVisibility ? el.checkVisibility() : true; seen.set(el, vis); }
    if (!vis) continue;
    // compared without spaces of any kind (an em space between a page's footer words, a no-break space, ...)
    for (let i = 0; i < node.data.length; i++) { if (GAP.test(node.data[i])) continue; T += node.data[i].toLowerCase(); nodes.push(node); pos.push(i); }
  }
  const P = passage.replace(new RegExp(GAP.source, "g"), "").toLowerCase();
  if (P.length < 6) return { copies: 0 };
  const box = (a, b) => {
    if (a < 0 || b > nodes.length || a >= b) return null;
    const g = document.createRange(); g.setStart(nodes[a], pos[a]); g.setEnd(nodes[b - 1], pos[b - 1] + 1);
    const r = [...g.getClientRects()].find((q) => q.width > 0 && q.height > 0);
    return r ? { x: r.left, y: r.top + window.scrollY, w: r.width, h: r.height } : null;      // y from the top of the page
  };
  // Every copy is counted; the first six are looked at, and so is the copy the link was built for when the page
  // prints the passage more often than that (a fee table's row label is printed once for every fund).
  const list = [];
  let copies = 0;
  for (let f = 0; ; ) {
    const i = T.indexOf(P, f); if (i < 0) break; f = i + 1;
    copies++;
    if (copies > 6 && copies !== want) continue;
    const e = i + P.length;
    // a piece of the passage that is on screen as the page opens (three characters, sampled down the passage): the
    // first line where the passage is one run of text, a later piece where it starts at the foot of one column
    // and Chrome shows the top of the next
    // (the samples reach the passage's last characters; up to three pieces are kept, because the first one may
    // be unreadable: a footnote's small raised number at the start of the passage)
    const shown = [], step = Math.max(3, Math.ceil(P.length / 400));
    for (let a = i, n = 0; a + 3 <= e && n < 400 && shown.length < 3; a += step, n++) {
      const b = box(a, a + 3);
      if (b && b.y >= window.scrollY && b.y + b.h <= window.scrollY + window.innerHeight && b.x >= 0 && b.x + b.w <= window.innerWidth &&
          !shown.some((o) => Math.abs(o.x - b.x) < 4 && Math.abs(o.y - b.y) < 2)) shown.push(b);
    }
    // three characters at each edge, and two more groups a little further from it: where one group cannot be read
    // (a full stop is too narrow; a list's square bullet is all ink), the next one is
    const groups = (from, step, lo, hi) => {
      const out = [];
      for (let n = 0, a = from; n < 12 && out.length < 3 && a >= lo && a + 3 <= hi; n++, a += step) {
        const g = box(a, a + 3);
        if (g && g.w >= 7 && !out.some((o) => Math.abs(o.x - g.x) < 4 && Math.abs(o.y - g.y) < 2)) { out.push(g); a += 2 * step; n += 2; }
      }
      if (!out.length) { const g = box(from, from + 3); if (g) out.push(g); }
      return out;
    };
    list.push({ n: copies, first: groups(i, 1, i, e), before: i >= 3 ? groups(i - 3, -1, 0, i) : [],
                last: groups(e - 3, -1, i, e), after: e + 3 <= nodes.length ? groups(e, 1, e, nodes.length) : [],
                text_before: i >= 3, text_after: e + 3 <= nodes.length, shown });
  }
  return { copies, list, scrollY: window.scrollY, H: window.innerHeight, W: window.innerWidth };
};
async function highlight(page, j, r) {
  const g = await page.evaluate(EDGES, { passage: j.passage, want: j.passage_copies ? j.passage_copy : 0 });
  if (!g.copies) return { landed: false, copies: 0, why: "the passage is not in the page's visible text" };
  await page.addStyleTag({ content: PAINT });
  let shotAt = null, img = null;
  const look = async (b) => {                    // is this box painted? (scrolls it into the window if it is not there)
    if (!b) return "none";
    if (b.x < 0 || b.x + b.w > g.W) return "unclear";
    let top = await page.evaluate(() => window.scrollY);
    if (b.y < top || b.y + b.h > top + g.H) { await page.evaluate((y) => window.scrollTo(0, y), Math.max(0, b.y - g.H / 2)); top = await page.evaluate(() => window.scrollY); }
    if (shotAt !== top) { img = decodePng(await page.screenshot()); shotAt = top; }
    return painted(img, { x: b.x, y: b.y - top, w: b.w, h: b.h });
  };
  const read = async (boxes) => {               // the first group at this edge that can be read
    for (const b of boxes) { const v = await look(b); if (v !== "unclear") return v; }
    return boxes.length ? "unclear" : "none";
  };
  const seen = [];
  for (const c of g.list) {
    // read first, before anything is scrolled: is a piece of this copy on screen as the page opened, and painted?
    const shown = await read(c.shown);
    const f0 = c.first[0];
    const firstLine = !!f0 && f0.y >= g.scrollY && f0.y + f0.h <= g.scrollY + g.H;
    seen.push({ c, n: c.n, shown, firstLine });
  }
  for (const s of seen) {
    const c = s.c;
    const m = { first: await read(c.first), before: c.text_before ? await read(c.before) : "none",
                last: await read(c.last), after: c.text_after ? await read(c.after) : "none" };
    Object.assign(s, m, { exact: m.first === "painted" && m.last === "painted" && (m.before === "plain" || m.before === "none") &&
                                 (m.after === "plain" || m.after === "none"),
                          top: c.first[0] ? Math.round(c.first[0].y - g.scrollY) : null });
    delete s.c;
  }
  const exact = seen.filter((c) => c.exact), k = exact.length === 1 ? exact[0].n : 0;
  let landed = false, why;
  if (exact.length !== 1) why = exact.length ? "more than one copy of the passage is painted exactly" : "the highlight is not exactly on the passage";
  else if (exact[0].shown !== "painted") why = "no painted part of the passage is on screen as the page opens";
  else if (g.copies > 1) {
    // which copy was meant: the builder's own count of the copies, when the job carries it; else the start term's number
    const meant = j.passage_copies ? (j.passage_copies === g.copies && j.passage_copy === k)
                                   : !!(r.found && r.inView && r.centred && r.passageFollows && Math.abs(r.top - exact[0].top) <= 3);
    if (meant) landed = true; else why = "the filing prints the passage more than once and the painted copy is not shown to be the one meant";
  } else landed = true;
  return { landed, copies: g.copies, ...(landed ? { starts_off_screen: !exact[0].firstLine } : { why }), edges: seen.slice(0, 3) };
}
const SELFTEST = "<html><head><meta charset='utf-8'></head><body>" + "<p>filler line</p>".repeat(80) +
  "<p>alpha beta gamma delta epsilon</p>" + "<p>filler line</p>".repeat(80) + "</body></html>";
async function highlightWorks() {                // does this browser paint the text a link matched, and can we see it?
  try {
    const p = await (await liveBrowser()).newPage({ viewport: { width: 1280, height: 900 } });
    try {
      const probe = async (frag) => { await p.goto("about:blank"); await p.goto(`${base}/__selftest${frag}`, { waitUntil: "load", timeout: 30000 }); await p.waitForTimeout(350);
        return highlight(p, { passage: "beta gamma delta" }, {}); };
      const yes = await probe("#:~:text=beta%20gamma%20delta"), early = await probe("#:~:text=alpha,delta"), none = await probe("#:~:text=nothing%20like%20this");
      return yes.landed === true && early.landed === false && none.landed === false;
    } finally { try { await p.close(); } catch {} }
  } catch { return false; }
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
      // A second way to know the same thing, for when the start term's number does not pick the passage out: the
      // builder counts a start term only where Chrome can match it (at word boundaries, inside one block), while
      // the count above is of plain text, so "as described in the" is also counted inside "has described in the"
      // and the numbers drift apart. This way does not count at all. It holds only when ALL of these do:
      //   - the passage itself, whole, is in the page's visible text exactly once (compared without spaces), and
      //     begins with the link's start term;
      //   - Chrome moved the page, and the passage's first line is on the very line Chrome scrolls its match to
      //     (the middle of the window, measured: within 3px), or as near to it as the end of the page allows.
      //     The top of the page is not accepted: a link Chrome did not match at all leaves the page there;
      //   - no other copy of the start term begins on that same line (Chrome's match could then be that one).
      const byPassage = () => {
        const sq = [], at = [];
        for (let k = 0; k < chars.length; k++) if (chars[k] !== " ") { sq.push(chars[k].toLowerCase()); at.push(k); }
        const T = sq.join(""), P = norm(passage).replace(/\s/g, ""), S = norm(start).replace(/\s/g, "");
        if (P.length < 40 || !S || !P.startsWith(S)) return { copies: null };
        const i = T.indexOf(P);
        if (i < 0) return { copies: 0 };
        if (T.indexOf(P, i + 1) >= 0) return { copies: 2 };
        const lineTop = (a, len) => {
          const g = document.createRange();
          g.setStart(...at2(at[a]));
          g.setEnd(...at2(Math.min(at[Math.min(a + len - 1, at.length - 1)] + 1, map.length - 1)));
          const r = g.getClientRects()[0] || g.getBoundingClientRect();
          return r.height > 0 ? r.top : null;
        };
        const H = window.innerHeight, top = lineTop(i, S.length);
        if (top === null) return { copies: 1, placed: false };
        const atEnd = window.scrollY + H >= document.documentElement.scrollHeight - 2;
        const placed = window.scrollY > 0 && (Math.abs(top - H / 2) <= 3 || (atEnd && top > H / 2 && top < H));
        let sameLine = 0;
        for (let f = 0, n = 0; placed && n < 5000; n++) {
          const a = T.indexOf(S, f);
          if (a < 0) break;
          f = a + 1;
          if (a === i) continue;
          const t = lineTop(a, S.length);
          if (t !== null && Math.abs(t - top) <= 3) sameLine++;
        }
        return { copies: 1, passage_top: Math.round(top), placed, same_line_rivals: sameLine, ok: placed && sameLine === 0 };
      };
      if (occ.length < ordinal) return { found: false, occurrences: occ.length, by_passage: byPassage() };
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
      const follows = after.startsWith(p.slice(0, Math.min(p.length, 400)));
      return { found: true, inView, centred, rivals_on_screen: rivals.length, top: Math.round(mine.top),
               scrollY: Math.round(window.scrollY), passageFollows: follows,
               ...(inView && centred && follows ? {} : { by_passage: byPassage() }) };
    }, { start: j.start, ordinal: j.ordinal, passage: j.passage });
  } catch (e) {
    r = { error: String(e.message || e) };
    // A crashed page or browser is not a verdict on the link: start a fresh page and try this link once more.
    if (!j.retried) { j.retried = true; jobs.push(j); n--; try { await page.close(); } catch {} page = await newPage(); continue; }
  }
  const byNumber = !!(r.found && r.inView && r.centred && r.passageFollows);
  const byPosition = byNumber || !!(r.by_passage && r.by_passage.ok);
  let hl = null;
  if (HIGHLIGHT && !r.error) { try { hl = await highlight(page, j, r); } catch (e) { hl = { error: String(e.message || e) }; } }
  const decided = hl && !hl.error ? "the browser's highlight" : "position on the page (no highlight check)";
  const landed = hl && !hl.error ? hl.landed : byPosition;
  out.push({ accession: j.accession, quote: j.quote, url: j.url, fragment: j.fragment, landed, decided_by: decided,
             by_position: byPosition, ...(hl ? { highlight: hl } : {}), ...r });
  if (n % 100 === 0) process.stderr.write(`${n}/${jobs.length}\n`);
}
try { await page.close(); } catch {}
}
const HIGHLIGHT = await highlightWorks();
if (!HIGHLIGHT) console.error("NOTE: this browser does not show a highlight the check can see; links are judged by position only.");
await Promise.all(Array.from({ length: WORKERS }, worker));
await browser.close();
server.closeAllConnections(); server.close();
const bad = out.filter((x) => !x.landed);
fs.writeFileSync(outPath, JSON.stringify({ checked: out.length, landed: out.length - bad.length, highlight_check: HIGHLIGHT, not_landed: bad,
  landed_links: out.filter((x) => x.landed).map((x) => ({ accession: x.accession, quote: x.quote, link: x.url + x.fragment })) }, null, 1));
console.log(`checked ${out.length}, landed ${out.length - bad.length}, not landed ${bad.length}`);
process.exit(bad.length ? 1 : 0);
