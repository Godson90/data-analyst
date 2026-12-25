import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useListKeys } from "./use-list-keys";

afterEach(cleanup);

function Harness({ onOpen }: { onOpen: (i: number) => void }) {
  const { rowProps } = useListKeys({ count: 3, onOpen });
  return (
    <div>
      <input aria-label="search" />
      <button type="button">Sort</button>
      {[0, 1, 2].map((i) => (
        <div key={i} data-testid={`row-${i}`} {...rowProps(i)} />
      ))}
    </div>
  );
}

const selected = () =>
  [0, 1, 2].filter((i) => screen.getByTestId(`row-${i}`).getAttribute("aria-selected") === "true");
const press = (target: Element | Window, name: string) => fireEvent.keyDown(target, { key: name });

describe("useListKeys", () => {
  it("moves with j/k, clamps at both ends, and opens with Enter", () => {
    const onOpen = vi.fn();
    render(<Harness onOpen={onOpen} />);
    press(window, "j");
    expect(selected()).toEqual([0]);
    press(window, "j");
    press(window, "j");
    press(window, "j");
    expect(selected()).toEqual([2]);
    press(window, "k");
    expect(selected()).toEqual([1]);
    press(window, "k");
    press(window, "k");
    expect(selected()).toEqual([0]);
    press(window, "Enter");
    expect(onOpen).toHaveBeenCalledWith(0);
  });

  it("ignores keys typed inside an input", () => {
    const onOpen = vi.fn();
    render(<Harness onOpen={onOpen} />);
    press(screen.getByLabelText("search"), "j");
    press(screen.getByLabelText("search"), "Enter");
    expect(selected()).toEqual([]);
    expect(onOpen).not.toHaveBeenCalled();
  });

  it("leaves Enter to a focused button", () => {
    const onOpen = vi.fn();
    render(<Harness onOpen={onOpen} />);
    press(window, "j");
    press(screen.getByRole("button", { name: "Sort" }), "Enter");
    expect(onOpen).not.toHaveBeenCalled();
    press(window, "Enter");
    expect(onOpen).toHaveBeenCalledWith(0);
  });
});
