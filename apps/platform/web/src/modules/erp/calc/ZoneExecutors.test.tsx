import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { patchCalcMock } from "../../../mocks/erpCalc";
import { renderAt, setupCalcTests, signIn } from "../../../test/calcKit";

setupCalcTests();

const NUMBER = "ЗВ-2026-097";

async function open(email: string) {
  patchCalcMock(NUMBER, { assignees: [{ zone: "goods", name: "Демо Снабженцев" }] });
  signIn(email);
  renderAt(`/erp/calc/${encodeURIComponent(NUMBER)}`);
  expect(
    await screen.findByRole("heading", { level: 1, name: `Расчёт по заявке ${NUMBER}` }),
  ).toBeVisible();
}

const block = () => screen.findByRole("region", { name: /Сейчас ждём|Исполнитель расчёта/ });
const TAKE = "Взять расчёт: Услуги";
const ASSIGN = "Назначить исполнителя: Услуги";
const SENTENCE = "Услуги: исполнитель не назначен. Взять могут: Демо Инженеров.";

describe("Расчёт · свободная зона (ZONE-EXEC-1)", () => {
  it("держателю права зоны — «Взять расчёт»; после нажатия зона его, строки свободной зоны нет", async () => {
    await open("engineer@demo.example");
    const card = await block();
    expect(within(card).getByText(SENTENCE)).toBeVisible();
    expect(within(card).queryByRole("button", { name: ASSIGN })).toBeNull();
    fireEvent.click(within(card).getByRole("button", { name: TAKE }));
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: TAKE })).toBeNull();
    });
    expect(screen.queryByText(SENTENCE)).toBeNull();
  });

  it("тому, кто назначает, — «Назначить исполнителя» с людьми от сервера", async () => {
    await open("supply@demo.example");
    const card = await block();
    expect(within(card).queryByRole("button", { name: TAKE })).toBeNull();
    fireEvent.click(within(card).getByRole("button", { name: ASSIGN }));
    const form = await screen.findByRole("region", { name: "Исполнитель расчёта: Услуги" });
    fireEvent.mouseDown(within(form).getByRole("combobox", { name: "Сотрудник" }));
    fireEvent.click(await screen.findByTitle("Демо Инженеров"));
    fireEvent.click(within(form).getByRole("button", { name: "Назначить" }));
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: ASSIGN })).toBeNull();
    });
    expect(screen.queryByText(SENTENCE)).toBeNull();
  });

  it("оба права: «Взять расчёт» главная, назначить — тихая", async () => {
    await open("all@demo.example");
    const card = await block();
    expect(within(card).getByRole("button", { name: TAKE })).toHaveClass("ant-btn-primary");
    expect(within(card).getByRole("button", { name: ASSIGN })).not.toHaveClass("ant-btn-primary");
  });

  it("без прав — только имена, кнопок нет", async () => {
    await open("manager@demo.example");
    const card = await block();
    expect(within(card).getByText(SENTENCE)).toBeVisible();
    expect(within(card).queryByRole("button", { name: TAKE })).toBeNull();
    expect(within(card).queryByRole("button", { name: ASSIGN })).toBeNull();
    // ответственный по-прежнему напоминает тем, кого ждёт
    expect(within(card).getByRole("button", { name: "Напомнить" })).toBeVisible();
  });

  it("список исполнителей отказан — «Назначить» неактивна, причина названа", async () => {
    window.localStorage.setItem("rt-pf-mock-candidates-refused", "1");
    await open("supply@demo.example");
    fireEvent.click(within(await block()).getByRole("button", { name: ASSIGN }));
    const form = await screen.findByRole("region", { name: "Исполнитель расчёта: Услуги" });
    expect(await within(form).findByRole("alert")).toBeVisible();
    expect(within(form).getByRole("button", { name: "Назначить" })).toBeDisabled();
  });

  it("окно устарело: коллега успел раньше — отказ называет его, экран перечитан", async () => {
    await open("engineer@demo.example");
    const card = await block();
    patchCalcMock(NUMBER, {
      assignees: [
        { zone: "goods", name: "Демо Снабженцев" },
        { zone: "services", name: "Демо Коллегов" },
      ],
    });
    fireEvent.click(within(card).getByRole("button", { name: TAKE }));
    expect(await screen.findByText("Расчёт этой зоны уже ведёт Демо Коллегов.")).toBeVisible();
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: TAKE })).toBeNull();
    });
  });
});
