#!/usr/bin/env node
// Headed-Chrome render check for gfa_review.html. Usage: node gfa_review_shot.mjs URL OUT.png
import puppeteer from "puppeteer-core";
const [url, out] = process.argv.slice(2);
const browser = await puppeteer.launch({
  executablePath: process.env.LANDING_CHROME || "/usr/bin/google-chrome-stable",
  headless: false, args: ["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"],
});
const page = await browser.newPage();
await page.setViewport({ width: 1280, height: 900 });
await page.goto(url, { waitUntil: "networkidle0" });
await page.waitForSelector(".gfa-row");
const r = await page.evaluate(() => ({
  rows: document.querySelectorAll(".gfa-row").length,
  banner: document.getElementById("review-banner").textContent,
  tierRows: document.querySelectorAll(".gfa-tier tr").length - 2,
  questions: document.querySelectorAll("#gfa-questions li").length,
  noAnchor: [...document.querySelectorAll(".gfa-row")].filter(a => !a.querySelector(".gfa-link a")).map(a => a.dataset.row),
  linkColor: getComputedStyle(document.querySelector("#gfa-meta a")).color, metaDisplay: getComputedStyle(document.getElementById("gfa-meta")).display, scrollW: document.documentElement.scrollWidth, innerW: window.innerWidth,
}));
console.log(JSON.stringify(r));
await page.screenshot({ path: out.replace(".png", "_top.png") });
await page.screenshot({ path: out, fullPage: true });
await browser.close();
