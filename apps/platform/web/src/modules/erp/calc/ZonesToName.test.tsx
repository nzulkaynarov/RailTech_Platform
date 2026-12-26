import { fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { patchCalcMock } from "../../../mocks/erpCalc";
import { renderAt, setupCalcTests, signIn } from "../../../test/calcKit";

setupCalcTests();

const NUMBER = "ЗВ-2026-097";

// ZONE-EXEC-1: строка колокольчика «нужен исполнитель» ведёт в окно «Задание» заявки — действие есть и там.
async function panel(email: string) {
  patchCalcMock(NUMBER, { lines: [], assignees: [] });
  signIn(email);
  renderAt(`/erp/requests?request=${encodeURIComponent(NUMBER)}&panel=open&tab=task`);
  return within(await screen.findByRole("tabpanel"));
}

describe("«Задание» заявки · свободная зона", () => {
  it("держатель права зоны берёт расчёт прямо из окна", async () => {
    const task = await panel("engineer@demo.example");
    fireEvent.click(await task.findByRole("button", { name: "Взять расчёт: Услуги" }));
    expect(await screen.findByText("Расчёт ваш: Услуги.")).toBeVisible();
  });

  it("тот, кто назначает, выбирает исполнителя в том же окне", async () => {
    const task = await panel("supply@demo.example");
    fireEvent.click(await task.findByRole("button", { name: "Назначить исполнителя: Услуги" }));
    expect(await task.findByRole("combobox", { name: "Сотрудник" })).toBeVisible();
  });

  it("окно говорит правду о заявке без строк: ждут исполнителя, а не «Не нужна»", async () => {
    const task = await panel("manager@demo.example");
    expect(
      await task.findByText("Услуги: исполнитель не назначен. Взять могут: Демо Инженеров."),
    ).toBeVisible();
    expect(task.queryByText("Не нужна")).toBeNull();
    expect(task.getAllByText("Строк пока нет").length).toBeGreaterThan(0);
  });
});
