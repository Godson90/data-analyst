import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

import type { CaseSummary } from "@/lib/api";
import { CaseCards } from "./case-cards";

const ID = "cdbb69" + "0".repeat(58);
const OTHER = "aa1122" + "0".repeat(58);
const make = (case_id: string): CaseSummary => ({
  case_id,
  rule_id: "DUP_PAY",
  rule_version: "1",
  domain: "payments",
  evidence_ids: [],
  reason: "Potential duplicate payment",
  confirmed_by: null,
  referred_by: null,
  vendor_name: null,
  entity_key: "V-1001",
  state: "open",
  score: 0.91,
  amount_at_risk: "8043.92",
  assignees: [],
});

beforeAll(() => {
  Element.prototype.scrollIntoView ??= () => {};
  // The list only answers J/K while shown; jsdom has no layout, so say it is.
  HTMLElement.prototype.getClientRects = function () {
    return [{}] as unknown as DOMRectList;
  };
});
afterEach(() => {
  cleanup();
  push.mockReset();
});

describe("CaseCards", () => {
  it("shows the full short id, amount and state, as one link to the case", () => {
    render(<CaseCards cases={[make(ID)]} />);
    const link = screen.getByRole("link");
    expect(link.getAttribute("href")).toBe(`/cases/${ID}`);
    expect(link.textContent).toContain("AUD-CDBB69");
    expect(link.textContent).toContain("$8,043.92");
    expect(link.textContent).toContain("Open");
    expect(link.textContent).toContain("DUP_PAY");
    expect(link.textContent).toContain("0.91");
    expect(screen.getAllByRole("link")).toHaveLength(1);
  });

  it("moves the highlight with J and K, and Enter opens it", () => {
    render(<CaseCards cases={[make(ID), make(OTHER)]} />);
    const items = screen.getAllByRole("listitem");
    fireEvent.keyDown(window, { key: "j" });
    expect(items[0].getAttribute("aria-selected")).toBe("true");
    fireEvent.keyDown(window, { key: "j" });
    expect(items[1].getAttribute("aria-selected")).toBe("true");
    expect(items[0].getAttribute("aria-selected")).toBe("false");
    fireEvent.keyDown(window, { key: "k" });
    expect(items[0].getAttribute("aria-selected")).toBe("true");
    fireEvent.keyDown(window, { key: "Enter" });
    expect(push).toHaveBeenCalledWith(`/cases/${ID}`);
  });
});
