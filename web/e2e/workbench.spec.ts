
import {
  expect,
  openFirstOpenCase,
  pressUntil,
  reloadAfterUndoWindow,
  statePill,
  switchUser,
  tableRows,
  test,
} from "./helpers";

test("auditor sees greeting, KPIs and only own cases", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText("Dana").first()).toBeVisible();
  await expect(page.getByText("Amount at risk").first()).toBeVisible();
  await page.goto("/queue");
  await expect(page.getByText(/of 24 cases/)).toBeVisible();
  await expect(tableRows(page)).toHaveCount(24); // one page: the page size is larger than 24
});

test("auditor confirms a case with undo window", async ({ page }) => {
  await openFirstOpenCase(page);
  const toast = page.locator("[data-sonner-toast]").first();
  await pressUntil(page, "c", toast);
  await expect(toast).toContainText("Confirmed");
  await expect(toast.getByRole("button", { name: "Undo" })).toBeVisible();
  await reloadAfterUndoWindow(page);
  await expect(statePill(page, "Confirmed")).toBeVisible();
});

test("undo cancels the action", async ({ page }) => {
  await openFirstOpenCase(page);
  const toast = page.locator("[data-sonner-toast]").first();
  await pressUntil(page, "f", toast);
  await expect(toast).toContainText("Marked for follow-up");
  await toast.getByRole("button", { name: "Undo" }).click();
  await page.waitForTimeout(6_000); // past what would have been the send
  await page.reload();
  await expect(statePill(page, "Open")).toBeVisible();
});

test("dismiss requires a reason", async ({ page }) => {
  await openFirstOpenCase(page);
  const dialog = page.getByRole("dialog");
  await pressUntil(page, "d", dialog);
  const submit = dialog.getByRole("button", { name: "Mark not an exception" });
  await expect(submit).toBeDisabled();
  await dialog.getByLabel("Reason").fill("Duplicate was a reissued invoice, verified with the vendor");
  await expect(submit).toBeEnabled();
  await submit.click();
  await reloadAfterUndoWindow(page);
  await expect(statePill(page, "Not an exception")).toBeVisible();
});

test("evidence highlights matching fields", async ({ page }) => {
  await openFirstOpenCase(page, { rule: "DUP_PAY" });
  const hits = page.locator("[data-match]:visible");
  expect(await hits.count()).toBeGreaterThanOrEqual(2);
});

test("two-person rule visible", async ({ page }) => {
  await switchUser(page, "supervisor-1");
  const path = await openFirstOpenCase(page, { path: "/cases" });
  await pressUntil(page, "c", page.locator("[data-sonner-toast]").first());
  await reloadAfterUndoWindow(page);
  await expect(statePill(page, "Confirmed")).toBeVisible();

  const approve = page.getByRole("button", { name: "Approve referral" });
  await expect(approve).toBeDisabled();
  await approve.locator("..").hover();
  await expect(page.locator('[data-slot="tooltip-content"]')).toContainText(
    "You confirmed this case; another supervisor must approve the referral",
  );

  await switchUser(page, "supervisor-2");
  await page.goto(path);
  await page.getByRole("button", { name: "Approve referral" }).click();
  await reloadAfterUndoWindow(page);
  await expect(statePill(page, "Referral approved")).toBeVisible();
});

test("other auditor cannot open the case", async ({ page, expectNotFound }) => {
  const path = await openFirstOpenCase(page);
  await switchUser(page, "auditor-2");
  expectNotFound(path);
  const res = await page.goto(path);
  expect(res?.status()).toBe(404);
  await expect(page.getByText("This page could not be found")).toBeVisible();
});

test("note is saved and shown in timeline", async ({ page }) => {
  await openFirstOpenCase(page);
  const text = `Called the vendor, awaiting remittance copy ${Date.now()}`;
  await page.getByLabel("New note").fill(text);
  await page.getByRole("button", { name: "Add note" }).click();
  await expect(page.getByText(text)).toBeVisible();
  await expect(page.getByText(/Note added/)).toBeVisible();
  await page.reload();
  await expect(page.getByText(text)).toBeVisible();
});

test("command palette jumps to a case", async ({ page }) => {
  await page.goto("/queue");
  const label = (await tableRows(page).first().getByRole("link").innerText()).split(" · ")[0];
  const search = page.getByPlaceholder("Search cases, vendors, rules…");
  await pressUntil(page, "/", search);
  await search.fill(label);
  await page.getByRole("option").filter({ hasText: label }).first().click();
  await page.waitForURL(/\/cases\/[0-9a-f]{64}/);
  await expect(page.getByRole("heading", { level: 1, name: /^Potential / })).toBeVisible();
});

test("navigating away sends a pending action at once", async ({ page }) => {
  const dialogs: string[] = [];
  page.on("dialog", (d) => {
    dialogs.push(d.message());
    void d.dismiss();
  });
  const path = await openFirstOpenCase(page);
  const toast = page.locator("[data-sonner-toast]").first();
  await pressUntil(page, "c", toast);
  await expect(toast).toContainText("Confirmed");
  await page.getByRole("link", { name: "Dashboard" }).locator("visible=true").first().click();
  await page.waitForURL((u) => u.pathname === "/");
  await expect(page.locator("[data-sonner-toast]")).toHaveCount(0);
  await page.reload(); // nothing unsent, so no leave-page prompt
  await page.goto(path);
  await expect(statePill(page, "Confirmed")).toBeVisible();
  expect(dialogs, "leave-page prompts").toEqual([]);
});

test("audit log shows chain verified for supervisor", async ({ page }) => {
  await switchUser(page, "supervisor-1");
  await page.goto("/audit");
  await expect(page.getByText("Chain verified ✓")).toBeVisible();
});

test("audit log defaults to Changes and All reveals reads", async ({ page }) => {
  await switchUser(page, "supervisor-1");
  await openFirstOpenCase(page, { path: "/cases" });
  const toast = page.locator("[data-sonner-toast]").first();
  await pressUntil(page, "c", toast);
  await reloadAfterUndoWindow(page);
  await page.goto("/audit");
  await expect(tableRows(page).filter({ hasText: "Disposition" }).first()).toBeVisible();
  await expect(tableRows(page).filter({ hasText: "Read case" })).toHaveCount(0);
  await page.getByRole("link", { name: "All", exact: true }).click();
  await page.waitForURL(/kind=all/);
  await expect(tableRows(page).filter({ hasText: "Read case" }).first()).toBeVisible();
});

test("dossier generates with the scripted provider and shows the banner", async ({ page }) => {
  await openFirstOpenCase(page);
  await page.getByRole("button", { name: "Generate dossier" }).click();
  await expect(page.getByText("AI-drafted from the records below. Verify before relying on it.")).toBeVisible({
    timeout: 45_000,
  });
  await expect(page.getByRole("button", { name: "Re-run" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Copy workpaper" })).toBeVisible();
  // A payment citation chip scrolls to its evidence row and marks it.
  const chip = page.getByRole("button", { name: /^payment payment:/ }).first();
  await expect(chip).toBeVisible();
  const sourceId = (await chip.textContent())!.replace(/^payment /, "").trim();
  const row = page.locator(`[id="payment-${sourceId.replace(/^payment:/, "")}"]`);
  await expect(row).toHaveCount(1);
  await chip.click();
  await expect(row).toHaveAttribute("data-cited", "true");
  await expect(row).toBeInViewport();
});
