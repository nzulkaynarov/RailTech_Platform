import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderAt, setupLetterTests, signIn } from "../../../test/lettersKit";

setupLetterTests();

async function openCard(email: string, number: string) {
  signIn(email);
  renderAt(`/eds/inbox/${number}`);
  expect(await screen.findByRole("heading", { level: 1, name: `Письмо ${number}` })).toBeVisible();
}

describe("EDS · возвращённое письмо подаётся повторно", () => {
  it("делопроизводитель правит тему и отправляет повторно: письмо снова ждёт резолюции, номер прежний", async () => {
    await openCard("registrar@demo.example", "ВХ-99/26");

    expect(await screen.findByText("Письмо возвращено")).toBeVisible();
    expect(
      screen.getAllByText("Уточните срок ответа и приложите запрос отправителя").length,
    ).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "Отправить повторно" }));

    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Тема"), {
      target: { value: "Новая тема письма" },
    });
    fireEvent.change(within(dialog).getByLabelText("Что исправлено"), {
      target: { value: "Добавил срок" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Отправить повторно" }));

    expect(await screen.findByText("Новая тема письма")).toBeVisible();
    expect(screen.queryByText("Письмо возвращено")).toBeNull();
    expect(screen.getByRole("heading", { level: 1, name: "Письмо ВХ-99/26" })).toBeVisible();
    cleanup();
  });

  it("у менеджера (без права регистрации) кнопки нет, причина возврата видна", async () => {
    await openCard("manager@demo.example", "ВХ-99/26");

    expect(await screen.findByText("Письмо возвращено")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Отправить повторно" })).toBeNull();
  });
});
