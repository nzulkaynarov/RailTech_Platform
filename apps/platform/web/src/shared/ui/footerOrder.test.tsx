import { screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { renderUi } from "../../test/renderUi";
import { Dialog } from "./Dialog";
import { FormSheet } from "./FormSheet";

function phone(yes: boolean) {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: !yes,
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
    addListener: () => undefined,
    removeListener: () => undefined,
  }));
}

const names = () =>
  within(screen.getByRole("dialog"))
    .getAllByRole("button")
    .map((button) => button.textContent)
    .filter(Boolean);

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("SIGN-NEXT-2: the order of footer buttons is the order of the markup", () => {
  it.each([
    [false, ["Отмена", "Вернуть", "Подписать"]],
    [true, ["Подписать", "Вернуть", "Отмена"]],
  ])("form panel, phone: %s", (isPhone, expected) => {
    phone(isPhone);
    renderUi(
      <FormSheet
        layer="drawer"
        title="t"
        submitLabel="Подписать"
        secondary={<button type="button">Вернуть</button>}
        onCancel={() => undefined}
      >
        body
      </FormSheet>,
    );
    expect(names()).toEqual(expected);
  });

  it.each([
    [false, ["Отмена", "Подписать"]],
    [true, ["Подписать", "Отмена"]],
  ])("dialog, phone: %s", (isPhone, expected) => {
    phone(isPhone);
    renderUi(<Dialog title="t" okLabel="Подписать" onCancel={() => undefined} />);
    expect(names()).toEqual(expected);
  });
});
