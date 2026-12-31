import { expect, test, type Page, type Route } from "@playwright/test";
import sample from "../../../fixtures/walkthrough.json" with { type: "json" };
import manifest from "../../../fixtures/manifest.json" with { type: "json" };
import report from "../public/benchmarks/development.json" with { type: "json" };
import indexes from "../../../retrieval/indexes.json" with { type: "json" };
import recorded from "../public/benchmarks/recorded.json" with { type: "json" };
import final from "../../../evals/data/final.json" with { type: "json" };
import app from "../../../evals/data/evaluation.json" with { type: "json" };
import attribution from "../../../evals/data/attribution.json" with { type: "json" };
import semantic from "../../../evals/data/semantic.json" with { type: "json" };
import { discrepancies, regions, scoreTargets, type Seen } from "./claims.ts";

const api = "http://127.0.0.1:8198";
const docs = { revision: manifest.revision, documents: manifest.documents.map(({ headings, ...rest }) => rest) };


// The page-removal example sits below the recorded answers.
async function openScripted(page: Page) {
  await page.getByRole("button", { name: "See what changes when you remove a page" }).click();
}

async function snapshot(page: Page, name: string) {
  if (process.env.SOURCEBOUND_SCREENSHOTS) {
    await page.evaluate(() => document.fonts.ready);
    await page.screenshot({ path: "test-results/" + test.info().project.name + "-" + name + ".png", fullPage: true, scale: "css" });
  }
}

test("all six static routes work without external traffic", async ({ page, baseURL }) => {
  const external: string[] = [];
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", route => {
    if (new URL(route.request().url()).origin === baseURL) return route.continue();
    external.push(route.request().url());
    return route.abort();
  });
  for (const route of ["", "chat", "sources", "benchmarks", "architecture", "about"]) {
    const response = await page.goto(route ? "/" + route + "/" : "/");
    expect(response?.status()).toBe(200);
    await expect(page.locator("h1")).toBeVisible();
    await expect(page.getByRole("contentinfo").getByRole("link", { name: "Source code" }))
      .toHaveAttribute("href", "https://github.com/GitRohanM/sourcebound");
    await expect(page.getByRole("contentinfo").getByRole("link", { name: "GitRohanM" }))
      .toHaveAttribute("href", "https://github.com/GitRohanM");
    await expect(page.locator('meta[property="og:image"]')).toHaveAttribute("content", /^https:.+opengraph-image\.png/);
    if (route === "benchmarks") {
      await page.getByText("Response time by method").click();
      await expect(page.getByText("Time to final event", { exact: false })).toBeVisible();
      await expect(page.locator(".recharts-bar").first()).toBeVisible();
    }
    await snapshot(page, route || "home");
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(1);
    if (route === "sources") {
      await page.getByRole("searchbox").fill("SSE with POST");
      await expect(page.getByRole("link", { name: "SSE with POST" })).toBeVisible();
    }
    if (route === "architecture") {
      await page.getByRole("tab", { name: "Streaming only" }).click();
      await page.getByRole("button", { name: /Second search/ }).click();
      await expect(page.getByText(/Search again for the missing/)).toBeVisible();
      await page.getByRole("button", { name: /Abstain/ }).click();
      await expect(page.getByText(/do not establish/)).toBeVisible();
    }
    if (route === "benchmarks") {
      const stats = page.locator(".pair-stats");
      await expect(stats).toContainText(report.comparisons.B_to_C.changed + " / " + report.cases);
      // The ledger links to the section that explains each score.
      await page.locator('#tests-title ~ ul a[href="#search-title"]').click();
      await expect(page.locator("#search-title")).toBeInViewport();
      for (const name of ["Gemini only", "Keywords only", "Both combined"]) {
        await expect(page.getByRole("rowheader", { name, exact: true })).toBeVisible();
      }
      await expect(page.getByText(/^(—|Pending)$/)).toHaveCount(0);
      await page.getByRole("tab", { name: "Add grading" }).click();
      await expect(stats).toContainText(report.comparisons.A_to_B.changed + " / " + report.cases);
      await expect(page.getByRole("heading", { name: "Search stays inside the pages you pick" })).toBeVisible();
      await page.getByText("Outcomes and usage by method").click();
      await page.getByRole("tab", { name: "Method C" }).click();
      await expect(page.getByText("Abstentions").locator("..")).toContainText(String(report.variants.C.abstained));
    }
  }
  expect(external).toEqual([]);
  expect(errors).toEqual([]);
});

test("keyboard citations open exact quotes and preserve the original scope after replay", async ({ page }) => {
  const traffic: string[] = [];
  await page.route(api + "/**", route => { traffic.push(route.request().url()); return route.abort(); });
  await page.goto("/chat/");
  await openScripted(page);
  for (const [i, term] of ["EventSourceResponse", "RequestValidationError"].entries()) {
    const trigger = page.getByRole("button", { name: "Open citation " + (i+1) });
    await trigger.focus();
    await page.keyboard.press("Enter");
    const panel = page.getByRole("dialog");
    await expect(panel.locator("mark")).toContainText(term);
    await expect(panel.locator("mark")).toBeInViewport();
    await expect(panel.getByRole("link")).toHaveAttribute("href",
      /fastapi\.tiangolo\.com\/tutorial\/.+#(sse-with-post|override-request-validation-exceptions)$/);
    await expect(panel.getByRole("button", { name: "Close panel" })).toBeFocused();
    if (!i) await snapshot(page, "evidence");
    await page.keyboard.press("Escape");
    await expect(trigger).toBeFocused();
  }
  await page.getByLabel("Handling Errors").uncheck();
  await page.getByRole("button", { name: "Replay question" }).click();
  const turns = page.getByRole("article");
  await expect(turns).toHaveCount(2);
  await expect(turns.last()).toContainText("invalid request bodies");
  await expect(turns.last()).not.toContainText("RequestValidationError");
  await expect(turns.first().getByRole("button", { name: /Open citation/ })).toHaveCount(2);
  await page.getByLabel("Handling Errors").check();
  await page.getByRole("button", { name: "Replay question" }).click();
  await expect(turns.last()).toContainText("RequestValidationError");
  expect(traffic).toEqual([]);
});

test("Back closes an open source and stays on the page", async ({ page }) => {
  await page.goto("/sources/");
  await page.goto("/chat/");
  const trigger = page.getByRole("button", { name: /Open citation 1/ });
  const panel = page.getByRole("dialog");
  for (const close of [() => page.goBack(), () => page.keyboard.press("Escape"),
    () => page.getByRole("button", { name: "Close panel" }).click()]) {
    await trigger.click();
    await expect(panel).toBeVisible();
    await close();
    await expect(panel).toHaveCount(0);
    await expect(page).toHaveURL(/\/chat\/$/);
    await expect(trigger).toBeFocused();
  }
  // However the panel was closed, it leaves no extra steps behind.
  await page.goBack();
  await expect(page).toHaveURL(/\/sources\/$/);
});

test("Forward opens the same source again and leaves no hidden steps", async ({ page }) => {
  await page.goto("/sources/");
  await page.goto("/chat/");
  await openScripted(page);
  const trigger = page.getByRole("button", { name: /Open citation 2/ });
  const panel = page.getByRole("dialog");
  await trigger.click();
  const title = await panel.getByRole("heading", { level: 2 }).innerText();
  const quote = await panel.locator("mark").innerText();
  const shut = async () => {
    await expect(panel).toHaveCount(0);
    await expect(page).toHaveURL(/\/chat\/$/);
    await expect(trigger).toBeFocused();
  };
  for (const close of [() => page.goBack(), () => page.keyboard.press("Escape"),
    () => page.getByRole("button", { name: "Close panel" }).click(),
    // On a phone the panel covers the page, so there is nothing beside it to click.
    () => test.info().project.name === "phone" ? page.goBack() : page.mouse.click(5, 5)]) {
    await close();
    await shut();
    await page.goForward();
    await expect(panel).toHaveCount(1);
    await expect(panel.getByRole("heading", { level: 2 })).toHaveText(title);
    await expect(panel.locator("mark")).toHaveText(quote);
    await expect(panel.locator("mark")).toBeInViewport();
    await expect(panel.getByRole("button", { name: "Close panel" })).toBeFocused();
  }
  // Two close actions at once go back only one step.
  await page.evaluate(() => {
    const button = document.querySelector<HTMLElement>('[aria-label="Close panel"]')!;
    button.click();
    button.click();
  });
  await shut();
  const state = await page.evaluate(() => JSON.stringify(history.state));
  expect(state).not.toContain(quote.slice(0, 20));
  await page.goBack();
  await expect(page).toHaveURL(/\/sources\/$/);
});

test("Forward tells repeated answers apart and never opens a source that is gone", async ({ page }) => {
  await page.goto("/chat/");
  await openScripted(page);
  await page.getByRole("button", { name: "Replay question" }).click();
  const turns = page.getByRole("article");
  await expect(turns).toHaveCount(2);
  const panel = page.getByRole("dialog");
  // The same answer twice. Each panel returns to its own button.
  for (const [turn, name] of [[turns.last(), "Open citation 1"], [turns.first(), "Open citation 1"], [turns.last(), "Open citation 2"]] as const) {
    const trigger = turn.getByRole("button", { name });
    await trigger.click();
    await expect(panel).toHaveCount(1);
    await page.goBack();
    await page.goForward();
    await expect(panel).toHaveCount(1);
    await page.keyboard.press("Escape");
    await expect(panel).toHaveCount(0);
    await expect(trigger).toBeFocused();
  }
  // The home page shows another answer in the same place.
  await page.goto("/");
  await page.getByRole("button", { name: /Open citation/ }).first().click();
  await page.goBack();
  await expect(panel).toHaveCount(0);
  await page.getByRole("tab", { name: "Declined" }).click();
  await page.goForward();
  await expect(page.getByText(/do not establish/)).toBeVisible();
  await expect(panel).toHaveCount(0);
  await page.getByRole("tab", { name: "Answered" }).click();
  await page.goBack();
  await expect(panel).toHaveCount(0);
  await page.getByRole("link", { name: "See how it was tested" }).click();
  await expect(page.locator("h1")).toHaveText("Benchmarks");
  await page.goBack();
  await expect(page.locator("h1")).toContainText("Ask FastAPI");
  await expect(panel).toHaveCount(0);
});

test("benchmarks explain themselves without JavaScript", async ({ browser, baseURL }) => {
  const context = await browser.newContext({ javaScriptEnabled: false, baseURL: baseURL! });
  const page = await context.newPage();
  await page.goto("/benchmarks/");
  await expect(page.locator("#final-title")).toBeVisible();
  await expect(page.getByText("Loading saved measurements")).toBeHidden();
  // Text search skips this element, so find the message by its place.
  const message = page.locator("noscript .notice p");
  await expect(message).toBeVisible();
  await expect(message).toHaveText("The charts need JavaScript. You can also download the numbers.");
  await expect(message.locator("a")).toHaveAttribute("href", "/benchmarks/development.json");
  await followScores(page);
  await context.close();
});

/** Follow every score link. Each one has to lead to one heading, on screen, with text below it. */
async function followScores(page: Page) {
  const links = page.locator("#tests-title ~ ul h3 a");
  const hrefs = await links.evaluateAll(nodes => nodes.map(node => node.getAttribute("href")));
  expect(hrefs.sort()).toEqual(scoreTargets(report).sort());
  for (const link of await links.all()) {
    const target = page.locator((await link.getAttribute("href"))!);
    await expect(target).toHaveCount(1);
    await link.click();
    await expect(target).toBeInViewport();
    expect((await target.locator("xpath=..").innerText()).length).toBeGreaterThan(300);
  }
}

const reports: [string, (route: Route, wait: Promise<void>) => Promise<void>, boolean][] = [
  ["is missing", route => route.fulfill({ status: 404 }), false],
  ["can't be reached", route => route.abort(), false],
  ["is not JSON", route => route.fulfill({ contentType: "application/json", body: "{" }), false],
  ["breaks its own rules", route => route.fulfill({ json: { ...report, cases: 10 } }), false],
  ["describes another run", route => route.fulfill({ json: { ...report, run: { ...report.run, id: "f".repeat(32) } } }), false],
  ["changes measurements for the same run", route => {
    const stale = structuredClone(report);
    stale.variants.C.retries = stale.variants.C.retries === 0 ? 1 : 0;
    return route.fulfill({ json: stale });
  }, false],
  ["arrives late", async (route, wait) => { await wait; await route.continue(); }, true],
];
for (const [state, answer, works] of reports) {
  test(`benchmark links work when the report ${state}`, async ({ page }) => {
    let release!: () => void;
    const wait = new Promise<void>(resolve => { release = resolve; });
    await page.route("**/benchmarks/development.json", route => answer(route, wait));
    await page.goto("/benchmarks/#second-title");
    const target = page.locator("#second-title");
    await expect(target).toBeInViewport();
    // Mark the heading, to notice if loading replaces it.
    await target.evaluate(node => { (node as HTMLElement).dataset.kept = "yes"; });
    if (works) {
      await expect(page.getByText("Loading saved measurements")).toBeVisible();
      await followScores(page);
      // The last score link may be Search when no recovery rate was measured.
      await target.scrollIntoViewIfNeeded();
      await expect(target).toBeInViewport();
      release();
      await expect(page.locator(".pair-stats")).toBeVisible();
      await expect(target).toBeInViewport();
    } else {
      await expect(page.locator(".notice")).toHaveText(/interactive comparison isn’t available/);
      await expect(page.locator(".pair-stats")).toHaveCount(0);
      await expect(page.getByRole("link", { name: "Download report" })).toBeVisible();
    }
    await expect(page.locator(".recharts-bar").first()).toBeAttached();
    await followScores(page);
    await expect(target).toHaveAttribute("data-kept", "yes");
    const ids = await page.locator("[id]").evaluateAll(nodes => nodes.map(node => node.id));
    expect(ids.filter((id, i) => ids.indexOf(id) !== i)).toEqual([]);
  });
}

test("a link straight to any score lands on it", async ({ page }) => {
  for (const name of regions) {
    await page.goto("/");
    await page.goto(`/benchmarks/#${name}-title`, { waitUntil: "networkidle" });
    await expect(page.locator(".recharts-bar").first()).toBeAttached();
    await expect(page.locator(`#${name}-title`)).toBeInViewport();
  }
});

test("every page describes the saved results and their reviewers truthfully", async ({ page }) => {
  const text = async (selector: string) => {
    const item = page.locator(selector);
    return await item.count() ? await item.first().innerText({ timeout: 1000 }) : "";
  };
  // Closed details have no inner text, but they are still part of the page.
  const content = async (selector: string) => {
    const item = page.locator(selector);
    return await item.count() ? await item.first().textContent() ?? "" : "";
  };
  await page.goto("/");
  const home = await content(".example-foot");
  await page.goto("/about/");
  const about = await content("main");
  await page.goto("/benchmarks/");
  await expect(page.locator("#second-title")).toBeVisible();
  const seen: Seen = { home, about, rows: {}, headings: {}, sections: {} } as never;
  for (const name of regions) {
    seen.rows[name] = await content(`#tests-title ~ ul > li:has(h3 a[href="#${name}-title"])`);
    seen.headings[name] = await text(`#${name}-title`);
    seen.sections[name] = await content(`section:has(> #${name}-title)`);
  }
  expect(discrepancies(seen, { app, final, recorded, attribution, semantic, report })).toEqual([]);
});

test("every recorded answer opens its exact quotes and every refusal names the gap", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("button", { name: /Open citation/ }).first()).toBeVisible();
  await page.getByRole("tab", { name: "Declined" }).click();
  await expect(page.getByText(/do not establish/)).toBeVisible();
  await page.goto("/chat/");
  const answered = page.getByRole("region", { name: "Answered" }).getByRole("button");
  const refused = page.getByRole("region", { name: "Declined" }).getByRole("button");
  await expect(answered).toHaveCount(recorded.answered);
  await expect(refused).toHaveCount(recorded.declined);
  for (const item of await answered.all()) {
    await item.click();
    await expect(page.getByText("Recorded Gemini answer")).toBeVisible();
    for (const citation of await page.getByRole("button", { name: /Open citation/ }).all()) {
      await citation.click();
      await expect(page.getByRole("dialog").locator("mark")).toBeInViewport();
      await page.keyboard.press("Escape");
    }
  }
  for (const item of await refused.all()) {
    await item.click();
    await expect(page.getByText("Recorded Gemini refusal")).toBeVisible();
    await expect(page.getByText(/do not establish/)).toBeVisible();
    await expect(page.getByText("Check your selection")).toHaveCount(0);
  }
});

test("cold starts use one readiness request and keep replay available", { tag: "@live" }, async ({ page }) => {
  const calls: string[] = [];
  let release!: () => void;
  const wait = new Promise<void>(resolve => { release = resolve; });
  await page.route(api + "/**", async route => {
    calls.push(route.request().method() + " " + new URL(route.request().url()).pathname);
    await wait;
    await route.abort();
  });
  await page.clock.install();
  await page.goto("/chat/");
  try {
    await page.getByRole("tab", { name: "Live" }).click();
    await expect(page.getByText(/Checking the service before loading/)).toBeVisible();
    await page.clock.fastForward(8500);
    await expect(page.getByText(/free host may be waking up/)).toBeVisible();
    await page.getByRole("button", { name: "Back to replay" }).click();
    await expect(page.getByText("Recorded Gemini answer")).toBeVisible();
    expect(calls).toEqual(["GET /ready"]);
  } finally {
    release();
  }
});

test("internal navigation keeps the chosen mode and loads exported route data", { tag: "@live" }, async ({ page, baseURL }) => {
  const missing: string[] = [];
  page.on("response", response => {
    if (new URL(response.url()).origin === baseURL && response.status() >= 400) missing.push(response.url());
  });
  await page.route(api + "/**", route => route.abort());
  await page.goto("/");
  await page.getByRole("link", { name: "Ask live" }).click();
  await expect(page.getByRole("tab", { name: "Live" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("status")).toContainText("unavailable");
  for (const name of ["Demo", "Sources", "Benchmarks", "Architecture", "About", "Home"]) {
    const menu = page.getByRole("button", { name: "Menu" });
    if (await menu.isVisible()) await menu.click();
    await page.getByRole("navigation").getByRole("link", { name }).click();
    await expect(page.locator("h1")).toContainText(name === "Home" ? "Ask FastAPI" : name);
    if (name === "Demo") await expect(page.getByRole("tab", { name: "Live" })).toHaveAttribute("aria-selected", "true");
  }
  expect(missing).toEqual([]);
});

test("reports from a different revision are withheld", async ({ page }) => {
  await page.route("**/benchmarks/development.json", route => route.fulfill({
    json: { ...report, run: { ...report.run, config: { ...report.run.config, corpus: "0".repeat(64) } } },
  }));
  await page.goto("/benchmarks/");
  await expect(page.getByRole("status")).toContainText("interactive comparison isn’t available");
  await expect(page.getByText(/Time to final event/)).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Search stays inside the pages you pick" })).toBeVisible();
});

test("live Markdown cannot load images, inject HTML or create external citation links", { tag: "@live" }, async ({ page, baseURL }) => {
  const base = baseURL!;
  const requests: string[] = [];
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.origin === base) return route.continue();
    if (url.origin !== api) { requests.push(url.origin); return route.abort(); }
    const headers = { "Access-Control-Allow-Origin": base, "Access-Control-Expose-Headers": "X-Request-ID" };
    if (url.pathname === "/ready") return route.fulfill({ headers, json: { status: "ready" } });
    if (url.pathname === "/api/v1/documents") return route.fulfill({ headers, json: docs });
    const events = structuredClone(sample.both);
    events[5]!.text = [
      '<img src="https://outside.invalid/tracker">', "", "![pixel](https://outside.invalid/px)", "",
      "[untrusted](https://outside.invalid/)", "[safe](https://fastapi.tiangolo.com/tutorial/)",
      "", "```python", "print(42)", "```",
    ].join("\n");
    return route.fulfill({
      headers: { ...headers, "X-Request-ID": events[0]!.request_id },
      contentType: "text/event-stream", body: events.map(e => "data: " + JSON.stringify(e) + "\n\n").join(""),
    });
  });
  await page.goto("/chat/");
  await page.getByRole("tab", { name: "Live" }).click();
  await page.getByRole("textbox").fill(sample.question);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(page.locator(".claim code span").first()).toBeVisible();
  await expect(page.locator(".claim img")).toHaveCount(0);
  await expect(page.locator(".claim a")).toHaveCount(1);
  await expect(page.locator(".claim a")).toHaveText("safe (opens in a new tab)");
  expect(requests).toEqual([]);
});

test("live selection pins each scope, marks incomplete output and never resubmits", { tag: "@live" }, async ({ page, baseURL }) => {
  const base = baseURL!;
  const calls: string[] = [];
  const submitted: { document_ids: string[]; expected_revision: string; history: unknown[] }[] = [];
  let release: () => void;
  const waiting = new Promise<void>(resolve => { release = resolve; });
  await page.route(api + "/**", async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const headers = { "Access-Control-Allow-Origin": base, "Access-Control-Expose-Headers": "X-Request-ID" };
    calls.push(path);
    if (path === "/ready") return route.fulfill({ headers, json: { status: "ready" } });
    if (path === "/api/v1/documents") return route.fulfill({ headers, json: docs });
    submitted.push(request.postDataJSON());
    const index = submitted.length;
    const events = index === 2 ? sample.streaming : sample.both;
    if (index === 4) await waiting;
    if (index === 5) return route.fulfill({ status: 409, headers });
    if (index === 6) return route.fulfill({ status: 429, headers });
    const frames = index === 3 ? events.slice(0, 6) : events;
    return route.fulfill({
      headers: { ...headers, "X-Request-ID": events[0]!.request_id },
      contentType: "text/event-stream",
      body: frames.map(e => "data: " + JSON.stringify(e) + "\n\n").join(""),
    });
  });
  await page.goto("/chat/");
  expect(calls).toEqual([]);
  await page.getByRole("tab", { name: "Live" }).click();
  await expect(page.getByText("2 of 20 selected")).toBeVisible();
  const submit = async () => {
    await page.getByRole("textbox").fill(sample.question);
    await page.getByRole("button", { name: "Ask", exact: true }).click();
  };
  const latest = page.getByRole("article").last();
  await submit();
  await expect(latest).toContainText("RequestValidationError");
  await page.getByLabel("Handling Errors").uncheck();
  await submit();
  await expect(latest).toContainText("Missing evidence");
  await expect(latest).not.toContainText("RequestValidationError");
  expect(submitted[1]).toMatchObject({ document_ids: ["server-sent-events"], history: [], expected_revision: manifest.revision });
  await page.getByLabel("Handling Errors").check();
  await submit();
  await expect(latest).toContainText("Stream interrupted");
  await expect(latest).toContainText("EventSourceResponse");
  await submit();
  await expect.poll(() => submitted.length).toBe(4);
  await page.getByRole("button", { name: "Cancel" }).click();
  release!();
  await expect(latest).toContainText("Cancelled");
  await submit();
  await expect(latest).toContainText("collection changed");
  await submit();
  await expect(latest).toContainText("request limit");
  expect(submitted).toHaveLength(6);
});

test("pilot keeps access separate from questions and clears the code on replay", { tag: "@live" }, async ({ page, baseURL }) => {
  const revision = indexes["gemini-embedding-2"];
  const code = "pilot-test-only-".repeat(3);
  const posted: string[] = [];
  const seen: string[] = [];
  await page.route(api + "/**", async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const headers = {
      "Access-Control-Allow-Origin": baseURL!,
      "Access-Control-Expose-Headers": "X-Request-ID, X-Sourcebound-Access",
    };
    if (request.method() === "OPTIONS") return route.fulfill({ headers: {
      ...headers, "Access-Control-Allow-Headers": "authorization, content-type",
      "Access-Control-Allow-Methods": "GET, POST",
    } });
    seen.push(request.url(), request.postData() ?? "");
    if (path === "/ready") return route.fulfill({
      headers: { ...headers, "X-Sourcebound-Access": "pilot" }, json: { status: "ready" },
    });
    if (path === "/api/v1/documents") return route.fulfill({ headers, json: { ...docs, revision } });
    posted.push(request.headers().authorization ?? "");
    if (posted.length === 1) return route.fulfill({ headers, status: 401 });
    const frames = sample.both.map(event => ({
      ...event, revision,
      ...(event.type === "status" && { mode: "live" }),
      ...(event.type === "claim" && { provider: "gemini" }),
      ...(event.passages && { passages: event.passages.map(p => ({ ...p, revision })) }),
    }));
    return route.fulfill({
      headers: { ...headers, "X-Request-ID": frames[0]!.request_id },
      contentType: "text/event-stream", body: frames.map(e => "data: " + JSON.stringify(e) + "\n\n").join(""),
    });
  });
  await page.goto("/chat/");
  const live = page.getByRole("tab", { name: "Live" });
  await live.click();
  const field = page.getByLabel("Private pilot access code");
  const question = page.getByLabel("Question", { exact: true });
  const ask = page.getByRole("button", { name: "Ask", exact: true });
  await field.fill("x".repeat(32));
  await question.fill(sample.question);
  await ask.click();
  await expect(page.getByText(/access code was rejected/)).toBeVisible();
  await expect(question).toHaveValue(sample.question);
  await expect(field).toHaveValue("");
  await field.fill(code);
  await ask.click();
  await expect(page.getByRole("article").last()).toContainText("RequestValidationError");
  expect(posted).toEqual(["Bearer " + "x".repeat(32), "Bearer " + code]);
  expect(seen.join(" ")).not.toContain(code);
  expect(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]))).not.toContain(code);
  await page.getByRole("tab", { name: "Replay" }).click();
  await live.click();
  await expect(field).toHaveValue("");
  expect(posted).toHaveLength(2);
});

async function betaPage(page: Page, baseURL: string, outcome: "answer" | "abstain" | "timeout" | "quotes" | "gradeTimeout" | "grader" | "quota" | "short" | "outage" | "charge") {
  const revision = indexes["gemini-embedding-2"];
  const code = "b".repeat(40) + "-_1";
  const votes: unknown[] = [];
  const questions: { question: string; document_ids: string[] }[] = [];
  const service = { checks: 0, down: false };
  await page.route(api + "/**", async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const headers = {
      "Access-Control-Allow-Origin": baseURL!,
      "Access-Control-Expose-Headers": "X-Request-ID, X-Sourcebound-Access, X-Sourcebound-Feedback",
    };
    if (request.method() === "OPTIONS") return route.fulfill({ headers: {
      ...headers, "Access-Control-Allow-Headers": "authorization, content-type",
      "Access-Control-Allow-Methods": "GET, POST",
    } });
    if (path === "/ready") return route.fulfill({ headers: {
      ...headers, "X-Sourcebound-Access": "pilot", "X-Sourcebound-Feedback": "enabled",
    }, json: { status: "ready" } });
    if (path === "/api/v1/documents") return route.fulfill({ headers, json: { ...docs, revision } });
    expect(request.headers().authorization).toBe("Bearer " + code);
    expect(request.url() + request.postData()).not.toContain(code);
    if (path === "/api/v1/allowance") {
      expect(request.method()).toBe("GET");
      service.checks++;
      if (service.down) return route.fulfill({ headers, status: 503 });
      const midnight = new Date();
      midnight.setUTCHours(24, 0, 0, 0);
      return route.fulfill({ headers, json: {
        // The stopped question used nothing. Every other one used the whole day.
        calls_remaining: outcome === "short" ? 2 : outcome === "outage" ? 3 :
          outcome === "charge" ? 2 : questions.length ? 0 : 3,
        tokens_remaining: 37500, shared_exhausted: outcome === "quota",
        resets_at: midnight.toISOString().replace(".000Z", "Z"),
      } });
    }
    if (path === "/api/v1/feedback") {
      votes.push(request.postDataJSON());
      return route.fulfill({ headers, status: votes.length === 1 ? 503 : 204 });
    }
    questions.push(request.postDataJSON());
    const sampleEvents = outcome === "abstain" ? [...sample.streaming.slice(0, 3), ...sample.streaming.slice(-2)]
      : outcome === "answer" ? sample.both : outcome === "short" || outcome === "outage" ? sample.both.slice(0, 1) :
      outcome === "charge" ? sample.both.slice(0, 2) : sample.both.slice(0, outcome === "gradeTimeout" || outcome === "grader" ? 4 : 5);
    const frames: unknown[] = sampleEvents.map((event, i) => ({
      ...event, revision, attempt: 1, seq: i + 1,
      ...(event.type === "status" && { mode: "live" }),
      ...(event.type === "claim" && { provider: "gemini" }),
      ...(event.passages && { passages: event.passages.map(p => ({ ...p, revision, attempt: 1 })) }),
    }));
    const request_id = sampleEvents[0]!.request_id;
    expect(new URL(request.url()).searchParams.get("timeout_evidence")).toBe("true");
    if (outcome !== "answer" && outcome !== "abstain") frames.push({
      type: "error", code: outcome === "outage" || outcome === "charge" ? "unavailable" : outcome === "short" ? "quota" : outcome === "quota" || outcome === "grader" ? outcome : "timeout", incomplete: false, request_id,
      ...(outcome === "quotes" && { excerpts: sample.both.flatMap(e => e.citations ?? []) }),
      revision, version: 1, attempt: 1, seq: frames.length + 1,
    });
    return route.fulfill({
      headers: { ...headers, "X-Request-ID": request_id },
      contentType: "text/event-stream", body: frames.map(e => "data: " + JSON.stringify(e) + "\n\n").join(""),
    });
  });
  await page.goto("/chat/");
  const button = (name: string) => page.getByRole("button", { name, exact: true });
  await expect(button("Helpful")).toHaveCount(0);
  await page.getByRole("tab", { name: "Live" }).click();
  const field = page.getByLabel("Private pilot access code");
  await field.fill(code);
  return { field, button, questions, votes, service };
}

test("beta balance blocks an exhausted pool without asking and clears on code change", { tag: "@live" }, async ({ page, baseURL }) => {
  const { button, field, questions, votes } = await betaPage(page, baseURL!, "quota");
  await button("Streaming only").click();
  await expect(page.getByText(/Can the selected page answer/)).toBeVisible();
  await page.getByLabel("Question", { exact: true }).fill("A custom question");
  await expect(page.getByText(/What to check/)).toHaveCount(0);
  await button("Both pages").click();
  await expect(page.getByText(/Open each citation/)).toBeVisible();
  await button("Check allowance").click();
  await expect(page.getByText("3 calls left")).toBeVisible();
  await expect(page.getByText(/37,500 tokens left/)).toContainText("shared limit");
  await expect(button("Ask")).toBeDisabled();
  await field.fill("c".repeat(43));
  await expect(page.getByText(/37,500 tokens left/)).toHaveCount(0);
  await expect(button("Ask")).toBeEnabled();
  expect(questions).toHaveLength(0);
  expect(votes).toHaveLength(0);
});

test("beta question that cannot finish stops at the start and shows what is left", { tag: "@live" }, async ({ page, baseURL }) => {
  const { button, questions, votes } = await betaPage(page, baseURL!, "short");
  await button("Both pages").click();
  await button("Ask").click();
  await expect(page.getByText(/stopped at the start/)).toBeVisible();
  await expect(page.getByText("2 calls left")).toBeVisible();
  await expect(page.getByText(/An example question may still fit/)).toBeVisible();
  await expect(page.getByText(/Retrieved excerpt/)).toHaveCount(0);
  await expect(button("Helpful")).toHaveCount(0);
  expect(questions).toHaveLength(1);
  expect(votes).toHaveLength(0);
});

for (const [outcome, left] of [["outage", "3 calls left"], ["charge", "2 calls left"]] as const) {
  test(`beta ${outcome} is not described as an empty allowance`, { tag: "@live" }, async ({ page, baseURL }) => {
    const { button, questions, votes, service } = await betaPage(page, baseURL!, outcome);
    service.down = true;
    await button("Both pages").click();
    await button("Ask").click();
    const turn = page.getByRole("article", { name: "Live turn" });
    await expect(turn).toContainText("The service is unavailable. Check your allowance before retrying.");
    await expect(turn).not.toContainText(/reset|00:00|No calls|quota/i);
    // The balance is read once after the question. While the service is down it says so.
    await expect(page.getByText("Allowance unavailable. Checking uses no AI calls.")).toBeVisible();
    service.down = false;
    await button("Check allowance").click();
    await expect(page.getByText(left)).toBeVisible();
    await page.getByLabel("Question", { exact: true }).fill("Another question");
    await expect(button("Ask")).toBeEnabled();
    expect(service.checks).toBe(2);
    expect(questions).toHaveLength(1);
    expect(votes).toHaveLength(0);
    await button("Clear chat and switch to Replay").click();
    await expect(page.getByText("Recorded Gemini answer")).toBeVisible();
    expect(questions).toHaveLength(1);
  });
}

test("beta timeout opens verified source quotes without generating an answer", { tag: "@live" }, async ({ page, baseURL }) => {
  const { button, questions, votes } = await betaPage(page, baseURL!, "quotes");
  await button("Both pages").click();
  await button("Check allowance").click();
  await expect(page.getByText("3 calls left")).toBeVisible();
  await button("Ask").click();
  await expect(page.getByText("Source quotes only")).toBeVisible();
  await expect(page.getByText("0 calls left")).toBeVisible();
  await expect(page.getByText(/too little for another question/)).toBeVisible();
  await expect(page.locator("blockquote")).toHaveCount(2);
  await expect(page.getByText(/Retrieved excerpt/)).toHaveCount(0);
  await button("See quote in context · Handling Errors").click();
  await expect(page.locator("mark")).toContainText("RequestValidationError");
  await page.goBack();
  await expect(page.locator("mark")).toHaveCount(0);
  await page.goForward();
  await expect(page.locator("mark")).toContainText("RequestValidationError");
  await page.keyboard.press("Escape");
  await expect(button("Helpful")).toHaveCount(0);
  await button("Clear chat and switch to Replay").click();
  await expect(page.getByText("Recorded Gemini answer")).toBeVisible();
  await page.goForward();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page).toHaveURL(/\/chat\/$/);
  await expect(page.getByText("Source quotes only")).toHaveCount(0);
  expect(questions).toHaveLength(1);
  expect(votes).toHaveLength(0);
});

test("individual beta codes bind ratings to a completed live response", { tag: "@live" }, async ({ page, baseURL }) => {
  const { field, button, questions, votes } = await betaPage(page, baseURL!, "answer");
  await button("Streaming only").click();
  await expect(page.getByLabel("Handling Errors")).not.toBeChecked();
  await button("Both pages").click();
  await expect(page.getByLabel("Handling Errors")).toBeChecked();
  await expect(button("Both pages")).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByLabel("Question", { exact: true })).toHaveValue(sample.question);
  expect(questions).toHaveLength(0);
  await button("Ask").click();
  await page.getByRole("button", { name: /Open citation 2/ }).click();
  await expect(page.locator("mark")).toContainText("RequestValidationError");
  await page.keyboard.press("Escape");
  await button("Helpful").click();
  await button("Yes").click();
  await button("Save feedback").click();
  await expect(page.getByText(/Could not save/)).toBeVisible();
  await button("Save feedback").click();
  await expect(page.getByText("Feedback saved")).toBeVisible();
  await button("Edit rating").click();
  await button("Not helpful").click();
  await button("Unsure").click();
  await button("Save feedback").click();
  await expect(page.getByText("Feedback saved")).toBeVisible();
  const request_id = sample.both[0]!.request_id;
  const original = { request_id, helpful: true, supported: true };
  expect(votes).toEqual([original, original, { request_id, helpful: false, supported: null }]);
  expect(questions).toHaveLength(1);
  expect(questions[0]!.document_ids).toEqual(["server-sent-events", "handling-errors"]);
  await field.fill("c".repeat(43));
  await expect(page.getByRole("article", { name: "Live turn" })).toHaveCount(0);
  await page.getByRole("tab", { name: "Replay" }).click();
  await expect(button("Helpful")).toHaveCount(0);
});

test("streaming-only beta task omits error handling and permits rating the refusal", { tag: "@live" }, async ({ page, baseURL }) => {
  const { button, questions, votes } = await betaPage(page, baseURL!, "abstain");
  await button("Streaming only").click();
  await expect(page.getByText("1 of 20 selected")).toBeVisible();
  await button("Ask").click();
  await expect(page.getByText("Missing evidence")).toBeVisible();
  await expect(page.getByRole("article")).not.toContainText("RequestValidationError");
  await button("Helpful").click();
  await expect(page.getByRole("group", { name: "Citation support" })).toHaveCount(0);
  await button("Save feedback").click();
  await expect(page.getByText(/Could not save/)).toBeVisible();
  expect(questions).toHaveLength(1);
  expect(questions[0]!.document_ids).toEqual(["server-sent-events"]);
  expect(votes).toEqual([{ request_id: sample.streaming[0]!.request_id, helpful: true, supported: null }]);
});

for (const [outcome, message] of [
  ["timeout", /timed out while writing the answer/],
  ["gradeTimeout", /evidence check timed out/],
  ["grader", /couldn't verify the evidence/],
  ["quota", /quota is unavailable/],
] as const) {
  test(`beta ${outcome} leaves excerpts available without a retry or rating`, { tag: "@live" }, async ({ page, baseURL }) => {
    const { button, questions, votes } = await betaPage(page, baseURL!, outcome);
    await button("Both pages").click();
    await button("Ask").click();
    await expect(page.getByText(message)).toBeVisible();
    if (outcome === "grader") {
      const turn = page.getByRole("article", { name: "Live turn" });
      await expect(turn).toContainText("without another AI call");
      await expect(turn).toContainText("daily allowance");
      await expect(turn.getByText("Missing evidence")).toHaveCount(0);
      await expect(turn.getByRole("button", { name: /Open citation/ })).toHaveCount(0);
    }
    await page.getByText(/Retrieved excerpt · Handling Errors/).first().click();
    await expect(page.locator(".passage:visible")).toContainText("RequestValidationError");
    await expect(button("Helpful")).toHaveCount(0);
    expect(votes).toHaveLength(0);
    expect(questions).toHaveLength(1);
  });
}

if (process.env.SOURCEBOUND_E2E_REPLAY === "1") {
  test("public site has no live mode and sends no requests off the page", async ({ page, baseURL }) => {
    const unexpected: string[] = [];
    await page.route("**/*", route => {
      const request = route.request();
      const url = new URL(request.url());
      if (["GET", "HEAD"].includes(request.method()) && url.origin === baseURL &&
          !/^\/(api\/|ready|health)/.test(url.pathname)) return route.continue();
      unexpected.push(request.url());
      return route.abort();
    });
    await page.goto("/");
    await expect(page.getByRole("link", { name: "Ask live" })).toHaveCount(0);
    await page.getByRole("link", { name: "Try the demo" }).click();
    await expect(page.locator("h1")).toHaveText("Demo");
    await expect(page.getByText("Recorded Gemini answer")).toBeVisible();
    await expect(page.getByRole("tab", { name: "Live" })).toHaveCount(0);
    await expect(page.getByRole("textbox")).toHaveCount(0);
    await page.goto("/sources/");
    await expect(page.getByRole("tab", { name: "Live" })).toHaveCount(0);
    expect(unexpected).toEqual([]);
  });
}

test("unavailable API leaves the recorded example usable", { tag: "@live" }, async ({ page }) => {
  await page.route(api + "/**", route => route.abort());
  await page.goto("/chat/");
  await page.getByRole("tab", { name: "Live" }).click();
  await expect(page.getByRole("status")).toContainText("unavailable");
  await page.getByRole("tab", { name: "Replay" }).click();
  await expect(page.getByRole("button", { name: /Open citation 1/ })).toBeVisible();
});

if (process.env.SOURCEBOUND_E2E_LOCAL === "1") {
  test("real fixture API answers then refuses after removing the error page", { tag: "@live" }, async ({ page }) => {
    await page.goto("/");
    await page.getByRole("link", { name: "Ask live" }).click();
    await expect(page.getByText("2 of 20 selected")).toBeVisible();
    await page.getByRole("button", { name: "Use example question" }).click();
    const send = page.getByRole("button", { name: "Ask", exact: true });
    await send.click();
    const live = page.getByRole("article");
    await expect(live.first()).toContainText("RequestValidationError");
    await expect(live.first()).toContainText("Live API · fixture response");
    await page.getByLabel("Handling Errors").uncheck();
    await page.getByRole("textbox").fill(sample.question);
    await send.click();
    await expect(live.last()).toContainText("invalid request bodies");
    await expect(live.last()).not.toContainText("RequestValidationError");
    await live.first().getByRole("button", { name: /Open citation 2/ }).click();
    await expect(page.locator("mark")).toContainText("RequestValidationError");
  });
}
