import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { expect, test } from "vitest";

import { ToggleRow } from "./FormParts";

function Pair() {
  const [first, setFirst] = useState(false);
  const [second, setSecond] = useState(false);
  return (
    <ToggleRow
      items={[
        {
          key: "first",
          label: "Первое действие",
          open: first,
          onToggle: setFirst,
          content: <input aria-label="Первое поле" />,
        },
        {
          key: "second",
          label: "Второе действие",
          open: second,
          onToggle: setSecond,
          content: <input aria-label="Второе поле" />,
        },
      ]}
    />
  );
}

const button = (name: string) => screen.getByRole("button", { name });
const field = (name: string) => screen.getByRole("textbox", { name });

test("ToggleRow: открыта одна форма, кнопка открытой формы отмечена", () => {
  render(<Pair />);
  fireEvent.click(button("Первое действие"));
  expect(button("Первое действие")).toHaveClass("pf-fp-toggle-open");
  fireEvent.click(button("Второе действие"));
  expect(button("Первое действие")).toHaveAttribute("aria-expanded", "false");
  expect(button("Первое действие")).not.toHaveClass("pf-fp-toggle-open");
  expect(button("Второе действие")).toHaveAttribute("aria-expanded", "true");
  expect(screen.queryByRole("textbox", { name: "Первое поле" })).not.toBeInTheDocument();
  expect(field("Второе поле")).toBeVisible();
});

test("ToggleRow: введённое переживает переключение и закрытие", () => {
  render(<Pair />);
  fireEvent.click(button("Первое действие"));
  fireEvent.change(field("Первое поле"), { target: { value: "платёжка по почте" } });
  fireEvent.click(button("Второе действие"));
  fireEvent.click(button("Первое действие"));
  expect(field("Первое поле")).toHaveValue("платёжка по почте");
  fireEvent.click(button("Первое действие"));
  fireEvent.click(button("Первое действие"));
  expect(field("Первое поле")).toHaveValue("платёжка по почте");
});
