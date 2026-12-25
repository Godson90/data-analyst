import { expect, type Locator, type Page } from "@playwright/test";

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
