import { describe, expect, it } from "vitest";
import { outcomeLabel } from "./audit";

describe("outcomeLabel", () => {
  it.each([
    [{ outcome: 200 }, "OK (200)", true],
    [{ outcome: 403 }, "Denied (403)", false],
    [{ outcome: 404 }, "Not found (404)", false],
    [{ outcome: 401 }, "Unauthorized (401)", false],
    [{ outcome: 422 }, "422", false],
    [{ outcome: "auth_failed" }, "Auth failed", true],
    [{}, "Recorded", true],
  ])("%j -> %s", (detail, text, ok) => {
    expect(outcomeLabel(detail)).toEqual({ text, ok });
  });
});
