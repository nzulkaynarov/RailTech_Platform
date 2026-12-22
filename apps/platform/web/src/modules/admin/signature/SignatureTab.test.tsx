import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { usePanelsStore } from "../../../app/shell/panelsStore";
import { resetFeedMocks } from "../../../mocks/feedHandlers";
import { readKb, resetKb } from "../../../mocks/fixtures/kb";
import { endSession } from "../../../mocks/mockSession";
import { resetTicketsMock } from "../../../mocks/ticketsStore";
import i18n from "../../../shared/i18n";
import { renderApp, signInAs } from "../../../test/renderApp";
import { setViewportWidth } from "../../../test/viewport";
import { DEFAULT_VALUES, buildPreview, readValues, toDraft, toValues, type Sample } from "./model";

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  usePanelsStore.setState({ entries: {} });
  setViewportWidth(1440);
  void i18n.changeLanguage("ru");
  resetFeedMocks();
  resetTicketsMock();
  resetKb();
});
afterEach(() => {
  cleanup();
  endSession();
});

const PAGE = "/admin/templates?tab=signature";
const SAMPLE: Sample = {
  name: "Тест",
  position: "Менеджер",
  company: "Демо",
  companyPhone: "1",
  staffPhone: "",
  companyEmail: "c@demo.example",
  staffEmail: "s@demo.example",
  site: "demo.example",
  country: "Страна",
  cabinet: "cab.example",
};

async function set(name: string): Promise<HTMLElement> {
  return screen.findByRole("group", { name: new RegExp(`^${name}`) });
}

describe("модель подписи (SIG-2)", () => {
  it("значения по умолчанию переживают круг «экран — сервер»; не названные случаи получают набор «Остальных»", () => {
    expect(toValues(toDraft(DEFAULT_VALUES))).toEqual(DEFAULT_VALUES);
    const draft = toDraft(DEFAULT_VALUES);
    const dropped = { ...draft, rows: draft.rows.slice(1), other: "direct" as const };
    expect(toValues(dropped).rules).toMatchObject({ lead_plain: "direct", other: "direct" });
    expect(readValues(undefined)).toEqual(DEFAULT_VALUES);
  });

  it("телефон сотрудника пуст — подпись берёт телефон компании; строка без значения не печатается", () => {
    const p = buildPreview(["name", "staff_phone", "staff_email", "cabinet"], "ru", SAMPLE);
    expect(p.lines[0]?.map((c) => c.value)).toEqual(["1", "s@demo.example"]);
    expect(p.lines).toHaveLength(2);
    expect(buildPreview([], "ru", SAMPLE)).toEqual({ name: "", title: [], lines: [] });
  });
});

describe("Настройки · Шаблоны · Подпись (SIG-2)", () => {
  it("два набора галочками, правило «кому какой набор», живой просмотр; последняя строка без «удалить»", async () => {
    signInAs("admin@demo.example");
    renderApp(PAGE);
    const face = within(await set("Лицо компании"));
    expect(face.getByRole("checkbox", { name: /^Имя/ })).toBeChecked();
    expect(face.getByRole("checkbox", { name: /Почта сотрудника/ })).not.toBeChecked();
    const direct = within(await set("Прямой контакт"));
    expect(direct.getByRole("checkbox", { name: /Кабинет клиента/ })).toBeChecked();
    expect(screen.getByText("Остальные письма")).toBeInTheDocument();
    // три строки правила с «удалить»; у последней его нет
    expect(screen.getAllByRole("button", { name: "Удалить строку" })).toHaveLength(3);
    // просмотр сразу меняется от галочки
    expect(screen.queryByText(/manager@demo\.example/)).toBeInTheDocument();
    fireEvent.click(direct.getByRole("checkbox", { name: /Почта сотрудника/ }));
    await waitFor(() => {
      expect(screen.queryByText(/manager@demo\.example/)).not.toBeInTheDocument();
    });
  });

  it("сохраняет состав набора", async () => {
    signInAs("admin@demo.example");
    renderApp(PAGE);
    const direct = within(await set("Прямой контакт"));
    fireEvent.click(direct.getByRole("checkbox", { name: /Кабинет клиента/ }));
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => {
      expect(readKb().settings["mail_signature"]?.["direct_rows"]).not.toContain("cabinet");
    });
    expect(await screen.findByText("Изменений нет")).toBeInTheDocument();
  });

  it("личные телефон и почта в «Лице компании» не включаются: галочка недоступна, причина рядом", async () => {
    signInAs("admin@demo.example");
    renderApp(PAGE);
    const face = within(await set("Лицо компании"));
    for (const name of [/Телефон сотрудника/, /Почта сотрудника/]) {
      const box = face.getByRole("checkbox", { name });
      expect(box).toBeDisabled();
      fireEvent.click(box);
      expect(box).not.toBeChecked();
    }
    expect(face.getAllByText(/только в «Прямом контакте»/)).toHaveLength(2);
    // в «Прямом контакте» те же строки включаются
    const direct = within(await set("Прямой контакт"));
    expect(direct.getByRole("checkbox", { name: /Почта сотрудника/ })).toBeEnabled();
  });

  it("без права «Настройки» — только просмотр, с причиной", async () => {
    signInAs("director@demo.example");
    renderApp(PAGE);
    const face = within(await set("Лицо компании"));
    expect(face.getByRole("checkbox", { name: /^Имя/ })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Сохранить" })).not.toBeInTheDocument();
    expect(await screen.findByText(/Это действие вам недоступно/)).toBeVisible();
  });
});
