import { expect, test as base, type Locator, type Page } from "@playwright/test";

/** Genuine dev-only noise that may be ignored; each entry must say why. Nothing else is allowed. */
const ALLOWED: RegExp[] = [
  // React 19 dev-only warning about next-themes' inline theme script (next-themes 0.4.6 renders a <script>
  // in a client provider). The script is server-rendered and does run (the theme applies before paint),
  // and the warning does not occur in production builds. Remove when next-themes ships the fix.
  /^console\.error: Encountered a script tag while rendering React component/,
];

/** Document paths of deliberate 404 navigations in the running test (workers run one test at a time). */
const expectedNotFound = new Set<string>();

/**
 * `test` with a gate: any uncaught page error, console error, or hydration warning
 * seen during a test fails it.
 */
export const test = base.extend<{ errorGate: void; expectNotFound: (path: string) => void }>({
  /**
   * Declare a deliberate 404 navigation: the browser's "Failed to load resource ... 404" console error
   * is allowed only for that document path, in that test.
   */
  expectNotFound: async ({}, use) => {
    // eslint-disable-next-line react-hooks/rules-of-hooks -- Playwright's `use`, not React's
    await use((path) => expectedNotFound.add(path));
    expectedNotFound.clear();
  },
  errorGate: [
    async ({ page }, use) => {
      const seen: string[] = [];
      page.on("pageerror", (e) => seen.push(`pageerror: ${e.message}`));
      page.on("console", (m) => {
        const text = m.text();
        if (m.type() === "error" || (m.type() === "warning" && /hydrat/i.test(text))) {
          if (/status of 404/.test(text) && expectedNotFound.has(new URL(m.location().url || "http://x").pathname)) return;
          seen.push(`console.${m.type()}: ${text.slice(0, 600)}`);
        }
      });
      await use();
      expect(seen.filter((s) => !ALLOWED.some((re) => re.test(s))), "page/console errors").toEqual([]);
    },
    { auto: true },
  ],
});

export { expect };

/** The undo window is 5 s; this waits it out with a margin. */
export const UNDO_WINDOW_MS = 6_000;

export type DevUser = "auditor-1" | "auditor-2" | "supervisor-1" | "supervisor-2";

/** Desktop only: the header's dev switcher. */
export async function switchUser(page: Page, user: DevUser) {
  if (page.url() === "about:blank") await page.goto("/");
  const select = page.getByRole("combobox", { name: /Act as user/ });
  const done = page.waitForResponse((r) => r.request().method() === "POST");
  await select.selectOption(user);
  await done;
  await expect(select).toHaveValue(user);
}

/** Rows of whichever table layout is on screen. */
export const tableRows = (page: Page): Locator => page.locator("table:visible tbody tr");

/** Open the first case in `path` that is still Open (optionally of one rule) and return its URL path. */
export async function openFirstOpenCase(page: Page, opts: { path?: string; rule?: string } = {}): Promise<string> {
  await page.goto(opts.path ?? "/queue");
  let rows = tableRows(page).filter({ has: page.getByText("Open", { exact: true }) });
  if (opts.rule) rows = rows.filter({ hasText: opts.rule });
  await rows.first().getByRole("link").click();
  await page.waitForURL(/\/cases\/[0-9a-f]{64}/);
  return new URL(page.url()).pathname;
}

/** The state pill in a case's header line. */
export const statePill = (page: Page, label: string): Locator =>
  page.locator("main p", { hasText: "score" }).getByText(label, { exact: true });

export async function reloadAfterUndoWindow(page: Page) {
  await page.waitForTimeout(UNDO_WINDOW_MS);
  await page.reload();
}

/** Resolve any CSS colour to sRGB and mix layers, then return the WCAG contrast ratio of text against its background. */
export async function contrastOf(locator: Locator): Promise<number> {
  return locator.first().evaluate((el) => {
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 1;
    const ctx = canvas.getContext("2d", { willReadFrequently: true })!;
    const rgba = (css: string): [number, number, number, number] => {
      ctx.clearRect(0, 0, 1, 1);
      ctx.fillStyle = "#000";
      ctx.fillStyle = css;
      ctx.fillRect(0, 0, 1, 1);
      const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data;
      return [r, g, b, a / 255];
    };
    const over = (top: number[], bottom: number[]) => {
      const a = top[3] + bottom[3] * (1 - top[3]);
      return [0, 1, 2].map((i) => (top[i] * top[3] + bottom[i] * bottom[3] * (1 - top[3])) / (a || 1)).concat(a);
    };
    // Backgrounds from the element up to the root, composited over white.
    const layers: number[][] = [];
    for (let n: Element | null = el; n; n = n.parentElement) {
      const bg = rgba(getComputedStyle(n).backgroundColor);
      if (bg[3] > 0) layers.push(bg);
    }
    let bg: number[] = [255, 255, 255, 1];
    for (const layer of layers.reverse()) bg = over(layer, bg);
    const fg = over(rgba(getComputedStyle(el).color), bg);
    const lum = (c: number[]) => {
      const [r, g, b] = c.slice(0, 3).map((v) => {
        const s = v / 255;
        return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
      });
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const [hi, lo] = [lum(fg), lum(bg)].sort((a, b) => b - a);
    return (hi + 0.05) / (lo + 0.05);
  });
}

/**
 * Press a shortcut until `expected` shows. Keys are handled by window listeners that exist only
 * after hydration, and nothing on the page says when that has happened, so a too-early press is retried.
 */
export async function pressUntil(page: Page, key: string, expected: Locator) {
  await expect(async () => {
    await page.keyboard.press(key);
    await expect(expected).toBeVisible({ timeout: 1_500 });
  }).toPass({ timeout: 15_000 });
}

const REASON_DIALOGS = {
  c: { title: "Confirm potential exception", reason: "Evidence reviewed; the duplicate payment is supported by the records" },
  f: { title: "Mark for follow-up", reason: "Awaiting the vendor's remittance copy" },
} as const;

/**
 * Confirm (C) or mark for follow-up (F) with a typed reason: press the shortcut until its reason box
 * opens, type the reason and submit. Returns the undo toast that then shows.
 */
export async function actWithReason(page: Page, key: "c" | "f", reason?: string) {
  const { title, reason: fallback } = REASON_DIALOGS[key];
  const dialog = page.getByRole("dialog", { name: title });
  await pressUntil(page, key, dialog);
  await dialog.getByLabel("Reason").fill(reason ?? fallback);
  await dialog.getByRole("button", { name: title }).click();
  const toast = page.locator("[data-sonner-toast]").first();
  await expect(toast).toBeVisible();
  return toast;
}

/**
 * Answer the independence dialog that opens on the first change a user makes to a case (the API
 * answers 409 until a statement is recorded; the action is then sent again). Parties are always
 * listed so vendor–employee cases pass too.
 */
export async function answerIndependence(page: Page) {
  const dialog = page.getByRole("dialog", { name: "Independence statement" });
  await expect(dialog).toBeVisible({ timeout: 20_000 });
  await dialog.getByLabel("Statement", { exact: true }).fill("I have no relationship with the parties to this case.");
  await dialog.getByLabel(/Parties checked/).fill("Vendor master record\nEmployee master record");
  await dialog.getByRole("button", { name: "Record statement" }).click();
  await expect(dialog).toBeHidden();
}
