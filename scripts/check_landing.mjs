#!/usr/bin/env node
/**
 * Headless Chrome landing driver. Reads JSON-lines jobs on stdin, writes
 * one JSON result per job on stdout. Each job:
 *   { id, url, fragment, start, intendedOrdinal, intendedText }
 * A job with { cmd: "close" } shuts the browser down.
 *
 * Landing is not just "some start-term leaf is in view". The driver records
 * the selected or scrolled-to passage (window.getSelection, ::target-text /
 * CSS highlights when present, otherwise the in-view leaf nearest scrollY)
 * so the Python checker can require it to be the intended occurrence.
 */
import process from "node:process";
import readline from "node:readline";
import puppeteer from "puppeteer-core";

const CHROME = process.env.LANDING_CHROME || "/usr/bin/google-chrome-stable";
const WAIT_MS = Number(process.env.LANDING_WAIT_MS || 400);

const browser = await puppeteer.launch({
  executablePath: CHROME,
  headless: true,
  args: [
    "--headless=new",
    "--no-sandbox",
    "--disable-gpu",
    "--disable-dev-shm-usage",
    "--hide-scrollbars",
    "--disable-background-networking",
    "--disable-extensions",
    "--font-render-hinting=none",
  ],
});
const page = await browser.newPage();
page.setDefaultNavigationTimeout(90_000);
await page.setViewport({ width: 1280, height: 900 });

async function measure(url, fragment, start) {
  const full = url + fragment;
  const t0 = Date.now();
  let navError = null;
  try {
    await page.goto(full, { waitUntil: "domcontentloaded", timeout: 90_000 });
  } catch (err) {
    navError = String(err && err.message ? err.message : err);
  }
  await new Promise((r) => setTimeout(r, WAIT_MS));
  const info = await page.evaluate((needle) => {
    const scrollY = window.scrollY || document.documentElement.scrollTop || 0;
    const innerHeight = window.innerHeight || 0;
    const scrollHeight = Math.max(
      document.documentElement.scrollHeight || 0,
      document.body ? document.body.scrollHeight : 0,
    );
    const norm = (s) => (s || "").replace(/\s+/g, " ").trim().toLowerCase();
    const want = norm(needle);

    let selectedText = "";
    try {
      const sel = window.getSelection && window.getSelection();
      if (sel && sel.rangeCount) selectedText = sel.toString();
    } catch (e) {
      selectedText = "";
    }

    let highlights = null;
    let highlightText = "";
    try {
      if (CSS.highlights) {
        highlights = CSS.highlights.size;
        for (const highlight of CSS.highlights.values()) {
          if (!highlight || typeof highlight.values !== "function") continue;
          for (const range of highlight.values()) {
            try {
              const piece = range.toString ? range.toString() : "";
              if (piece) highlightText += (highlightText ? " " : "") + piece;
            } catch (e) {
              /* ignore a stale range */
            }
          }
        }
      }
    } catch (e) {
      highlights = null;
    }

    // ::target-text is not queryable; some Chromium builds still expose
    // the matching text through getSelection or CSS.highlights above.

    const candidates = [];
    if (want && document.body) {
      const sel = "td,th,p,div,li,h1,h2,h3,h4,h5,h6,section,article,blockquote,dt,dd,caption";
      const nodes = document.body.querySelectorAll(sel);
      for (const el of nodes) {
        const t = norm(el.innerText || "");
        if (!t.includes(want)) continue;
        let childHas = false;
        for (const ch of el.querySelectorAll(sel)) {
          if (norm(ch.innerText).includes(want)) {
            childHas = true;
            break;
          }
        }
        if (childHas) continue;
        const r = el.getBoundingClientRect();
        candidates.push({
          y: Math.round(r.top + scrollY),
          h: Math.round(r.height),
          len: t.length,
          text: (el.innerText || "").replace(/\s+/g, " ").trim(),
          ordinal: 0,
        });
      }
    }
    candidates.sort((a, b) => a.y - b.y || a.len - b.len);
    candidates.forEach((c, i) => {
      c.ordinal = i + 1;
    });

    const inViewOf = (c) =>
      c.y < scrollY + innerHeight && c.y + (c.h || 0) > scrollY - 4;

    const passage = norm(highlightText) || norm(selectedText);
    let chosen = null;
    if (passage) {
      const hits = candidates.filter((c) => {
        const t = norm(c.text);
        return t.includes(passage) || passage.includes(t) || (want && t.includes(want) && passage.includes(want));
      });
      if (hits.length) {
        hits.sort((a, b) => Math.abs(a.y - scrollY) - Math.abs(b.y - scrollY));
        chosen = hits[0];
      }
    }
    if (!chosen) {
      const visible = candidates.filter(inViewOf);
      if (visible.length) {
        visible.sort((a, b) => Math.abs(a.y - scrollY) - Math.abs(b.y - scrollY));
        chosen = visible[0];
      } else if (candidates.length) {
        candidates.sort((a, b) => a.len - b.len);
        chosen = candidates[0];
      }
    }

    let targetY = null;
    let targetH = null;
    if (chosen) {
      targetY = chosen.y;
      targetH = chosen.h;
    }
    const inView = chosen ? inViewOf(chosen) : false;
    const landed = Boolean(inView && (scrollY > 8 || (targetY != null && targetY < innerHeight)));
    return {
      scrollY,
      innerHeight,
      scrollHeight,
      targetY,
      targetH,
      inView,
      highlights,
      landed,
      selectedText: selectedText || "",
      highlightText: highlightText || "",
      landedOrdinal: chosen ? chosen.ordinal : null,
      landedText: chosen ? chosen.text : null,
      startMatchCount: candidates.length,
    };
  }, start || "");
  info.ms = Date.now() - t0;
  if (navError) info.navError = navError;
  return info;
}

const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
for await (const line of rl) {
  const raw = line.trim();
  if (!raw) continue;
  let job;
  try {
    job = JSON.parse(raw);
  } catch (err) {
    process.stdout.write(JSON.stringify({ error: "bad_json", detail: String(err) }) + "\n");
    continue;
  }
  if (job.cmd === "close") break;
  try {
    const info = await measure(job.url, job.fragment || "", job.start || "");
    process.stdout.write(JSON.stringify({ id: job.id, ...info }) + "\n");
  } catch (err) {
    process.stdout.write(
      JSON.stringify({
        id: job.id,
        landed: false,
        error: String(err && err.message ? err.message : err),
      }) + "\n",
    );
  }
}

await browser.close();
process.exit(0);
