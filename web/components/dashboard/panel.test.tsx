import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Panel } from "./panel";

afterEach(cleanup);

function Boom(): never {
  throw new Error("API returned 503");
}

describe("<Panel>", () => {
  it("shows an inline error when its child throws, and sibling panels still render", () => {
    const spy = vi.spyOn(console, "error").mockImplementation(() => {});
    render(
      <>
        <Panel title="Broken">
          <Boom />
        </Panel>
        <Panel title="Healthy">
          <p>healthy body</p>
        </Panel>
      </>,
    );
    spy.mockRestore();
    expect(screen.getByText("This panel couldn't load. Other data is unaffected.")).toBeTruthy();
    expect(screen.getByText("Broken")).toBeTruthy();
    expect(screen.getByText("healthy body")).toBeTruthy();
    expect(screen.getAllByRole("alert")).toHaveLength(1);
  });

  it("renders the error state when the error prop is set", () => {
    render(
      <Panel title="Flagged" error>
        <p>never shown</p>
      </Panel>,
    );
    expect(screen.getByText(/couldn't load/)).toBeTruthy();
    expect(screen.queryByText("never shown")).toBeNull();
  });
});
