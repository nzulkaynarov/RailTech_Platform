import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { usePanelsStore } from "../../../app/shell/panelsStore";
import { resetFeedMocks } from "../../../mocks/feedHandlers";
import { endSession } from "../../../mocks/mockSession";
import { resetTicketsMock } from "../../../mocks/ticketsStore";
import i18n from "../../../shared/i18n";
import { renderApp, signInAs } from "../../../test/renderApp";
import { setViewportWidth } from "../../../test/viewport";

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  usePanelsStore.setState({ entries: {} });
  setViewportWidth(1440);
  void i18n.changeLanguage("ru");
  resetFeedMocks();
  resetTicketsMock();
});
afterEach(() => {
  cleanup();
  endSession();
});

const MAIL = "/admin/dictionaries?list=doc%3Amail-types";
const ERP = "/admin/dictionaries?list=currencies";

describe("Справочники файлом: загрузка — окно «Импорт» (IMPORT-DICT-1, ADR-0034)", () => {
  it("«Загрузить» у справочника ERP открывает окно «Импорт» с шаблоном этого справочника, прежнего разбора файла нет", async () => {
    signInAs("admin@demo.example");
    renderApp(ERP);
    expect(await screen.findByRole("button", { name: "Скачать" })).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Загрузить" }));
    const dialog = await screen.findByRole("dialog", { name: "Импорт" });
    expect(within(dialog).getByRole("button", { name: "Скачать шаблон xlsx" })).toBeInTheDocument();
    // выбор файла в окне — это загрузка в реестр импортов, а не проверка на экране справочников
    expect(within(dialog).getByText("Документы → Импорт")).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: /загрузка файла/ })).toBeNull();
  });

  it("у справочников EDS и CRM кнопки загрузки нет (только «Скачать»), а не серая", async () => {
    signInAs("admin@demo.example");
    renderApp(MAIL);
    expect(await screen.findByRole("button", { name: "Скачать" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Загрузить" })).toBeNull();
  });
});
