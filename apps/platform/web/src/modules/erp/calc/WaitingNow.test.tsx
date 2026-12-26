import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { patchCalcMock } from "../../../mocks/erpCalc";
import { seedCalcs } from "../../../mocks/fixtures/calc";
import { renderAt, setupCalcTests, signIn } from "../../../test/calcKit";

setupCalcTests();

const NUMBER = "ЗВ-2026-097";

async function open(email: string) {
  signIn(email);
  renderAt(`/erp/calc/${encodeURIComponent(NUMBER)}`);
  expect(
    await screen.findByRole("heading", { level: 1, name: `Расчёт по заявке ${NUMBER}` }),
  ).toBeVisible();
}

const block = () => screen.findByRole("region", { name: /Сейчас ждём/ });

describe("Расчёт · «Сейчас ждём» (REQ-WAITING)", () => {
  it("менеджер видит шаг, исполнителей зон и «Напомнить»; напоминание раз в час", async () => {
    await open("manager@demo.example");
    const card = await block();
    expect(within(card).getByText(/Сейчас ждём: Визы расчёта/)).toBeVisible();
    expect(within(card).getByText("Демо Снабженцев · товары")).toBeVisible();
    expect(within(card).getByText("Демо Инженеров · услуги")).toBeVisible();
    fireEvent.click(within(card).getByRole("button", { name: "Напомнить" }));
    await waitFor(() => {
      expect(within(card).getByText(/Напоминали/)).toBeVisible();
    });
    // час не прошёл: кнопка неактивна и названо, когда можно снова
    expect(within(card).getByRole("button", { name: "Напомнить" })).toBeDisabled();
    expect(within(card).getByText(/Снова можно в \d\d:\d\d/)).toBeVisible();
  });

  it("не ответственному заявки напоминать нельзя: кнопки нет, блок остаётся", async () => {
    await open("engineer@demo.example");
    const card = await block();
    expect(within(card).queryByRole("button", { name: "Напомнить" })).toBeNull();
  });

  it("зона без исполнителя названа одной строкой с теми, кто может взять", async () => {
    patchCalcMock(NUMBER, { assignees: [{ zone: "goods", name: "Демо Снабженцев" }] });
    await open("manager@demo.example");
    const card = await block();
    expect(
      within(card).getByText("Услуги: исполнитель не назначен. Взять могут: Демо Инженеров."),
    ).toBeVisible();
    expect(within(card).getByText("Демо Снабженцев · товары")).toBeVisible();
  });

  it("когда все визы стоят, блока нет: ход за менеджером", async () => {
    const seed = seedCalcs().find((c) => c.number === NUMBER);
    patchCalcMock(NUMBER, {
      lines: (seed?.lines ?? []).map((line) => ({
        ...line,
        visa: {
          by: "Демо",
          at: "2026-10-27T09:00:00Z",
          zone: line.kind === "service" ? ("services" as const) : ("goods" as const),
        },
      })),
    });
    await open("manager@demo.example");
    expect(screen.queryByRole("region", { name: /Сейчас ждём/ })).toBeNull();
  });
});
