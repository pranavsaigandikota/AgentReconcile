// Captures landing page screenshots with the locally installed Edge. Run with the dev server up:
//   npm i -D playwright-core && node tools/screenshots.mjs
import { mkdir } from "node:fs/promises";
import { chromium } from "playwright-core";

const BASE = process.env.BASE_URL ?? "http://localhost:4321";
const OUT = "screenshots";
await mkdir(OUT, { recursive: true });

const browser = await chromium.launch({ channel: "msedge" });
const shots = [
  ["desktop", { width: 1440, height: 900 }, 1],
  ["mobile", { width: 390, height: 844 }, 2],
];
for (const [name, viewport, deviceScaleFactor] of shots) {
  const page = await browser.newPage({ viewport, deviceScaleFactor, isMobile: name === "mobile" });
  await page.goto(BASE, { waitUntil: "networkidle" });
  await page.addStyleTag({ content: "html{scroll-behavior:auto}.reveal{opacity:1;transform:none}" });
  await page.waitForTimeout(600);
  await page.screenshot({ path: `${OUT}/${name}-hero.png` });
  for (const id of ["features", "adopt", "start"]) {
    await page.evaluate((s) => scrollTo(0, document.getElementById(s).offsetTop - 20), id);
    await page.waitForTimeout(400);
    await page.screenshot({ path: `${OUT}/${name}-${id}.png` });
  }
  await page.screenshot({ path: `${OUT}/${name}-full.png`, fullPage: true });
  await page.close();
}
await browser.close();
console.log(`saved to ${OUT}/`);
