import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { usePanelsStore } from "../../../app/shell/panelsStore";
import { resetFeedMocks } from "../../../mocks/feedHandlers";
import { endSession } from "../../../mocks/mockSession";
import { resetTicketsMock } from "../../../mocks/ticketsStore";
import { readZones, resetZonesMock } from "../../../mocks/zones";
import i18n from "../../../shared/i18n";
import { chooseOption } from "../../../test/fields";
import { renderApp, signInAs } from "../../../test/renderApp";
import { server } from "../../../test/server";
import { setViewportWidth } from "../../../test/viewport";

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  usePanelsStore.setState({ entries: {} });
  setViewportWidth(1440);
  void i18n.changeLanguage("ru");
  resetFeedMocks();
  resetTicketsMock();
  resetZonesMock();
});
afterEach(() => {
  cleanup();
  endSession();
});

const heading = () => screen.findByRole("heading", { level: 1, name: "Зоны ответственности" });

async function rowOf(name: string): Promise<HTMLElement> {
  const cell = await screen.findByText(name, { selector: "b" });
  return cell.closest("tr") as HTMLElement;
}

async function openZone(name: string): Promise<HTMLElement> {
  fireEvent.click(await screen.findByRole("button", { name: `Открыть зону «${name}»` }));
  return screen.findByRole("region", { name: `Зона «${name}»` });
}

describe("Настройки · Зоны ответственности (ЕВ-З)", () => {
  it("девять зон из зерна без людей: «Не назначен» в строке, одна сводка над таблицей и ни одной красной метки", async () => {
    signInAs("admin@demo.example");
    renderApp("/admin/zones");
    await heading();
    const finance = await rowOf("Финансы");
    expect(finance).toHaveTextContent("Счета, оплаты, визы бухгалтера, дебиторка.");
    expect(finance).toHaveTextContent("Не назначен");
    expect(finance).not.toHaveTextContent("Нет ответственного");
    expect(screen.queryAllByText("Нет ответственного", { selector: ".ant-tag" })).toHaveLength(0);
    expect(screen.getByText("Зон без ответственного: 9")).toBeVisible();
    for (const name of ["Право", "Продажи", "Первый контакт", "Делопроизводство", "Снабжение"]) {
      expect(await rowOf(name)).toBeInTheDocument();
    }
    expect(screen.getByText(/уведомления и согласования они не направляют/)).toBeInTheDocument();
  });

  it("администратору у зоны без ответственного виден выход: «Добавить сотрудника»", async () => {
    signInAs("admin@demo.example");
    renderApp("/admin/zones");
    await heading();
    const panel = await openZone("Финансы");
    expect(within(panel).getByRole("link", { name: "Добавить сотрудника" })).toHaveAttribute(
      "href",
      "/admin/org?invite=open&panel=open",
    );
    await chooseOption(
      within(panel).getByRole("combobox", { name: "Ответственный" }),
      "Демо Бухгалтеров",
    );
    fireEvent.click(within(panel).getByRole("button", { name: "Сохранить" }));
    const row = await rowOf("Финансы");
    await waitFor(() => {
      expect(row).toHaveTextContent("Демо Бухгалтеров");
    });
    const again = await openZone("Финансы");
    expect(within(again).queryByRole("link", { name: "Добавить сотрудника" })).toBeNull();
  });

  it("директор сотрудников не заводит — ссылки «Добавить сотрудника» нет", async () => {
    signInAs("director@demo.example");
    renderApp("/admin/zones");
    await heading();
    const panel = await openZone("Финансы");
    expect(within(panel).queryByRole("link", { name: "Добавить сотрудника" })).toBeNull();
  });

  it("директор назначает человека и основание: строка и проблема меняются по фактам", async () => {
    signInAs("director@demo.example");
    renderApp("/admin/zones");
    await heading();
    // директор правит людей, но не заводит зоны
    expect(screen.queryByRole("button", { name: "Новая зона" })).toBeNull();
    const panel = await openZone("Финансы");
    expect(within(panel).queryByRole("button", { name: "Выключить зону" })).toBeNull();
    await chooseOption(
      within(panel).getByRole("combobox", { name: "Ответственный" }),
      "Демо Бухгалтеров",
    );
    fireEvent.change(within(panel).getByRole("textbox", { name: "Основание" }), {
      target: { value: "Приказ № 5 от 01.12.2026" },
    });
    fireEvent.click(within(panel).getByRole("button", { name: "Сохранить" }));

    const row = await rowOf("Финансы");
    await waitFor(() => {
      expect(row).toHaveTextContent("Демо Бухгалтеров");
    });
    // ответственный назначен: «Не назначен» остаётся только у замещающего и куратора
    expect(within(row).getAllByText("Не назначен")).toHaveLength(2);
    expect(readZones()[0]).toMatchObject({
      responsibleId: "u-demo-accountant",
      basis: "Приказ № 5 от 01.12.2026",
    });
  });

  it("назначение без разделов зоны у назначающего: отказ сервера причиной одной строкой", async () => {
    server.use(
      http.patch("*/admin/responsibility-zones/*", () =>
        HttpResponse.json(
          {
            code: "FORBIDDEN",
            message: "x",
            source: "crm",
            details: {
              reason: "grant_exceeds_own",
              kind: "grant",
              sections: ["eds.payments"],
              fields: [],
              levels: { "eds.payments": "read" },
            },
          },
          { status: 403 },
        ),
      ),
    );
    signInAs("director@demo.example");
    renderApp("/admin/zones");
    await heading();
    const panel = await openZone("Финансы");
    await chooseOption(
      within(panel).getByRole("combobox", { name: "Ответственный" }),
      "Демо Бухгалтеров",
    );
    fireEvent.click(within(panel).getByRole("button", { name: "Сохранить" }));
    expect(
      await within(panel).findByText(/^Вы не можете выдать больше, чем имеете сами: .+/),
    ).toBeVisible();
    expect(within(panel).queryByText("Это действие вам не положено.")).toBeNull();
    expect(readZones()[0]?.responsibleId).toBeFalsy();
  });

  it("у ответственного нет разделов зоны — предупреждение, но назначить можно", async () => {
    signInAs("admin@demo.example");
    renderApp("/admin/zones");
    await heading();
    const panel = await openZone("Право");
    await chooseOption(
      within(panel).getByRole("combobox", { name: "Ответственный" }),
      "Демо Менеджеров",
    );
    fireEvent.click(within(panel).getByRole("button", { name: "Сохранить" }));
    const row = await rowOf("Право");
    await waitFor(() => {
      expect(row).toHaveTextContent("Нет прав зоны");
    });
    expect(row).toHaveTextContent("Демо Менеджеров");
  });

  it("администратор заводит зону из существующих разделов и выключает её", async () => {
    signInAs("admin@demo.example");
    renderApp("/admin/zones");
    await heading();
    fireEvent.click(await screen.findByRole("button", { name: "Новая зона" }));
    const form = await screen.findByRole("region", { name: "Новая зона" });
    fireEvent.change(within(form).getByRole("textbox", { name: "Название по-русски" }), {
      target: { value: "Качество" },
    });
    fireEvent.change(within(form).getByRole("textbox", { name: "Название по-узбекски" }), {
      target: { value: "Sifat" },
    });
    fireEvent.change(within(form).getByRole("textbox", { name: "Название по-английски" }), {
      target: { value: "Quality" },
    });
    // без разделов форма не уходит
    fireEvent.click(within(form).getByRole("button", { name: "Создать" }));
    expect(await within(form).findByText("Выберите хотя бы один раздел")).toBeInTheDocument();
    await chooseOption(
      within(form).getByRole("combobox", { name: "Разделы прав зоны" }),
      "Контакты · Контрагенты, создать заявку",
    );
    fireEvent.click(within(form).getByRole("button", { name: "Создать" }));
    await waitFor(() => {
      expect(readZones()).toHaveLength(10);
    });
    const row = await rowOf("Качество");
    expect(row).toHaveTextContent("Не назначен");
    expect(readZones().at(-1)).toMatchObject({ code: "quality", sections: ["crm.clients"] });

    const panel = await openZone("Качество");
    fireEvent.click(within(panel).getByRole("button", { name: "Выключить зону" }));
    await waitFor(() => {
      expect(screen.queryByText("Качество", { selector: "b" })).toBeNull();
    });
    fireEvent.click(screen.getByText("Все", { selector: ".ant-segmented-item-label" }));
    expect(await rowOf("Качество")).toHaveTextContent("Выключена");
  });

  it("менеджеру страница недоступна", async () => {
    signInAs("manager@demo.example");
    renderApp("/admin/zones");
    expect(
      await screen.findByRole("heading", { level: 1, name: "Нет доступа" }),
    ).toBeInTheDocument();
  });
});

describe("Сигнал «зона без ответственного»", () => {
  it("Настройки · «Состояние»: строки про зоны нет — зоны ничего не направляют (НАСТ-П1, Л-10)", async () => {
    signInAs("admin@demo.example");
    renderApp("/admin");
    await screen.findByRole("region", { name: "Службы" });
    expect(screen.queryByText(/Зон без ответственного/)).toBeNull();
    expect(screen.queryByText(/некому взять/)).toBeNull();
  });

  it("Главная: карточка директору, а менеджеру её нет", async () => {
    signInAs("director@demo.example");
    renderApp("/dashboard/queue");
    expect(await screen.findByText("Зоны без ответственного")).toBeInTheDocument();
    cleanup();
    endSession();
    signInAs("manager@demo.example");
    renderApp("/dashboard/queue");
    await screen.findByRole("heading", { level: 1 });
    expect(screen.queryByText("Зоны без ответственного")).toBeNull();
  });
});
