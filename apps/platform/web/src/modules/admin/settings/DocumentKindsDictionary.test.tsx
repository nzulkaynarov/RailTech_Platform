import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { usePanelsStore } from "../../../app/shell/panelsStore";
import { readKinds, resetDocumentKinds } from "../../../mocks/documentKinds";
import { resetErpCatalog } from "../../../mocks/fixtures/erpCatalog";
import { resetFeedMocks } from "../../../mocks/feedHandlers";
import { endSession } from "../../../mocks/mockSession";
import { resetTicketsMock } from "../../../mocks/ticketsStore";
import i18n from "../../../shared/i18n";
import { pickRowAction, rowActionItems } from "../../../test/rowActions";
import { renderApp, signInAs } from "../../../test/renderApp";
import { setViewportWidth } from "../../../test/viewport";

// CATALOG-CARD-STD: виды документов товара — справочник на экране «Справочники», не Django admin.

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  usePanelsStore.setState({ entries: {} });
  setViewportWidth(1440);
  void i18n.changeLanguage("ru");
  resetFeedMocks();
  resetTicketsMock();
  resetErpCatalog();
  resetDocumentKinds();
});
afterEach(() => {
  cleanup();
  endSession();
});

async function open(email = "admin@demo.example") {
  signInAs(email);
  renderApp("/admin/dictionaries?list=doc%3Adocument-kinds");
  await screen.findByRole("heading", { level: 1, name: "Справочники" });
  await screen.findByText("Паспорт изделия", { selector: "b" });
}

const rowOf = async (name: string) =>
  (await screen.findByText(name, { selector: "b" })).closest("tr") as HTMLElement;

async function add(code: string, ru: string, flags: string[] = []) {
  fireEvent.click(await screen.findByRole("button", { name: "Добавить значение" }));
  const form = await screen.findByRole("region", { name: "Новое значение" });
  fireEvent.change(within(form).getByRole("textbox", { name: "Код" }), { target: { value: code } });
  fireEvent.change(within(form).getByRole("textbox", { name: "Название по-русски" }), {
    target: { value: ru },
  });
  for (const flag of flags) fireEvent.click(within(form).getByRole("checkbox", { name: flag }));
  fireEvent.click(within(form).getByRole("button", { name: "Сохранить" }));
  return form;
}

describe("Справочник «Виды документов товара»", () => {
  it("добавляет вид с кодом латиницей и двумя флагами; в конце списка", async () => {
    await open();
    await add("quality-cert", "Сертификат качества изготовителя", [
      "Имеет срок действия",
      "По умолчанию видно клиенту",
    ]);

    const row = await rowOf("Сертификат качества изготовителя");
    expect(row).toHaveTextContent("quality-cert");
    const stored = readKinds().at(-1);
    expect(stored).toMatchObject({
      code: "quality-cert",
      has_validity: true,
      client_visible_default: true,
      active: true,
    });
  });

  it("код латиницей в нижнем регистре: «Сертификат» вместо кода не принимается", async () => {
    await open();
    await add("Сертификат", "Другой вид");
    await waitFor(() => {
      expect(screen.getByRole("region", { name: "Новое значение" })).toBeInTheDocument();
    });
    expect(readKinds().some((k) => k.name.ru === "Другой вид")).toBe(false);
  });

  it("подсказка кода не предлагает заглавные: «строчная латиница», пример — passport", async () => {
    await open();
    fireEvent.click(await screen.findByRole("button", { name: "Добавить значение" }));
    const form = await screen.findByRole("region", { name: "Новое значение" });
    expect(
      within(form).getByText(/Строчная латиница и цифры, например passport/),
    ).toBeInTheDocument();
    expect(within(form).queryByText(/USD/)).toBeNull();
  });

  it("код не меняется: в форме правки поля «Код» нет, название и флаги правятся", async () => {
    await open();
    await pickRowAction("Паспорт изделия", "Изменить", await rowOf("Паспорт изделия"));
    const form = await screen.findByRole("region", { name: "Изменить значение" });
    expect(within(form).queryByRole("textbox", { name: "Код" })).toBeNull();
    fireEvent.change(within(form).getByRole("textbox", { name: "Название по-узбекски" }), {
      target: { value: "Pasport" },
    });
    fireEvent.click(within(form).getByRole("checkbox", { name: "Имеет срок действия" }));
    fireEvent.click(within(form).getByRole("button", { name: "Сохранить" }));
    await waitFor(() => {
      expect(readKinds().find((k) => k.code === "passport")).toMatchObject({
        name: { ru: "Паспорт изделия", uz: "Pasport", en: "Product passport" },
        has_validity: true,
      });
    });
  });

  it("скрыть и вернуть; порядок — стрелками", async () => {
    await open();
    await pickRowAction("Инструкция", "Скрыть", await rowOf("Инструкция"));
    await waitFor(async () => {
      expect(await rowOf("Инструкция")).toHaveTextContent("Скрыто");
    });
    expect(readKinds().find((k) => k.code === "manual")?.active).toBe(false);
    await pickRowAction("Инструкция", "Вернуть", await rowOf("Инструкция"));
    await waitFor(() => {
      expect(readKinds().find((k) => k.code === "manual")?.active).toBe(true);
    });
    fireEvent.click(screen.getByRole("button", { name: "Выше: Паспорт изделия" }));
    await waitFor(() => {
      const order = [...readKinds()].sort((a, b) => a.position - b.position).map((k) => k.code);
      expect(order.indexOf("passport")).toBeLessThan(order.indexOf("declaration"));
    });
  });

  it("использованный вид удалить нельзя, неиспользованный — можно", async () => {
    await open();
    // «Сертификат соответствия» стоит на документах карточки — сервер откажет; пункт «Удалить» есть у обоих
    expect(await rowActionItems("Чертёж")).toContain("Удалить");
    await pickRowAction(
      "Сертификат соответствия",
      "Удалить",
      await rowOf("Сертификат соответствия"),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Удалить" }));
    await screen.findByRole("alert");
    expect(readKinds().some((k) => k.code === "certificate")).toBe(true);

    await pickRowAction("Прочее", "Удалить", await rowOf("Прочее"));
    fireEvent.click(await screen.findByRole("button", { name: "Удалить" }));
    await waitFor(() => {
      expect(readKinds().some((k) => k.code === "other")).toBe(false);
    });
  });
});
