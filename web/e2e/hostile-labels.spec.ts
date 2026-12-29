import { expect, openFirstOpenCase, test } from "./helpers";

/**
 * A dossier whose citation fields are attacker-shaped (as a manipulated model could return).
 * The panel's same-origin poll is answered with this fixture, so the real rendering path runs.
 */
const PAYLOADS = [
  "<img src=x onerror=alert(1)>",
  "javascript:alert(1)",
  '" onmouseover="alert(1)',
  "D00001\u202Egpj.exe",
  "X".repeat(10_000),
];

function hostileDossier() {
  const citations = PAYLOADS.flatMap((bad) => [
    { source_type: "document", source_id: bad, page: 1, quote: bad },
    { source_type: "payment", source_id: bad, page: null, quote: bad },
    { source_type: bad, source_id: bad, page: bad, quote: bad },
    { source_type: "vendor", source_id: "V00001", page: null, quote: bad },
  ]);
  const now = new Date().toISOString();
  return {
    run: { run_id: "r-hostile", status: "succeeded", current_step: null, error: null, created_at: now, updated_at: now },
    dossier: {
      run_id: "r-hostile",
      created_at: now,
      workpaper_md: "# Synthetic workpaper",
      sections: [
        {
          name: "Summary",
          placeholder: null,
          claims: [{ id: "c1", text: "A claim with hostile citations.", citations, status: "supported", checked: true, verifications: [] }],
        },
      ],
    },
  };
}

test("hostile citation fields render as safe chip text with no payload in any attribute", async ({ page }) => {
  const dialogs: string[] = [];
  page.on("dialog", (d) => {
    dialogs.push(d.message());
    void d.dismiss();
  });
  await openFirstOpenCase(page);
  await page.route("**/api/cases/*/dossier", (route) =>
    route.request().method() === "GET" ? route.fulfill({ json: hostileDossier() }) : route.continue(),
  );
  // Either button starts a run and the poll; the poll is answered with the fixture.
  await page.getByRole("button", { name: /^(Generate dossier|Re-run)$/ }).click();
  await expect(page.getByText("A claim with hostile citations.")).toBeVisible({ timeout: 20_000 });

  const chips = page.getByRole("group", { name: "Citations" }).locator("a, button, span[tabindex]");
  const texts = (await chips.allInnerTexts()).map((t) => t.trim());
  const expected = PAYLOADS.flatMap(() => ["Document invalid id p.1", "Payment invalid id", "source invalid id", "Vendor V00001"]);
  expect(texts).toEqual(expected);

  // Hover and focus every chip: no handler or injected attribute may fire.
  for (const chip of await chips.all()) {
    await chip.hover();
    await chip.focus();
  }
  const found = await page.evaluate((payloads) => {
    const hits: string[] = [];
    for (const el of document.querySelectorAll("main *")) {
      for (const a of el.attributes) {
        if (payloads.some((p) => a.value.includes(p.slice(0, 24)))) hits.push(`${el.tagName}[${a.name}]`);
      }
      if (/^on/i.test(el.getAttribute("onmouseover") ?? "") || el.hasAttribute("onerror")) hits.push(el.tagName);
    }
    return { hits, imgs: document.querySelectorAll("main img").length, text: document.querySelector("main")!.textContent ?? "" };
  }, PAYLOADS);
  expect(found.hits).toEqual([]);
  expect(found.imgs).toBe(0);
  for (const p of PAYLOADS) expect(found.text.includes(p.slice(0, 24))).toBe(false);
  expect(await page.locator("main a[href^='javascript']").count()).toBe(0);
  expect(dialogs).toEqual([]);
});
