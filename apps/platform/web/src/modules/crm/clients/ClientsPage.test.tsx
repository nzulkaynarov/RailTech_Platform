import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { resetMarks, setMark } from "../../../mocks/doNotWorkMarks";
import { markNotClient, resetNotClient } from "../../../mocks/notClient";
import { setTest } from "../../../mocks/testMarks";
import { resetLeads } from "../../../mocks/fixtures/leads";
import { panelEl, renderAt, setupBotTests, signIn } from "../../../test/botKit";
import { server } from "../../../test/server";

setupBotTests();

beforeEach(() => {
  resetLeads();
  resetMarks();
  resetNotClient();
});

async function open(email: string, path = "/crm/clients") {
  signIn(email);
  const view = renderAt(path);
  expect(await screen.findByRole("heading", { level: 1, name: "Контрагенты" })).toBeVisible();
  return view;
}

describe("Клиенты · Клиенты (D1-2b)", () => {
  it("список с поиском по названию и ИНН; ошибка заведения клиента — словом", async () => {
    await open("manager@demo.example");
    const table = await screen.findByRole("table", { name: "Клиенты" });
    expect(
      within(table).getByRole("link", { name: "Открыть карточку ООО Ровно-Сервис Демо" }),
    ).toBeVisible();
    expect(within(table).getByText("Не передан в учёт")).toBeVisible();

    const search = screen.getByRole("searchbox", { name: "Поиск по названию и ИНН" });
    fireEvent.change(search, { target: { value: "300000003" } });
    fireEvent.keyDown(search, { key: "Enter", code: "Enter" });
    await waitFor(() => {
      expect(
        within(screen.getByRole("table", { name: "Клиенты" })).getAllByRole("row"),
      ).toHaveLength(2);
    });
  });

  it("карточка 360°: контакты с каналами, переписка, заявки со шкалой и тем, что видит клиент, документы, приглашение", async () => {
    await open("manager@demo.example", "/crm/clients/3?panel=open&tab=card");
    const panel = await panelEl();
    expect(
      await within(panel).findByRole("heading", { name: "ООО Ровно-Сервис Демо" }),
    ).toBeVisible();
    expect(within(panel).getByText("ИНН 300000003")).toBeVisible();

    const contacts = within(panel).getByRole("region", { name: "Контакты" });
    expect(within(contacts).getByText("Бобур Снабженцев")).toBeVisible();
    expect(within(contacts).getByText("основной")).toBeVisible();
    expect(within(contacts).getByText("Telegram: @bobur_demo")).toBeVisible();

    const conversation = within(panel).getByRole("region", { name: "Переписка" });
    expect(
      within(conversation).getByRole("link", {
        name: "Бобур Снабженцев · L-2033 — открыть переписку в «Ждут ответа»",
      }),
    ).toHaveAttribute("href", "/crm/leads?lead=L-2033&panel=open&tab=dialog");

    const requests = within(panel).getByRole("region", { name: "Заявки и проекты" });
    expect(within(requests).getByText("ЗВ-2026-031")).toBeVisible();
    expect(within(requests).getByRole("list", { name: "Путь заявки ЗВ-2026-031" })).toBeVisible();
    expect(within(requests).getByText(/В кабинете клиента: «Есть предложение»/)).toBeVisible();
    expect(within(requests).getByText(/В кабинете клиента: «Ожидает оплаты»/)).toBeVisible();

    const docs = within(panel).getByRole("region", { name: "Документы" });
    expect(within(docs).getByText(/Договор поставки/)).toBeVisible();

    const invitation = within(panel).getByRole("region", { name: "Приглашение в кабинет" });
    expect(within(invitation).getByText(/отправлено/)).toBeVisible();
    expect(within(panel).getByRole("link", { name: "Новая заявка для клиента" })).toHaveAttribute(
      "href",
      "/crm/clients?client=3&create=1&panel=open&tab=card",
    );
  });

  it("«Повторить отправку»: заявка без номера получает номер, кнопка уходит", async () => {
    await open("manager@demo.example", "/crm/clients/3?panel=open&tab=card");
    const panel = await panelEl();
    const requests = await within(panel).findByRole("region", { name: "Заявки и проекты" });
    expect(within(requests).getByText(/Не передана в учёт: нет ответа/)).toBeVisible();

    fireEvent.click(
      within(requests).getByRole("button", {
        name: "Повторить отправку заявки «Заявка: ООО Ровно-Сервис Демо»",
      }),
    );
    await waitFor(() => {
      expect(within(requests).queryByRole("button", { name: /Повторить отправку/ })).toBeNull();
    });
    expect(await within(requests).findByText("RQ-2026-040")).toBeVisible();
  });

  it("«Отправить ещё раз»: выбранный канал уходит, итог — словами", async () => {
    await open("manager@demo.example", "/crm/clients/3?panel=open&tab=card");
    const panel = await panelEl();
    const invitation = await within(panel).findByRole("region", { name: "Приглашение в кабинет" });
    fireEvent.click(within(invitation).getByRole("button", { name: "Отправить ещё раз" }));
    expect(
      await within(invitation).findByText("Приглашение передано на отправку — итог появится здесь"),
    ).toBeVisible();
  });

  it("INVITE-PATH: приглашения не было — «Пригласить» над перепиской, после отправки — «Отправить ещё раз»", async () => {
    await open("manager@demo.example", "/crm/clients/7?panel=open&tab=card");
    const panel = await panelEl();
    const invitation = await within(panel).findByRole("region", { name: "Приглашение в кабинет" });
    const conversation = within(panel).getByRole("region", { name: "Переписка" });
    // блок приглашения стоит сразу за контактами, выше переписки
    expect(
      invitation.compareDocumentPosition(conversation) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(within(invitation).queryByRole("button", { name: "Отправить ещё раз" })).toBeNull();
    fireEvent.click(within(invitation).getByRole("button", { name: "Пригласить" }));
    expect(
      await within(invitation).findByRole("button", { name: "Отправить ещё раз" }),
    ).toBeVisible();
  });

  it("B-MAIL-1: письмо приглашения не ушло — причина словами, «Отправить ещё раз» → в очереди", async () => {
    await open("manager@demo.example", "/crm/clients/6?panel=open&tab=card");
    const panel = await panelEl();
    const invitation = await within(panel).findByRole("region", { name: "Приглашение в кабинет" });
    expect(
      within(invitation).getByText(
        "не отправлено: Почта не настроена (Настройки · Подключения · Почта), письмо не отправлено.",
      ),
    ).toBeVisible();
    fireEvent.click(within(invitation).getByRole("button", { name: "Отправить ещё раз" }));
    expect(await within(invitation).findByText("в очереди")).toBeVisible();
  });

  it("бухгалтер (клиенты — чтение): карточка без «Новой заявки», «Повторить» и повторного приглашения", async () => {
    await open("accountant@demo.example", "/crm/clients/3?panel=open&tab=card");
    const panel = await panelEl();
    await within(panel).findByRole("heading", { name: "ООО Ровно-Сервис Демо" });
    expect(within(panel).queryByRole("link", { name: "Новая заявка для клиента" })).toBeNull();
    expect(within(panel).queryByRole("button", { name: /Повторить отправку/ })).toBeNull();
    expect(within(panel).queryByRole("button", { name: /Отправить ещё раз/ })).toBeNull();
  });

  it("PART-CRM: партнёр ERP, совпавший по ИНН, ждёт подтверждения; «Это та же компания» убирает его из карточки", async () => {
    await open("manager@demo.example", "/crm/clients/6?panel=open&tab=card");
    const panel = await panelEl();
    const partner = await within(panel).findByRole("region", {
      name: "Партнёр из кабинета ждёт подтверждения",
    });
    expect(within(partner).getByText("Демо Мануфактуринг ООО")).toBeVisible();
    expect(within(partner).getByText(/совпал ИНН/)).toBeVisible();
    expect(within(partner).getByText(/ivanov@manufacturing.example/)).toBeVisible();

    fireEvent.click(within(partner).getByRole("button", { name: "Это та же компания" }));

    await waitFor(() => {
      expect(
        within(panel).queryByRole("region", { name: "Партнёр из кабинета ждёт подтверждения" }),
      ).toBeNull();
    });
  });

  it("PART-CRM: «Нет — завести нового клиента» открывает карточку нового клиента партнёра", async () => {
    await open("manager@demo.example", "/crm/clients/6?panel=open&tab=card");
    const panel = await panelEl();
    const partner = await within(panel).findByRole("region", {
      name: "Партнёр из кабинета ждёт подтверждения",
    });

    fireEvent.click(within(partner).getByRole("button", { name: "Нет — завести нового клиента" }));

    expect(
      await within(await panelEl()).findByRole("heading", { name: "Демо Мануфактуринг ООО" }),
    ).toBeVisible();
  });

  it("PART-CRM: сотрудник с правом только читать клиентов видит партнёра, но решить не может", async () => {
    await open("accountant@demo.example", "/crm/clients/6?panel=open&tab=card");
    const panel = await panelEl();
    const partner = await within(panel).findByRole("region", {
      name: "Партнёр из кабинета ждёт подтверждения",
    });
    expect(within(partner).queryByRole("button", { name: "Это та же компания" })).toBeNull();
    expect(within(partner).getByText(/Решить может сотрудник/)).toBeVisible();
  });
});

const partnerRow = {
  registration_number: "",
  country: null,
  country_id: null,
  currency: null,
  is_manufacturer: false,
  offers_count: 0,
  expired_count: 0,
  expiring_count: 0,
  nearest_valid_until: null,
};

describe("Контрагенты: последняя активность", () => {
  it("вчера — словом, раньше — дата с годом (время без даты ничего не говорит)", async () => {
    const day = 24 * 60 * 60 * 1000;
    const row = (id: number, at: string) => ({
      id,
      name: `Клиент ${String(id)}`,
      inn: `10000000${String(id)}`,
      in_erp: true,
      open_requests: 0,
      last_activity_at: at,
      handoff_status: null,
    });
    server.use(
      http.get("*/crm/clients", () =>
        HttpResponse.json({
          items: [
            row(1, new Date(Date.now() - day).toISOString()),
            row(2, new Date(Date.now() - 5 * day).toISOString()),
          ],
        }),
      ),
    );
    await open("manager@demo.example");
    const table = await screen.findByRole("table", { name: "Клиенты" });
    expect(within(table).getByText("вчера")).toBeVisible();
    expect(within(table).getAllByText(/^\d{2}\.\d{2}\.\d{4}$/)).toHaveLength(1);
    expect(within(table).queryByText(/^\d{2}:\d{2}$/)).toBeNull();
  });
});

describe("Контрагенты: тип отношения", () => {
  it("партнёр в общем списке, совпадение по ИНН — «Клиент и партнёр», фильтр сужает", async () => {
    server.use(
      http.get("*/crm/clients", () =>
        HttpResponse.json({
          items: [
            {
              id: 1,
              name: "Клиент Один",
              inn: "100000001",
              in_erp: true,
              open_requests: 0,
              last_activity_at: null,
              handoff_status: null,
            },
            {
              id: 2,
              name: "Клиент Два",
              inn: "100000002",
              in_erp: true,
              open_requests: 0,
              last_activity_at: null,
              handoff_status: null,
            },
          ],
        }),
      ),
      http.get("*/erp/catalog/suppliers", () =>
        HttpResponse.json({
          items: [
            { ...partnerRow, id: "7", name: "Партнёр Семь", tin: "700000007" },
            { ...partnerRow, id: "8", name: "Клиент Два (партнёр)", tin: "100000002" },
          ],
          total: 2,
          page: 1,
          page_size: 200,
        }),
      ),
    );
    signIn("director@demo.example");
    renderAt("/crm/clients");

    const partner = await screen.findByRole("link", { name: /Партнёр Семь/ });
    expect(partner.getAttribute("href")).toContain("/crm/clients?partner=7");
    expect(screen.getAllByText("Клиент и партнёр")).toHaveLength(1);

    fireEvent.click(screen.getByText("Партнёры", { selector: ".ant-segmented-item-label" }));
    await waitFor(() => {
      expect(screen.queryByRole("link", { name: /Клиент Один/ })).toBeNull();
    });
    expect(screen.getByRole("link", { name: /Партнёр Семь/ })).toBeInTheDocument();
  });

  it("КОНТР-1б: тип в списке — роли компании: у снявшей роль клиента компании нет типа «Клиент» и её нет во вкладке «Клиенты»", async () => {
    markNotClient("1003");
    await open("manager@demo.example");
    const table = await screen.findByRole("table", { name: "Клиенты" });
    const row = within(table)
      .getByRole("link", { name: "Открыть карточку ООО Ровно-Сервис Демо" })
      .closest("tr") as HTMLElement;
    expect(within(row).queryByText("Клиент")).toBeNull();
    // другие клиенты остались клиентами
    const other = within(table)
      .getByRole("link", { name: "Открыть карточку ООО Демо-Волна" })
      .closest("tr") as HTMLElement;
    expect(within(other).getByText("Клиент")).toBeVisible();

    fireEvent.click(screen.getByText("Клиенты", { selector: ".ant-segmented-item-label" }));
    await waitFor(() => {
      expect(
        screen.queryByRole("link", { name: "Открыть карточку ООО Ровно-Сервис Демо" }),
      ).toBeNull();
    });
    expect(screen.getByRole("link", { name: "Открыть карточку ООО Демо-Волна" })).toBeVisible();
  });

  it("Х-8: компания с отметкой «Не работать» помечена в списке, фильтр «Не работаем» оставляет только такие", async () => {
    // клиент 3 в ERP — компания 1003 (моки: 1000 + id клиента)
    setMark("1003", "ООО Ровно-Сервис Демо", {
      reason: "Спор по оплате",
      set_by: "Менеджер Демо",
      set_at: "2026-11-23T09:30:00Z",
      until: null,
    });
    await open("manager@demo.example");
    const table = await screen.findByRole("table", { name: "Клиенты" });
    const marked = within(table)
      .getByRole("link", { name: "Открыть карточку ООО Ровно-Сервис Демо" })
      .closest("tr");
    expect(marked).not.toBeNull();
    expect(within(marked as HTMLElement).getByText("Не работаем")).toBeVisible();

    fireEvent.click(screen.getByText("Не работаем", { selector: ".ant-segmented-item-label" }));
    await waitFor(() => {
      expect(
        within(screen.getByRole("table", { name: "Клиенты" })).getAllByRole("row"),
      ).toHaveLength(2);
    });
    expect(
      screen.getByRole("link", { name: "Открыть карточку ООО Ровно-Сервис Демо" }),
    ).toBeVisible();
  });
});

describe("Клиенты · тестовые компании (ТЕСТ-1)", () => {
  it("тестовой компании нет в рабочем списке; вкладка «Тестовые» показывает только её", async () => {
    // клиент 3 в ERP — компания 1003 (моки: 1000 + id клиента)
    setTest("1003");
    await open("manager@demo.example");
    const table = await screen.findByRole("table", { name: "Клиенты" });
    expect(
      within(table).queryByRole("link", { name: "Открыть карточку ООО Ровно-Сервис Демо" }),
    ).toBeNull();
    expect(within(table).getAllByRole("row").length).toBeGreaterThan(1);

    fireEvent.click(screen.getByText("Тестовые", { selector: ".ant-segmented-item-label" }));
    await waitFor(() => {
      expect(
        within(screen.getByRole("table", { name: "Клиенты" })).getAllByRole("row"),
      ).toHaveLength(2);
    });
    expect(
      screen.getByRole("link", { name: "Открыть карточку ООО Ровно-Сервис Демо" }),
    ).toBeVisible();
  });
});

describe("Клиенты · логотип в строке (ЕД-5)", () => {
  it("загруженный логотип — картинкой с версией в адресе, остальные строки — буквами названия", async () => {
    server.use(
      http.get("*/crm/clients", () =>
        HttpResponse.json({
          items: [
            {
              id: 3,
              name: "ООО Ровно-Сервис Демо",
              inn: "300000003",
              in_erp: true,
              open_requests: 0,
              last_activity_at: null,
              handoff_status: "done",
              logo_url: "/api/v1/people/counterparties/1003/logo?v=v7",
            },
            {
              id: 4,
              name: "ООО Без Логотипа",
              inn: null,
              in_erp: false,
              open_requests: 0,
              last_activity_at: null,
              handoff_status: null,
            },
          ],
        }),
      ),
    );
    await open("manager@demo.example");
    const table = await screen.findByRole("table", { name: "Клиенты" });
    const withLogo = within(table).getByRole("row", { name: /ООО Ровно-Сервис Демо/ });
    expect(withLogo.querySelector("img")).toHaveAttribute(
      "src",
      "/api/v1/people/counterparties/1003/logo?v=v7",
    );
    const without = within(table).getByRole("row", { name: /ООО Без Логотипа/ });
    expect(without.querySelector("img")).toBeNull();
  });
});
