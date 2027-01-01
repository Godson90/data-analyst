/**
 * No Content Security Policy violation anywhere the workbench runs, and the headers are present.
 * The normal e2e run covers the dev policy. To check the production policy, build first and then
 * serve the build instead of `next dev` (APP_ENV=dev is set only so the dev sign-in works):
 *
 *   cd web && npm run build
 *   DATABASE_URL=postgresql://audit:audit@127.0.0.1:5433/audit_test E2E_WEB=start npx playwright test csp.spec.ts --project=desktop
 */
import { expect, openFirstOpenCase, switchUser, test } from "./helpers";

test("no CSP violations on the main pages, a case, the audit log and the theme toggle", async ({ page }) => {
  const violations: string[] = [];
  await page.addInitScript(() => {
    (window as unknown as { __csp: string[] }).__csp = [];
    document.addEventListener("securitypolicyviolation", (e) => {
      (window as unknown as { __csp: string[] }).__csp.push(`${e.violatedDirective} ${e.blockedURI} ${e.sourceFile}:${e.lineNumber}`);
    });
  });
  page.on("console", (m) => {
    if (/content security policy|violates the following/i.test(m.text())) violations.push(`console: ${m.text().slice(0, 400)}`);
  });
  const collect = async () => {
    violations.push(...(await page.evaluate(() => (window as unknown as { __csp?: string[] }).__csp ?? [])));
  };

  const res = await page.goto("/");
  const headers = res!.headers();
  expect(headers["content-security-policy"]).toMatch(/script-src 'self' 'nonce-[^']+' 'strict-dynamic'/);
  expect(headers["x-content-type-options"]).toBe("nosniff");
  expect(headers["referrer-policy"]).toBe("no-referrer");
  expect(headers["cross-origin-opener-policy"]).toBe("same-origin");
  expect(headers["x-powered-by"]).toBeUndefined();
  await collect();

  await page.goto("/cases");
  await expect(page.locator("main")).toBeVisible();
  await collect();

  await openFirstOpenCase(page);
  await expect(page.locator("main")).toBeVisible();
  await collect();

  await switchUser(page, "supervisor-1");
  await page.goto("/audit");
  await expect(page.locator("main")).toBeVisible();
  await collect();

  const toggle = page.getByRole("button", { name: "Toggle theme" });
  const html = page.locator("html");
  const before = await html.getAttribute("class");
  await expect(async () => {
    await toggle.click();
    expect(await html.getAttribute("class")).not.toBe(before);
  }).toPass({ timeout: 15_000 });
  await page.reload();
  await collect();

  expect(violations).toEqual([]);
});

test("the nonce is fresh on every request and the health route needs no session", async ({ request }) => {
  const nonce = async () => /'nonce-([^']+)'/.exec((await request.get("/")).headers()["content-security-policy"])![1];
  expect(await nonce()).not.toBe(await nonce());
  const health = await request.get("/healthz");
  expect(health.status()).toBe(200);
  expect(await health.text()).toBe("ok");
});
