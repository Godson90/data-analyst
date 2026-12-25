import { expect, test } from "@playwright/test";
import { contrastOf, openFirstOpenCase } from "./helpers";

const MIN = 4.5; // WCAG AA, normal text (all sampled text here is small)

for (const theme of ["light", "dark"] as const) {
  test(`contrast spot check (${theme})`, async ({ page }) => {
    await page.addInitScript((t) => localStorage.setItem("theme", t), theme);
    await page.goto("/queue");
    await expect(page.locator("html")).toHaveClass(theme === "dark" ? /\bdark\b/ : /^(?!.*\bdark\b)/);

    const ratios: Record<string, number> = {};
    ratios["body text (case link)"] = await contrastOf(page.locator("table:visible tbody tr td a").first());
    ratios["muted text (rule id)"] = await contrastOf(page.locator("table:visible tbody tr td.text-muted-foreground").first());
    const badges = page.locator("table:visible tbody tr [data-slot='badge']");
    const seen = new Set<string>();
    for (let i = 0; i < Math.min(await badges.count(), 60); i++) {
      const b = badges.nth(i);
      const label = (await b.innerText()).trim();
      if (seen.has(label)) continue;
      seen.add(label);
      ratios[`state pill (${label})`] = await contrastOf(b);
    }

    await openFirstOpenCase(page, { rule: "DUP_PAY" });
    ratios["amber evidence highlight"] = await contrastOf(page.locator("[data-match]:visible"));
    ratios["muted text (banner)"] = await contrastOf(page.locator("[role=note] p"));

    console.log(`CONTRAST ${theme}: ${JSON.stringify(ratios, (_, v) => (typeof v === "number" ? Number(v.toFixed(2)) : v))}`);
    for (const [name, ratio] of Object.entries(ratios)) {
      expect(ratio, `${theme} ${name}`).toBeGreaterThanOrEqual(MIN);
    }
  });
}
