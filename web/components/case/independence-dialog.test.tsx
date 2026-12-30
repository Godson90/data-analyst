import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

const actions = vi.hoisted(() => ({ recordIndependence: vi.fn() }));
vi.mock("@/app/actions", () => actions);

import {
  INDEPENDENCE_REQUIRED,
  IndependenceDialog,
  IndependenceProvider,
  needsIndependence,
  useIndependence,
} from "./independence-dialog";

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const ID = "b".repeat(64);
const NEEDS = { ok: false as const, status: 409, message: INDEPENDENCE_REQUIRED };

describe("needsIndependence", () => {
  it("is true only for the API's 409 independence answer", () => {
    expect(needsIndependence(NEEDS)).toBe(true);
    expect(needsIndependence({ ok: false, status: 409, message: "Transition not allowed from the current state" })).toBe(false);
    expect(needsIndependence({ ok: true })).toBe(false);
  });
});

describe("<IndependenceDialog>", () => {
  it("records the statement and the parties checked, one per line", async () => {
    actions.recordIndependence.mockResolvedValue({ ok: true, case: {} });
    const onDone = vi.fn();
    render(<IndependenceDialog open caseId={ID} partiesRequired onDone={onDone} />);
    const dialog = screen.getByRole("dialog", { name: "Independence statement" });
    const submit = within(dialog).getByRole("button", { name: "Record statement" }) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    await userEvent.type(within(dialog).getByLabelText("Statement"), "I have no relationship with these parties.");
    expect(submit.disabled).toBe(true); // parties are required for this case
    await userEvent.type(within(dialog).getByLabelText(/Parties checked/), "Vendor V00001\n\n  Employee E0001  ");
    expect(submit.disabled).toBe(false);
    await userEvent.click(submit);
    expect(actions.recordIndependence).toHaveBeenCalledWith(ID, "I have no relationship with these parties.", [
      "Vendor V00001",
      "Employee E0001",
    ]);
    await waitFor(() => expect(onDone).toHaveBeenCalledWith(true));
  });

  it("treats an already-recorded statement as done", async () => {
    actions.recordIndependence.mockResolvedValue({ ok: false, status: 409, message: "Independence statement already recorded" });
    const onDone = vi.fn();
    render(<IndependenceDialog open caseId={ID} onDone={onDone} />);
    await userEvent.type(screen.getByLabelText("Statement"), "No relationship.");
    await userEvent.click(screen.getByRole("button", { name: "Record statement" }));
    await waitFor(() => expect(onDone).toHaveBeenCalledWith(true));
  });

  it("shows the API's message and stays open when the statement is refused", async () => {
    actions.recordIndependence.mockResolvedValue({ ok: false, status: 422, message: "List the parties checked for this kind of case" });
    const onDone = vi.fn();
    render(<IndependenceDialog open caseId={ID} onDone={onDone} />);
    await userEvent.type(screen.getByLabelText("Statement"), "No relationship.");
    await userEvent.click(screen.getByRole("button", { name: "Record statement" }));
    expect(await screen.findByRole("alert")).toHaveProperty("textContent", "List the parties checked for this kind of case");
    expect(onDone).not.toHaveBeenCalled();
  });

  it("Cancel reports that nothing was recorded", async () => {
    const onDone = vi.fn();
    render(<IndependenceDialog open caseId={ID} onDone={onDone} />);
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onDone).toHaveBeenCalledWith(false);
    expect(actions.recordIndependence).not.toHaveBeenCalled();
  });
});

function Harness({ call }: { call: () => Promise<{ ok: boolean; status?: number; message?: string }> }) {
  const withIndependence = useIndependence();
  const [out, setOut] = useState("");
  return (
    <>
      <button type="button" onClick={async () => setOut(JSON.stringify(await withIndependence(ID, call)))}>
        Act
      </button>
      <output>{out}</output>
    </>
  );
}

describe("<IndependenceProvider>", () => {
  it("on the API's 409 asks for the statement, then retries the action once", async () => {
    actions.recordIndependence.mockResolvedValue({ ok: true, case: {} });
    const call = vi.fn().mockResolvedValueOnce(NEEDS).mockResolvedValueOnce({ ok: true });
    render(
      <IndependenceProvider>
        <Harness call={call} />
      </IndependenceProvider>,
    );
    await userEvent.click(screen.getByRole("button", { name: "Act" }));
    const dialog = await screen.findByRole("dialog", { name: "Independence statement" });
    await userEvent.type(within(dialog).getByLabelText("Statement"), "No relationship.");
    await userEvent.click(within(dialog).getByRole("button", { name: "Record statement" }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe('{"ok":true}'));
    expect(call).toHaveBeenCalledTimes(2);
  });

  it("returns the refusal without a retry when the dialog is cancelled", async () => {
    const call = vi.fn().mockResolvedValue(NEEDS);
    render(
      <IndependenceProvider>
        <Harness call={call} />
      </IndependenceProvider>,
    );
    await userEvent.click(screen.getByRole("button", { name: "Act" }));
    await userEvent.click(await screen.findByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toContain(INDEPENDENCE_REQUIRED));
    expect(call).toHaveBeenCalledTimes(1);
  });

  it("does not prompt for any other result", async () => {
    const call = vi.fn().mockResolvedValue({ ok: false, status: 403, message: "Forbidden" });
    render(
      <IndependenceProvider>
        <Harness call={call} />
      </IndependenceProvider>,
    );
    await userEvent.click(screen.getByRole("button", { name: "Act" }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toContain("Forbidden"));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
