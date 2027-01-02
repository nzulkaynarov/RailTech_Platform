import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { endSession } from "../../mocks/mockSession";
import i18n from "../../shared/i18n";
import { renderApp, signInAs } from "../../test/renderApp";
import { setViewportWidth } from "../../test/viewport";

beforeEach(() => {
  window.localStorage.clear();
  setViewportWidth(1440);
  void i18n.changeLanguage("ru");
});
afterEach(() => {
  endSession();
});

describe("Профиль · ссылка для календаря", () => {
  it("браузер не дал скопировать — ссылка выделена, «скопирована» нет", async () => {
    const original = Object.getOwnPropertyDescriptor(navigator, "clipboard");
    const writeText = vi.fn().mockRejectedValue(new Error("denied"));
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    try {
      signInAs("manager@demo.example");
      renderApp("/me?part=notifications");
      const block = await screen.findByTestId("profile-calendar-link");
      const get = await within(block).findByRole("button", { name: "Получить ссылку" });
      await waitFor(() => {
        expect(get).toBeEnabled();
      });
      fireEvent.click(get);
      const field = await within(block).findByLabelText<HTMLInputElement>("Ссылка для календаря");

      fireEvent.click(within(block).getByRole("button", { name: "Копировать" }));

      expect(
        await screen.findByText("Не удалось скопировать — выделите и скопируйте вручную"),
      ).toBeInTheDocument();
      expect(writeText).toHaveBeenCalledWith(field.value);
      expect(field.selectionStart).toBe(0);
      expect(field.selectionEnd).toBe(field.value.length);
      expect(screen.queryByText("Ссылка скопирована")).toBeNull();
    } finally {
      if (original) Object.defineProperty(navigator, "clipboard", original);
      else Reflect.deleteProperty(navigator, "clipboard");
    }
  });

  it("выдаёт ссылку один раз, потом показывает только дату выдачи и даёт сменить", async () => {
    signInAs("manager@demo.example");
    renderApp("/me?part=notifications");

    const block = await screen.findByTestId("profile-calendar-link");
    expect(within(block).getByText("Ссылки пока нет.")).toBeVisible();
    const get = await within(block).findByRole("button", { name: "Получить ссылку" });
    await waitFor(() => {
      expect(get).toBeEnabled();
    });
    fireEvent.click(get);

    const field = await within(block).findByLabelText<HTMLInputElement>("Ссылка для календаря");
    const first = field.value;
    expect(first).toMatch(/\/api\/v1\/calendar\/.+\.ics$/);
    expect(
      within(block).getByText("Сроки обновляются, когда вы заходите в Платформу."),
    ).toBeVisible();

    // кнопка смены появляется вместе со ссылкой, пока выдача ещё завершается: нажатие на «занятую» кнопку не открывает вопрос
    const rotate = within(block).getByRole("button", { name: /Сменить ссылку/ });
    await waitFor(() => {
      expect(rotate).not.toHaveClass("ant-btn-loading");
    });
    fireEvent.click(rotate);
    // подтверждение — вторая кнопка с тем же словом: ждём само окно вопроса, иначе нажмём ту же кнопку ещё раз
    await screen.findByText("Прежняя ссылка перестанет работать. Сменить?");
    const buttons = await waitFor(() => {
      const found = screen.getAllByRole("button", { name: /Сменить ссылку/ });
      expect(found.length).toBeGreaterThan(1);
      return found;
    });
    fireEvent.click(buttons.at(-1) as HTMLElement);
    // смена — запрос к серверу: под нагрузкой прогона секунды по умолчанию не хватает
    await waitFor(
      () => {
        const next = within(block).getByLabelText<HTMLInputElement>("Ссылка для календаря").value;
        expect(next).not.toBe(first);
      },
      { timeout: 10_000 },
    );
  });
});
