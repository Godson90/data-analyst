import type { Page } from "@playwright/test";
import { UNDO_WINDOW_MS, answerIndependence, expect, test } from "./helpers";

async function menuItem(page: Page, name: RegExp) {
  await page.getByRole("button", { name: "More options" }).click();
  return page.getByRole("menuitem", { name });
}

async function switchToSupervisor(page: Page) {
  const done = page.waitForResponse((r) => r.request().method() === "POST");
  await (await menuItem(page, /Priya Nair/)).click();
  await done;
}

test("mobile: no horizontal scroll on every page", async ({ page }) => {
  await page.goto("/");
  await switchToSupervisor(page);
  await page.goto("/cases");
  await page.locator('ul[aria-label="Cases"] li:visible a').first().click();
  await page.waitForURL(/\/cases\/[0-9a-f]{64}/);
  const casePath = new URL(page.url()).pathname;

  for (const path of ["/", "/queue", "/cases", "/referrals", "/analytics", "/vendors", "/audit", casePath]) {
    await page.goto(path);
    await expect(page.locator("main").first()).toBeVisible();
    // Suspense-streamed panels must have replaced their skeletons before measuring.
    await expect(page.locator('[data-slot="skeleton"]')).toHaveCount(0);
    await expect(page.getByText(/^Loading/)).toHaveCount(0);
    await page.waitForLoadState("networkidle");
    const { scroll, inner } = await page.evaluate(() => ({
      scroll: document.documentElement.scrollWidth,
      inner: window.innerWidth,
    }));
    expect(scroll, `${path} scrollWidth ${scroll} vs innerWidth ${inner}`).toBeLessThanOrEqual(inner);
  }
});

test("mobile: theme item in the menu changes the theme", async ({ page }) => {
  await page.goto("/");
  const html = page.locator("html");
  const wasDark = await html.evaluate((el) => el.classList.contains("dark"));
  await (await menuItem(page, /Switch to (dark|light) theme/)).click();
  await expect(html).toHaveClass(wasDark ? /^(?!.*\bdark\b)/ : /\bdark\b/);
});

test("mobile: auditor confirms a case from the pinned action bar", async ({ page }) => {
  await page.goto("/queue");
  const card = page
    .locator('ul[aria-label="Cases"] li:visible')
    .filter({ has: page.getByText("Open", { exact: true }) })
    .first();
  await card.getByRole("link").click();
  await page.waitForURL(/\/cases\/[0-9a-f]{64}/);
  const confirm = page.getByRole("button", { name: /^Confirm/ });
  await expect(confirm).toBeInViewport();
  await confirm.click();
  const dialog = page.getByRole("dialog", { name: "Confirm potential exception" });
  await dialog.getByLabel("Reason").fill("Evidence reviewed; the duplicate payment is supported by the records");
  await dialog.getByRole("button", { name: "Confirm potential exception" }).click();
  await expect(page.locator("[data-sonner-toast]").first()).toContainText("Confirmed");
  await answerIndependence(page); // the first change to a case asks for the statement, then resends
  await page.waitForTimeout(UNDO_WINDOW_MS);
  await page.reload();
  await expect(page.locator("main p", { hasText: "score" }).getByText("Confirmed", { exact: true })).toBeVisible();
});
