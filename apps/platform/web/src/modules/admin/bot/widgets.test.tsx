import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import { renderUi } from "../../../test/renderUi";
import { TimeField } from "./widgets";

function Rerendering({ commit }: { commit: (tick: () => void) => void }) {
  const [value, setValue] = useState<string | null>("09:00:00");
  const [, setTick] = useState(0);
  commit(() => {
    setTick((x) => x + 1);
  });
  return (
    <>
      <label htmlFor="from">Начало</label>
      <TimeField id="from" value={value} onChange={setValue} />
      <output hidden data-testid="value">
        {value}
      </output>
    </>
  );
}

describe("поле времени настроек", () => {
  it("набранное время не теряется, если экран перерисовался до подтверждения", async () => {
    let rerender: () => void = () => undefined;
    renderUi(
      <Rerendering
        commit={(tick) => {
          rerender = tick;
        }}
      />,
    );
    const input = screen.getByLabelText("Начало");
    fireEvent.mouseDown(input);
    act(() => {
      input.focus();
    });
    fireEvent.click(input);
    fireEvent.change(input, { target: { value: "10:30" } });
    act(rerender);
    fireEvent.keyDown(input, { key: "Enter" });
    act(() => {
      input.blur();
    });
    await waitFor(() => {
      expect(screen.getByTestId("value")).toHaveTextContent("10:30:00");
    });
    expect(input).toHaveValue("10:30");
  });
});
