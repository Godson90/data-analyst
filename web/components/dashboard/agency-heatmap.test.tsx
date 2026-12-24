import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { AgencyHeatmap } from "./agency-heatmap";

afterEach(cleanup);

describe("<AgencyHeatmap>", () => {
  it("renders each agency label in the same row as its own cells, with full rule headers", () => {
    render(
      <AgencyHeatmap
        rows={[
          { agency: "DOT", rule_id: "DUP_PAY", count: 1, amount: "5.00" },
          { agency: "DHS", rule_id: "EXCL_MATCH", count: 1, amount: "9.00" },
        ]}
      />,
    );
    const rows = screen.getAllByRole("row");
    expect(rows).toHaveLength(3); // header + two agencies
    const header = within(rows[0]).getAllByRole("columnheader");
    expect(header.map((h) => h.textContent?.replace(/\u200b/g, ""))).toEqual(["", "DUP_PAY", "EXCL_MATCH"].map((t) => t));
    for (const row of rows.slice(1)) {
      const label = within(row).getByRole("rowheader");
      const cells = within(row).getAllByRole("cell");
      expect(cells).toHaveLength(2);
      for (const c of cells) expect(c.getAttribute("data-agency")).toBe(label.getAttribute("data-agency"));
    }
    expect(within(rows[1]).getByRole("rowheader").textContent).toBe("DHS");
    expect(within(rows[1]).getByText("$9.00")).toBeTruthy();
  });
});
