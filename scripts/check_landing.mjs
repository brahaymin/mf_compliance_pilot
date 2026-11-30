#!/usr/bin/env node
/**
 * Headless Chrome landing driver. Reads JSON-lines jobs on stdin, writes
 * one JSON result per job on stdout. Each job: { id, url, fragment, start }
 * A job with { cmd: "close" } shuts the browser down.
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
    let highlights = null;
    try {
      highlights = CSS.highlights ? CSS.highlights.size : null;
    } catch (e) {
      highlights = null;
    }
    const norm = (s) => (s || "").replace(/\s+/g, " ").trim().toLowerCase();
    const want = norm(needle);
    let targetY = null;
    let targetH = null;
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
        });
      }
    }
    const inViewOf = (c) =>
      c.y < scrollY + innerHeight && c.y + (c.h || 0) > scrollY - 4;
    // Prefer a start-term leaf actually in the viewport after #:~:text= scroll.
    // The shortest leaf anywhere on the page is often a later running header.
    let chosen = null;
    const visible = candidates.filter(inViewOf);
    if (visible.length) {
      visible.sort((a, b) => Math.abs(a.y - scrollY) - Math.abs(b.y - scrollY));
      chosen = visible[0];
    } else if (candidates.length) {
      candidates.sort((a, b) => a.len - b.len);
      chosen = candidates[0];
    }
    if (chosen) {
      targetY = chosen.y;
      targetH = chosen.h;
    }
    const inView = chosen ? inViewOf(chosen) : false;
    const landed = Boolean(inView && (scrollY > 8 || (targetY != null && targetY < innerHeight)));
    return { scrollY, innerHeight, scrollHeight, targetY, targetH, inView, highlights, landed };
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
