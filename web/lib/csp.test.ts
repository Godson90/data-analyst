import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { buildCsp, EMPTY_STYLE_HASH, SONNER_STYLE_HASH } from "./csp";

const PROD = (n: string) =>
  `default-src 'self'; script-src 'self' 'nonce-${n}' 'strict-dynamic'; style-src 'self' 'nonce-${n}' '${SONNER_STYLE_HASH}' '${EMPTY_STYLE_HASH}'; style-src-attr 'unsafe-inline'; ` +
  "img-src 'self' blob: data:; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; " +
  "form-action 'self' https://login.microsoftonline.com; frame-ancestors 'none'; upgrade-insecure-requests";

describe("buildCsp", () => {
  it("pins the exact production policy", () => {
    expect(buildCsp("abc123==", { dev: false })).toBe(PROD("abc123=="));
  });
  it("in dev adds unsafe-eval to script-src, allows inline styles for Next's dev overlay and drops upgrade-insecure-requests", () => {
    const dev = buildCsp("n", { dev: true });
    expect(dev).toBe(
      PROD("n")
        .replace("'strict-dynamic';", "'strict-dynamic' 'unsafe-eval';")
        .replace(/style-src 'self'[^;]*;/, "style-src 'self' 'unsafe-inline';")
        .replace("; upgrade-insecure-requests", ""),
    );
  });
  it("allows sonner's injected stylesheet by the hash of the text the installed version injects", () => {
    const src = readFileSync("node_modules/sonner/dist/index.mjs", "utf8");
    const css = JSON.parse(/__insertCSS\(("(?:[^"\\]|\\.)*")\)/.exec(src)![1]) as string;
    expect(`sha256-${createHash("sha256").update(css).digest("base64")}`).toBe(SONNER_STYLE_HASH);
  });
  it("the empty-style hash is the hash of the empty string", () => {
    expect(`sha256-${createHash("sha256").update("").digest("base64")}`).toBe(EMPTY_STYLE_HASH);
  });
  it("never allows inline scripts, or inline <style> elements, without the nonce", () => {
    const csp = buildCsp("n", { dev: false });
    expect(csp.replace("style-src-attr 'unsafe-inline'", "")).not.toContain("unsafe-inline");
  });
});
