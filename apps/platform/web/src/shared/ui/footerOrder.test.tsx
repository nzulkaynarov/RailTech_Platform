import { act, fireEvent, screen, within } from "@testing-library/react";
import { App } from "antd";
import { afterEach, describe, expect, it, vi } from "vitest";

import { renderUi } from "../../test/renderUi";
import { Dialog } from "./Dialog";
import { confirmFooter } from "./footerOrder";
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

function Ask() {
  const { modal } = App.useApp();
  return (
    <button
      type="button"
      onClick={() => {
        modal.confirm({
          title: "q",
          okText: "Выйти",
          cancelText: "Остаться",
          footer: confirmFooter,
        });
      }}
    >
      ask
    </button>
  );
}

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

  it("an open confirmation follows a turn of the phone", async () => {
    let wide = true;
    const listeners = new Set<() => void>();
    vi.stubGlobal("matchMedia", (query: string) => ({
      get matches() {
        return wide;
      },
      media: query,
      addEventListener: (_: string, listener: () => void) => listeners.add(listener),
      removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
      addListener: () => undefined,
      removeListener: () => undefined,
    }));
    renderUi(
      <App>
        <Ask />
      </App>,
    );
    fireEvent.click(screen.getByRole("button", { name: "ask" }));
    await screen.findByRole("dialog");
    expect(names()).toEqual(["Остаться", "Выйти"]);
    act(() => {
      wide = false;
      for (const listener of listeners) listener();
    });
    expect(names()).toEqual(["Выйти", "Остаться"]);
  });
});
