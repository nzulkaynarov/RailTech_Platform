import { fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderAt, setupCalcTests, signIn } from "../../test/calcKit";

setupCalcTests();

const NUMBER = "ЗВ-2026-193";

async function row(email: string) {
  signIn(email);
  renderAt("/dashboard/queue");
  const title = await screen.findByText(`Начать расчёт по заявке ${NUMBER}`);
  const found = title.closest("li");
  if (!found) throw new Error("no queue row");
  return within(found);
}

describe("«Задачи» · «Взять расчёт» свободной зоны (ZONE-EXEC-1)", () => {
  it("строка даёт взять расчёт и открыть его; после нажатия открывается расчёт заявки", async () => {
    const line = await row("engineer@demo.example");
    expect(line.getByRole("link", { name: /Открыть/ })).toBeVisible();
    fireEvent.click(line.getByRole("button", { name: /Взять расчёт/ }));
    expect(
      await screen.findByRole("heading", { level: 1, name: `Расчёт по заявке ${NUMBER}` }),
    ).toBeVisible();
    expect(await screen.findByText("Расчёт ваш")).toBeVisible();
  });
});
