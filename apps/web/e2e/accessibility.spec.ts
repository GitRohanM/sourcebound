import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

const routes = ["/", "/chat/", "/sources/", "/benchmarks/", "/architecture/", "/about/"];

// Automated rules find only some barriers. The other tests cover ones found by hand.
async function scan(page: Page, state: string) {
  const { violations } = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"]).analyze();
  expect(violations.map(v => v.id + " · " + v.nodes.map(n => n.target.join(" ")).join(", ")), state).toEqual([]);
}

test("every page passes the automated accessibility rules", async ({ page }) => {
  for (const route of routes) {
    await page.goto(route, { waitUntil: "networkidle" });
    await scan(page, route);
  }
});

test("menus, panels and expanded content pass the automated accessibility rules", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("tab", { name: "Declined" }).click();
  await scan(page, "declined example");
  const menu = page.getByRole("button", { name: "Menu" });
  if (await menu.isVisible()) {
    await menu.click();
    await scan(page, "open menu");
  }
  await page.goto("/chat/");
  await page.getByRole("button", { name: /Open citation 1/ }).click();
  await expect(page.getByRole("dialog").locator("mark")).toBeVisible();
  await scan(page, "citation panel");
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "See what changes when you remove a page" }).click();
  await scan(page, "scripted example");
  await page.goto("/benchmarks/", { waitUntil: "networkidle" });
  for (const summary of await page.locator("details > summary").all()) await summary.click();
  await expect(page.locator(".recharts-bar")).toHaveCount(4);
  await scan(page, "expanded results");
  await page.goto("/sources/");
  await page.getByRole("searchbox").fill("CORS");
  await scan(page, "source search");
});

test("selected items stay visible in high contrast mode", async ({ page }) => {
  await page.emulateMedia({ forcedColors: "active" });
  // Computed styles still report the original colors here, so compare what is really drawn.
  const background = async (selector: string) => {
    const image = await page.locator(selector).first().screenshot();
    return page.evaluate(async source => {
      const picture = new Image();
      picture.src = "data:image/png;base64," + source;
      await picture.decode();
      const canvas = Object.assign(document.createElement("canvas"), { width: picture.width, height: picture.height });
      const context = canvas.getContext("2d")!;
      context.drawImage(picture, 0, 0);
      return [...context.getImageData(Math.round(picture.width * .03), Math.round(picture.height / 2), 1, 1).data].join();
    }, image.toString("base64"));
  };
  await page.goto("/");
  expect(await background('[role="tab"][data-state="active"]')).not.toBe(await background('[role="tab"][data-state="inactive"]'));
  await page.goto("/chat/");
  expect(await background(".questions [aria-current]")).not.toBe(await background(".questions button:not([aria-current])"));
  await page.goto("/architecture/");
  expect(await background(".steps [aria-current]")).not.toBe(await background(".steps li button:not([aria-current])"));
});

test("pages fit a 320 pixel screen, which matches 400% zoom", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  for (const route of routes) {
    await page.goto(route, { waitUntil: "networkidle" });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), route).toBeLessThanOrEqual(0);
  }
});

test("links that open a new tab say so", async ({ page }) => {
  for (const route of routes) {
    await page.goto(route);
    // The long source index explains this once above the list instead of on every link.
    const silent = await page.locator('a[target="_blank"]:not(.index li a)').evaluateAll(links =>
      links.map(link => link.textContent ?? "").filter(text => !text.includes("opens in a new tab")));
    expect(silent, route).toEqual([]);
  }
  await page.goto("/sources/");
  await expect(page.getByText("open the FastAPI docs in a new tab")).toBeVisible();
});
