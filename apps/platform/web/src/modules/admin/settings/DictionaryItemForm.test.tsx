import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { usePanelsStore } from "../../../app/shell/panelsStore";
import { readDictionaries, resetDictionariesMock } from "../../../mocks/dictionaries";
import { resetFeedMocks } from "../../../mocks/feedHandlers";
import { resetLetterIntakeMock } from "../../../mocks/letterIntake";
import { endSession } from "../../../mocks/mockSession";
import { resetTicketsMock } from "../../../mocks/ticketsStore";
import i18n from "../../../shared/i18n";
import { pickRowAction } from "../../../test/rowActions";
import { renderApp, signInAs } from "../../../test/renderApp";
import { setViewportWidth } from "../../../test/viewport";

// DICT-FORM-STALE-1: форма значения справочника всегда показывает значения своей строки.

const TAX = "Требование или уведомление ГНК";
const BANK = "Письмо банка";

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  usePanelsStore.setState({ entries: {} });
  setViewportWidth(1440);
  void i18n.changeLanguage("ru");
  resetFeedMocks();
  resetTicketsMock();
  resetDictionariesMock();
  resetLetterIntakeMock();
});
afterEach(() => {
  cleanup();
  endSession();
});

async function open() {
  signInAs("admin@demo.example");
  renderApp("/admin/docflow");
  await screen.findByRole("heading", { level: 1, name: "Справочники" });
}

async function edit(name: string) {
  const cell = await screen.findByText(name, { selector: "b" });
  await pickRowAction(name, "Изменить", cell.closest("tr") as HTMLElement);
  return screen.findByRole("region", { name: "Изменить значение" });
}

const ruName = (form: HTMLElement) =>
  within(form).getByRole<HTMLInputElement>("textbox", { name: "Название по-русски" });
const urgent = (form: HTMLElement) =>
  within(form).getByRole<HTMLInputElement>("checkbox", { name: "Срочный" });
async function closeForm() {
  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
  await waitFor(() => {
    expect(screen.queryByRole("region", { name: "Изменить значение" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Новое значение" })).toBeNull();
  });
}
/** Название в форме — значение ждём: при смене строки без закрытия форма пересоздаётся на следующем кадре. */
async function expectName(value: string) {
  await waitFor(() => {
    const box = screen.getByRole<HTMLInputElement>("textbox", { name: "Название по-русски" });
    expect(box.value).toBe(value);
  });
}

async function startAdd() {
  fireEvent.click(await screen.findByRole("button", { name: "Добавить значение" }));
  return screen.findByRole("region", { name: "Новое значение" });
}

describe("Справочники: форма значения не тащит значения прошлой строки", () => {
  it("A → закрыть → B", async () => {
    await open();
    let form = await edit(TAX);
    expect(ruName(form).value).toBe(TAX);
    expect(urgent(form).checked).toBe(true);
    await closeForm();
    form = await edit(BANK);
    expect(ruName(form).value).toBe(BANK);
    expect(urgent(form).checked).toBe(false);
  });

  it("A → B без закрытия", async () => {
    await open();
    await edit(TAX);
    await edit(BANK);
    await expectName(BANK);
    expect(urgent(screen.getByRole("region", { name: "Изменить значение" })).checked).toBe(false);
  });

  it("набранное в A без сохранения не переезжает в B", async () => {
    await open();
    const form = await edit(TAX);
    fireEvent.change(ruName(form), { target: { value: "Набрано, не сохранено" } });
    await closeForm();
    const next = await edit(BANK);
    expect(ruName(next).value).toBe(BANK);
    expect(urgent(next).checked).toBe(false);
  });

  it("«Добавить» после «Изменить» — пустая форма с умолчаниями, и наоборот", async () => {
    await open();
    await edit(TAX);
    await closeForm();
    let form = await startAdd();
    expect(ruName(form).value).toBe("");
    expect(urgent(form).checked).toBe(false);
    await closeForm();
    form = await edit(BANK);
    expect(ruName(form).value).toBe(BANK);
  });

  it("A → сохранить → B показывает B", async () => {
    await open();
    let form = await edit(TAX);
    fireEvent.click(within(form).getByRole("button", { name: "Сохранить" }));
    await waitFor(() => {
      expect(screen.queryByRole("region", { name: "Изменить значение" })).toBeNull();
    });
    form = await edit(BANK);
    expect(ruName(form).value).toBe(BANK);
    expect(urgent(form).checked).toBe(false);
  });

  it("смена справочника и возврат", async () => {
    await open();
    await edit(TAX);
    await closeForm();
    const { chooseOption } = await import("../../../test/fields");
    await chooseOption(
      await screen.findByRole("combobox", { name: "Справочники по разделам" }),
      "Способы получения",
    );
    const cell = await screen.findByText("Почта", { selector: "b" });
    await pickRowAction("Почта", "Изменить", cell.closest("tr") as HTMLElement);
    const form = await screen.findByRole("region", { name: "Изменить значение" });
    expect(ruName(form).value).toBe("Почта");
  });

  it("PATCH после A → закрыть → B и смены флажка уходит с названием и признаками B", async () => {
    await open();
    await edit(TAX);
    await closeForm();
    const form = await edit(BANK);
    const before = readDictionaries()["letter-kinds"].find((i) => i.code === "bank");
    fireEvent.click(urgent(form));
    fireEvent.click(within(form).getByRole("button", { name: "Сохранить" }));
    await waitFor(() => {
      expect(readDictionaries()["letter-kinds"].find((i) => i.code === "bank")?.attrs.urgent).toBe(
        true,
      );
    });
    const after = readDictionaries()["letter-kinds"].find((i) => i.code === "bank");
    expect(after?.name).toEqual(before?.name);
    expect(after?.attrs).toEqual({ ...before?.attrs, urgent: true });
    const tax = readDictionaries()["letter-kinds"].find((i) => i.code === "tax_notice");
    expect(tax?.attrs.due_days).toBe(3);
  });

  it("набранное переживает смену ширины окна для той же строки", async () => {
    await open();
    const form = await edit(BANK);
    fireEvent.change(ruName(form), { target: { value: "Банк — набрано" } });
    setViewportWidth(390);
    await expectName("Банк — набрано");
    setViewportWidth(1440);
    await expectName("Банк — набрано");
  });
});
