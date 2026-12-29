/** Run via python -m scripts.rehearse --record. Only the local fixture API is allowed. */
import { execFileSync, spawn } from "node:child_process";
import { mkdir } from "node:fs/promises";
import { setTimeout as sleep } from "node:timers/promises";
import { chromium, expect } from "@playwright/test";
import starters from "../../api/starters.json" with { type: "json" };

const api = process.argv[2];
if (!api || !/^http:\/\/127\.0\.0\.1:\d+$/.test(api)) throw Error("Expected the local fixture API");
const site = "http://127.0.0.1:4186";
const folder = "../../data/walkthrough";
await mkdir(folder, { recursive: true });
const env = { ...process.env, NEXT_PUBLIC_API_ORIGIN: api, NEXT_TELEMETRY_DISABLED: "1", SOURCEBOUND_RECORD_BUILD: "1" };
execFileSync(process.execPath, ["node_modules/next/dist/bin/next", "build", "--webpack"],
  { env, stdio: "inherit", windowsHide: true });
execFileSync(process.execPath, ["scripts/export-paths.mts"], { env, windowsHide: true });
const server = spawn(process.execPath, ["node_modules/serve/build/main.js", "dist",
  "-l", "tcp://127.0.0.1:4186", "--no-clipboard"], {
  env: { ...env, NO_UPDATE_NOTIFIER: "1" },
  windowsHide: true, stdio: "inherit",
});
try {
  for (let i = 0; i < 60; ++i) {
    if (server.exitCode !== null) throw Error("Unable to start local walkthrough");
    if (await fetch(site + "/chat/").then(r => r.ok).catch(() => false)) break;
    await sleep(500);
  }
  const browser = await chromium.launch();
  try {
    const size = { width: 1360, height: 900 };
    const context = await browser.newContext({ viewport: size, recordVideo: { dir: folder, size } });
    await context.route("**/*", route => [site, api].includes(new URL(route.request().url()).origin)
      ? route.continue() : route.abort());
    const page = await context.newPage();
    page.setDefaultTimeout(12000);
    const video = page.video()!;
    const began = performance.now();
    const at = (seconds: number) => sleep(Math.max(0, began + seconds * 1000 - performance.now()));
    const tab = (name: string) => page.getByRole("tab", { name, exact: true }).click();
    const button = (name: string) => page.getByRole("button", { name, exact: true }).click();
    async function note(text: string) {
      await page.evaluate(label => {
        const caption = document.getElementById("narration") || document.createElement("div");
        caption.id = "narration";
        caption.style.cssText = "position:fixed;inset:auto 0 0;z-index:9999;background:#102e34;color:white;" +
          "font:500 19px/1.5 'DM Sans Variable', sans-serif;padding:13px;text-align:center;pointer-events:none";
        caption.textContent = label;
        document.body.append(caption);
      }, text);
    }
    async function inspect(number: number, match: string) {
      await page.getByRole("button", { name: "Open citation " + number }).click();
      await expect(page.locator("mark")).toContainText(match);
    }
    await page.goto(site + "/chat/", { waitUntil: "networkidle" });
    await tab("Live");
    await button("Select all");
    await note("Local fixture API  ·  Search all 20 FastAPI pages for an exact HTTP header.");
    await page.getByRole("textbox").fill(starters["dev-05"]);
    await at(5);
    await button("Ask");
    await expect(page.getByRole("article")).toContainText("X-Accel-Buffering");
    await at(10);
    await inspect(1, "X-Accel-Buffering");
    await note("The highlighted passage explains why FastAPI sets X-Accel-Buffering to no.");
    await at(19);
    await page.keyboard.press("Escape");
    await tab("Replay");
    await button("See what changes when you remove a page");
    await page.evaluate(() => window.scrollTo(0, 0));
    await note("Recorded example  ·  One question needs evidence from two different pages.");
    await at(27);
    await inspect(1, "EventSourceResponse");
    await note("Citation 1  ·  The saved POST route sets response_class to EventSourceResponse.");
    await at(35);
    await page.keyboard.press("Escape");
    await inspect(2, "RequestValidationError");
    await note("Citation 2  ·  The second page names the exception for invalid request bodies.");
    await at(44);
    await page.keyboard.press("Escape");
    await page.getByLabel("Handling Errors").uncheck();
    await note("Remove Handling Errors. The earlier turn still keeps its original citations.");
    await at(50);
    await button("Replay question");
    await expect(page.getByRole("article").last()).toContainText("Missing evidence");
    await page.getByRole("article").last().evaluate(el => el.scrollIntoView({ block: "center" }));
    await note("The selected page cannot establish the exception. The combined question is declined.");
    await at(57);
    await page.getByRole("link", { name: "Architecture", exact: true }).click();
    await tab("Streaming only");
    await page.getByRole("button", { name: /Retry/ }).click();
    await note("A corrective search can look again, but it cannot add the removed page.");
    await at(65);
    await page.getByRole("link", { name: "Benchmarks", exact: true }).click();
    const regression = page.getByRole("heading", { name: "Search stays inside the pages you pick" });
    await regression.evaluate(el => el.scrollIntoView({ block: "center" }));
    await note("Regression check  ·  Removing the page filter failed D31. Restoring it gave zero leaks in 120 searches.");
    await at(75);
    await page.locator(".outcome-bars").evaluate(el => el.scrollIntoView({ block: "center" }));
    await note("Offline comparison  ·  29 retries changed no outputs and added 15 ms in the median paired run.");
    await at(83);
    await note("Retry stays off by default. Human review and live provider measurements are still pending.");
    await at(90);
    await context.close();
    console.log("Recorded local walkthrough", await video.path());
  } finally {
    await browser.close();
  }
} finally {
  server.kill();
}
