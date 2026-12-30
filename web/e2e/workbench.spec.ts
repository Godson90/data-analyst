import { readFileSync } from "node:fs";

import {
  actWithReason,
  answerIndependence,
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
  const toast = await actWithReason(page, "c");
  await expect(toast).toContainText("Confirmed");
  await expect(toast.getByRole("button", { name: "Undo" })).toBeVisible();
  await answerIndependence(page); // the first change to a case asks for the statement, then resends
  await reloadAfterUndoWindow(page);
  await expect(statePill(page, "Confirmed")).toBeVisible();
});

test("undo cancels the action", async ({ page }) => {
  await openFirstOpenCase(page);
  const toast = await actWithReason(page, "f");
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
  await answerIndependence(page);
  await reloadAfterUndoWindow(page);
  await expect(statePill(page, "Not an exception")).toBeVisible();
});

test("evidence highlights matching fields", async ({ page }) => {
  await openFirstOpenCase(page, { rule: "DUP_PAY" });
  const hits = page.locator("[data-match]:visible");
  expect(await hits.count()).toBeGreaterThanOrEqual(2);
});

/** Approve the referral on the open case page: the reason dialog, then the undo window. */
async function approveReferral(page: import("@playwright/test").Page, reason: string) {
  await page.getByRole("button", { name: "Approve referral" }).click();
  const dialog = page.getByRole("dialog", { name: "Approve referral" });
  await dialog.getByLabel("Reason").fill(reason);
  await dialog.getByRole("button", { name: "Approve referral" }).click();
}

test("two-person rule visible", async ({ page }) => {
  await switchUser(page, "supervisor-1");
  const path = await openFirstOpenCase(page, { path: "/cases" });
  await actWithReason(page, "c");
  await answerIndependence(page);
  await reloadAfterUndoWindow(page);
  await expect(statePill(page, "Confirmed")).toBeVisible();

  const approve = page.getByRole("button", { name: "Approve referral" });
  await expect(approve).toBeDisabled();
  await approve.locator("..").hover();
  await expect(page.locator('[data-slot="tooltip-content"]')).toContainText(
    "You confirmed this case; another supervisor must approve the referral",
  );

  // Another supervisor gives the first sign-off; the case then awaits a second.
  await switchUser(page, "supervisor-2");
  await page.goto(path);
  await approveReferral(page, "Workpapers reviewed; evidence supports referral");
  await answerIndependence(page);
  await reloadAfterUndoWindow(page);
  await expect(statePill(page, "Awaiting second sign-off")).toBeVisible();
});

test("referral needs two distinct supervisors", async ({ page }) => {
  const path = await openFirstOpenCase(page);
  await actWithReason(page, "c");
  await answerIndependence(page);
  await reloadAfterUndoWindow(page);
  await expect(statePill(page, "Confirmed")).toBeVisible();

  await switchUser(page, "supervisor-1");
  await page.goto(path);
  await approveReferral(page, "First review: evidence supports referral");
  await answerIndependence(page);
  await reloadAfterUndoWindow(page);
  await expect(statePill(page, "Awaiting second sign-off")).toBeVisible();
  const approve = page.getByRole("button", { name: "Approve referral" });
  await expect(approve).toBeDisabled();
  await approve.locator("..").hover();
  await expect(page.locator('[data-slot="tooltip-content"]')).toContainText(
    "You gave the first sign-off; a second supervisor must approve the referral",
  );

  await switchUser(page, "supervisor-2");
  await page.goto(path);
  await expect(page.getByText("Awaiting second sign-off", { exact: true }).last()).toBeVisible();
  await approveReferral(page, "Second review: concur with referral");
  await answerIndependence(page);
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
  const toast = await actWithReason(page, "c");
  await expect(toast).toContainText("Confirmed");
  await page.getByRole("link", { name: "Dashboard" }).locator("visible=true").first().click();
  await page.waitForURL((u) => u.pathname === "/");
  await answerIndependence(page); // the flushed action asks for the statement on the dashboard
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
  await actWithReason(page, "c");
  await answerIndependence(page);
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
  await expect(page.getByRole("button", { name: "Copy AI draft" })).toBeVisible();
  // A payment citation chip scrolls to its evidence row and marks it.
  const chip = page.getByRole("button", { name: /^Payment P/ }).first();
  await expect(chip).toBeVisible();
  const paymentId = (await chip.textContent())!.replace(/^Payment /, "").trim();
  const row = page.locator(`[id="payment-${paymentId}"]`);
  await expect(row).toHaveCount(1);
  await chip.click();
  await expect(row).toHaveAttribute("data-cited", "true");
  await expect(row).toBeInViewport();
});

test("reviewer verifies a claim, edits the workpaper and exports the case", async ({ page }) => {
  await openFirstOpenCase(page);
  // The case may already have a dossier from an earlier test; generate one only if it does not.
  const generate = page.getByRole("button", { name: "Generate dossier" });
  if (await generate.isVisible()) await generate.click();
  await expect(page.getByRole("button", { name: "Re-run" })).toBeVisible({ timeout: 45_000 });

  // Verify the first claim: the first change asks for the independence statement, then saves.
  const verify = page.getByRole("group", { name: "Verify this claim" }).first();
  await verify.getByRole("button", { name: "Disagree" }).click();
  await page.getByLabel("Verification note").first().fill("Invoice date on the PDF differs from the ledger");
  await page.getByRole("button", { name: "Save verification" }).first().click();
  await answerIndependence(page);
  await expect(page.getByRole("list", { name: "Verifications" }).first()).toContainText("Disagree");

  // The workpaper tab: labelled AI draft, an edit saved as version 1, and the diff.
  await page.getByRole("tab", { name: "Workpaper" }).click();
  await expect(page.getByText("AI-drafted, verify before relying").first()).toBeVisible();
  const editor = page.getByLabel("Your workpaper");
  await editor.fill(`${await editor.inputValue()}\nReviewer: tied payment to remittance.`);
  await page.getByRole("button", { name: "Save version" }).click();
  await expect(page.getByText(/^Version 1 · /)).toBeVisible();
  await expect(page.getByText("+Reviewer: tied payment to remittance.")).toBeVisible();

  // Export downloads the workpaper PDF, and the evidence bundle zip, through the same-origin route.
  let download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export workpaper (PDF)" }).click();
  const pdf = await download;
  expect(pdf.suggestedFilename()).toMatch(/^case-[0-9a-f]{12}-\d{8}T\d{6}Z\.pdf$/);
  expect(readFileSync((await pdf.path())!).subarray(0, 5).toString()).toBe("%PDF-");
  download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Evidence bundle (.zip)" }).click();
  expect((await download).suggestedFilename()).toMatch(/^case-[0-9a-f]{12}-\d{8}T\d{6}Z\.zip$/);

  // Leave the case out of "Open": its statement is recorded now, so later tests that take the
  // first open case and expect the independence dialog would not see one.
  await page.getByRole("button", { name: /^Follow-up/ }).click();
  const followUp = page.getByRole("dialog", { name: "Mark for follow-up" });
  await followUp.getByLabel("Reason").fill("Awaiting the vendor's remittance copy");
  await followUp.getByRole("button", { name: "Mark for follow-up" }).click();
  await reloadAfterUndoWindow(page);
  await expect(statePill(page, "Needs follow up")).toBeVisible();
});
