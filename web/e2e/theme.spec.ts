import { expect, test } from "./helpers";

// With nothing stored, the workbench follows the operating system's light/dark preference.
for (const scheme of ["light", "dark"] as const) {
  test(`a new browser follows the system ${scheme} preference`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto("/");
    await expect(page.locator("html")).toHaveClass(scheme === "dark" ? /\bdark\b/ : /^(?!.*\bdark\b)/);
  });
}

test("an explicit choice survives a reload; switching back follows the system again", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/");
  const html = page.locator("html");
  await expect(html).not.toHaveClass(/\bdark\b/);
  const toggle = page.getByRole("button", { name: "Toggle theme" });
  await expect(async () => {
    await toggle.click();
    await expect(html).toHaveClass(/\bdark\b/, { timeout: 1_500 });
  }).toPass({ timeout: 15_000 });
  await page.reload();
  await expect(html).toHaveClass(/\bdark\b/);
  await toggle.click();
  await expect(html).not.toHaveClass(/\bdark\b/);
  expect(await page.evaluate(() => localStorage.getItem("theme"))).toBe("system");
});
