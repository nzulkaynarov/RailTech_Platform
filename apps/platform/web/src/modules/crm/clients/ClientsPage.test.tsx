import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { resetMarks, setMark } from "../../../mocks/doNotWorkMarks";
import { markNotClient, resetNotClient } from "../../../mocks/notClient";
import { setTest } from "../../../mocks/testMarks";
import { readLeads, resetLeads, writeLeads } from "../../../mocks/fixtures/leads";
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

/** Окно «Отправить приглашение в Кабинет?»: имя получателя названо, письмо уходит только по «Отправить». */
async function sendConfirmed(name: string) {
  const dialog = await screen.findByRole("dialog", { name: "Отправить приглашение в Кабинет?" });
  expect(within(dialog).getByText(name)).toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole("button", { name: "Отправить" }));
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

  it("`add=person` открывает форму один раз: у другой компании её нет и в адресе не остаётся", async () => {
    const { router } = await open(
      "manager@demo.example",
      "/crm/clients?client=3&panel=open&tab=card&add=person",
    );
    const panel = await panelEl();
    expect(await within(panel).findByRole("form", { name: "Новый человек" })).toBeVisible();
    await waitFor(() => {
      expect(router.state.location.search).not.toContain("add=");
    });

    const table = screen.getByRole("table", { name: "Клиенты" });
    const other = within(table)
      .getAllByRole("link", { name: /^Открыть карточку / })
      .find((link) => link.getAttribute("aria-current") !== "true");
    fireEvent.click(other as HTMLElement);
    await waitFor(() => {
      expect(router.state.location.search).not.toContain("client=3&");
    });
    await waitFor(() => {
      expect(
        within(screen.getByRole("table", { name: "Клиенты" })).getAllByRole("link", {
          current: true,
        }),
      ).toHaveLength(1);
    });
    expect(screen.queryByRole("form", { name: "Новый человек" })).not.toBeInTheDocument();
    expect(router.state.location.search).not.toContain("add=");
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
    await sendConfirmed("Бобур Снабженцев");
    expect(
      await within(invitation).findByText("Приглашение передано на отправку — итог появится здесь"),
    ).toBeVisible();
  });

  it("INVITE-CONFIRM: до «Отправить» приглашение не уходит; «Отмена» закрывает окно", async () => {
    await open("manager@demo.example", "/crm/clients/3?panel=open&tab=card");
    const panel = await panelEl();
    const invitation = await within(panel).findByRole("region", { name: "Приглашение в кабинет" });
    fireEvent.click(within(invitation).getByRole("button", { name: "Отправить ещё раз" }));
    const dialog = await screen.findByRole("dialog", { name: "Отправить приглашение в Кабинет?" });
    expect(within(dialog).getByText("Бобур Снабженцев")).toBeInTheDocument();
    expect(within(dialog).getByText("Кому")).toBeInTheDocument();
    expect(within(dialog).getByText("Как")).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Отмена" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "Отправить приглашение в Кабинет?" })).toBeNull();
    });
    expect(
      within(invitation).queryByText("Приглашение передано на отправку — итог появится здесь"),
    ).toBeNull();
  });

  it("INVITE-REVOKE: «Отозвать приглашение» гасит неотправленную ссылку — статус «отозвано», повторная отправка — тем же окном", async () => {
    await open("manager@demo.example", "/crm/clients/6?panel=open&tab=card");
    const panel = await panelEl();
    const invitation = await within(panel).findByRole("region", { name: "Приглашение в кабинет" });
    expect(within(invitation).queryByRole("button", { name: "Отозвать приглашение" })).toBeNull();
    fireEvent.click(within(invitation).getByRole("button", { name: "Отправить ещё раз" }));
    await sendConfirmed("Дилноза Терминалова");
    fireEvent.click(
      await within(invitation).findByRole("button", { name: "Отозвать приглашение" }),
    );
    const dialog = await screen.findByRole("dialog", { name: "Отозвать приглашение?" });
    expect(
      within(dialog).getByText(/Ссылка и код из письма перестанут работать/),
    ).toBeInTheDocument();
    expect(within(dialog).queryByText(/Приостановить доступ/)).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "Отозвать" }));
    expect(await within(invitation).findByText(/Приглашение отозвано/)).toBeVisible();
    expect(within(invitation).queryByRole("button", { name: "Отозвать приглашение" })).toBeNull();
    fireEvent.click(within(invitation).getByRole("button", { name: "Отправить ещё раз" }));
    expect(
      await screen.findByRole("dialog", { name: "Отправить приглашение в Кабинет?" }),
    ).toBeInTheDocument();
  });

  it("INVITE-REVOKE: человек уже вошёл после отправки — «Отозвать приглашение» не показывается; вход раньше отправки кнопку не убирает", async () => {
    const seed = (login: string) => {
      const state = readLeads();
      const card = state.clients.find((item) => item.id === 6);
      if (card?.invitation) {
        card.invitation = {
          ...card.invitation,
          status: "sent",
          error_text: null,
          sent_at: "2026-12-07T09:00:00+00:00",
          sent_via: ["email"],
          can_revoke: true,
          revoked_at: null,
        };
        card.in_cabinet = true;
        card.cabinet_last_login_at = login;
      }
      writeLeads(state);
    };
    seed("2026-12-07T09:30:00+00:00");
    await open("manager@demo.example", "/crm/clients/6?panel=open&tab=card");
    const invitation = await within(await panelEl()).findByRole("region", {
      name: "Приглашение в кабинет",
    });
    await within(invitation).findByRole("button", { name: "Отправить ещё раз" });
    expect(within(invitation).queryByRole("button", { name: "Отозвать приглашение" })).toBeNull();
  });

  it("INVITE-REVOKE: прежний вход (до отправки) кнопку «Отозвать приглашение» не убирает", async () => {
    const state = readLeads();
    const card = state.clients.find((item) => item.id === 6);
    if (card?.invitation) {
      card.invitation = {
        ...card.invitation,
        status: "sent",
        sent_at: "2026-12-07T09:00:00+00:00",
        sent_via: ["email"],
        can_revoke: true,
        revoked_at: null,
      };
      card.in_cabinet = true;
      card.cabinet_last_login_at = "2026-12-01T09:30:00+00:00";
    }
    writeLeads(state);
    await open("manager@demo.example", "/crm/clients/6?panel=open&tab=card");
    const invitation = await within(await panelEl()).findByRole("region", {
      name: "Приглашение в кабинет",
    });
    expect(
      await within(invitation).findByRole("button", { name: "Отозвать приглашение" }),
    ).toBeVisible();
  });

  it("INVITE-REVOKE: использованное приглашение отозвать нельзя — отказ одной строкой в окне", async () => {
    server.use(
      http.post("*/api/v1/crm/clients/:id/invitation/revoke", () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message: "used",
            details: { reason: "invite_used" },
          },
          { status: 409 },
        ),
      ),
    );
    await open("manager@demo.example", "/crm/clients/6?panel=open&tab=card");
    const panel = await panelEl();
    const invitation = await within(panel).findByRole("region", { name: "Приглашение в кабинет" });
    fireEvent.click(within(invitation).getByRole("button", { name: "Отправить ещё раз" }));
    await sendConfirmed("Дилноза Терминалова");
    fireEvent.click(
      await within(invitation).findByRole("button", { name: "Отозвать приглашение" }),
    );
    const dialog = await screen.findByRole("dialog", { name: "Отозвать приглашение?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Отозвать" }));
    expect(
      await within(dialog).findByText("Человек уже вошёл в Кабинет: приглашение отозвать нельзя."),
    ).toBeInTheDocument();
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
    await sendConfirmed("Абдурахмонов Шохжахон Мирзаахмад-оглы");
    expect(
      await within(invitation).findByRole("button", { name: "Отправить ещё раз" }),
    ).toBeVisible();
  });

  it("GUEST-TRUTH: клиента в кабинет не звали — заявки пишут «по ссылке», а не «в кабинете клиента»", async () => {
    const state = readLeads();
    const card = state.clients.find((item) => item.id === 3);
    if (card) {
      card.invitation = null;
      card.in_cabinet = false;
    }
    writeLeads(state);
    await open("manager@demo.example", "/crm/clients/3?panel=open&tab=card");
    const panel = await panelEl();
    const requests = await within(panel).findByRole("region", { name: "Заявки и проекты" });
    expect(within(requests).getByText(/По ссылке клиент видит: «Есть предложение»/)).toBeVisible();
    expect(within(requests).queryByText(/В кабинете клиента/)).toBeNull();
  });

  it("GUEST-TRUTH: клиент в кабинете по ERP, а записи приглашения в CRM нет (принял КП по коду) — «В кабинете клиента»", async () => {
    const state = readLeads();
    const card = state.clients.find((item) => item.id === 3);
    if (card) {
      card.invitation = null;
      card.in_cabinet = true;
    }
    writeLeads(state);
    await open("manager@demo.example", "/crm/clients/3?panel=open&tab=card");
    const panel = await panelEl();
    const requests = await within(panel).findByRole("region", { name: "Заявки и проекты" });
    expect(within(requests).getByText(/В кабинете клиента: «Есть предложение»/)).toBeVisible();
    expect(within(requests).queryByText(/По ссылке клиент видит/)).toBeNull();
    const invitation = await within(panel).findByRole("region", { name: "Приглашение в кабинет" });
    expect(within(invitation).queryByRole("button", { name: "Пригласить" })).toBeNull();
  });

  it("LOGIN-TRUTH: записи приглашения нет, а контакт входил в кабинет сам — дата входа вместо «не отправлялось» и «Отправить ещё раз»", async () => {
    const state = readLeads();
    const card = state.clients.find((item) => item.id === 7);
    if (card) {
      card.in_cabinet = true;
      card.cabinet_last_login_at = "2026-12-07T09:30:00+00:00";
    }
    writeLeads(state);
    await open("manager@demo.example", "/crm/clients/7?panel=open&tab=card");
    const panel = await panelEl();
    const invitation = await within(panel).findByRole("region", { name: "Приглашение в кабинет" });
    expect(await within(invitation).findByText(/Входил в кабинет сам: /)).toBeVisible();
    expect(within(invitation).queryByText("не отправлялось")).toBeNull();
    expect(within(invitation).queryByRole("button")).toBeNull();
  });

  it("LOGIN-TRUTH: входа не было — прежний текст и кнопка «Пригласить»", async () => {
    await open("manager@demo.example", "/crm/clients/7?panel=open&tab=card");
    const panel = await panelEl();
    const invitation = await within(panel).findByRole("region", { name: "Приглашение в кабинет" });
    expect(within(invitation).queryByText(/Входил в кабинет сам/)).toBeNull();
    expect(within(invitation).getByRole("button", { name: "Пригласить" })).toBeVisible();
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
    await sendConfirmed("Дилноза Терминалова");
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

  it("CP-ADD-PERSON: «Добавить человека» создаёт контакт клиента — он виден в блоке «Контакты»", async () => {
    await open("manager@demo.example", "/crm/clients/3?panel=open&tab=card");
    const panel = await panelEl();
    const contacts = await within(panel).findByRole("region", { name: "Контакты" });
    fireEvent.click(within(contacts).getByRole("button", { name: "Добавить человека" }));
    const form = within(contacts).getByRole("form", { name: "Новый человек" });
    const save = within(form).getByRole("button", { name: "Добавить" });
    expect(save).toBeDisabled();
    fireEvent.change(within(form).getByLabelText("ФИО"), { target: { value: "Сардор Демов" } });
    fireEvent.change(within(form).getByLabelText("Должность"), { target: { value: "Директор" } });
    fireEvent.change(within(form).getByLabelText("E-mail"), {
      target: { value: "director@relservice.example" },
    });
    fireEvent.click(save);
    expect(await within(contacts).findByText("Сардор Демов")).toBeVisible();
    expect(within(contacts).getByText("Почта: director@relservice.example")).toBeVisible();
    expect(within(contacts).queryByRole("form")).toBeNull();
  });

  it("CP-ADD-PERSON: почта уже у контакта компании — «Похоже на …»; «Это он» открывает существующего, второго нет", async () => {
    await open("manager@demo.example", "/crm/clients/3?panel=open&tab=card");
    const panel = await panelEl();
    const contacts = await within(panel).findByRole("region", { name: "Контакты" });
    fireEvent.click(within(contacts).getByRole("button", { name: "Добавить человека" }));
    const form = within(contacts).getByRole("form", { name: "Новый человек" });
    fireEvent.change(within(form).getByLabelText("ФИО"), { target: { value: "Директор Демов" } });
    fireEvent.change(within(form).getByLabelText("E-mail"), {
      target: { value: "BUH@relservice.example" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Добавить" }));
    expect(await within(form).findByText("Похоже на Лола Бухгалтерова")).toBeVisible();
    // одна почта — один контакт: только «Это он» и строка, чей это адрес
    expect(within(form).getByText("Этот адрес принадлежит Лола Бухгалтерова")).toBeVisible();
    expect(within(form).queryByRole("button", { name: "Другой человек" })).toBeNull();
    fireEvent.click(within(form).getByRole("button", { name: "Это он" }));
    await waitFor(() => {
      expect(within(contacts).queryByRole("form")).toBeNull();
    });
    expect(within(contacts).getByTestId("contact-existing")).toHaveTextContent("Лола Бухгалтерова");
    expect(within(contacts).queryByText("Директор Демов")).toBeNull();
  });

  it("CP-ADD-PERSON: «Другой человек» при совпавшем телефоне создаёт контакт", async () => {
    await open("manager@demo.example", "/crm/clients/3?panel=open&tab=card");
    const panel = await panelEl();
    const contacts = await within(panel).findByRole("region", { name: "Контакты" });
    fireEvent.click(within(contacts).getByRole("button", { name: "Добавить человека" }));
    const form = within(contacts).getByRole("form", { name: "Новый человек" });
    fireEvent.change(within(form).getByLabelText("ФИО"), { target: { value: "Директор Демов" } });
    fireEvent.change(within(form).getByLabelText("Телефон"), {
      target: { value: "+998 90 123 00 99" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Добавить" }));
    expect(await within(form).findByText("Совпал телефон")).toBeVisible();
    fireEvent.click(await within(form).findByRole("button", { name: "Другой человек" }));
    expect(await within(contacts).findByText("Директор Демов")).toBeVisible();
  });

  it("CP-ADD-PERSON: совпали и телефон, и почта — только «Это он», без «Другой человек»", async () => {
    await open("manager@demo.example", "/crm/clients/3?panel=open&tab=card");
    const panel = await panelEl();
    const contacts = await within(panel).findByRole("region", { name: "Контакты" });
    fireEvent.click(within(contacts).getByRole("button", { name: "Добавить человека" }));
    const form = within(contacts).getByRole("form", { name: "Новый человек" });
    fireEvent.change(within(form).getByLabelText("ФИО"), { target: { value: "Директор Демов" } });
    fireEvent.change(within(form).getByLabelText("E-mail"), {
      target: { value: "malika@relservice.example" },
    });
    fireEvent.change(within(form).getByLabelText("Телефон"), {
      target: { value: "+998 90 123 00 99" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Добавить" }));
    expect(
      await within(form).findByText("Этот адрес принадлежит Малика Тестова"),
    ).toBeInTheDocument();
    expect(within(form).getByRole("button", { name: "Это он" })).toBeInTheDocument();
    expect(within(form).queryByRole("button", { name: "Другой человек" })).toBeNull();
  });

  it("CP-ADD-PERSON: «Добавить в контакты» из переписки переносит человека без ввода", async () => {
    await open("manager@demo.example", "/crm/clients/3?panel=open&tab=card");
    const panel = await panelEl();
    const conversation = await within(panel).findByRole("region", { name: "Переписка" });
    // человек, который уже контакт, и лид без канала — без действия
    expect(
      within(conversation).queryByRole("button", {
        name: "Добавить в контакты: Бобур Снабженцев",
      }),
    ).toBeNull();
    fireEvent.click(
      within(conversation).getByRole("button", {
        name: "Добавить в контакты: Сардор Директоров",
      }),
    );
    const contacts = within(panel).getByRole("region", { name: "Контакты" });
    expect(await within(contacts).findByText("Сардор Директоров")).toBeVisible();
    await waitFor(() => {
      expect(
        within(panel)
          .getByRole("region", { name: "Переписка" })
          .querySelector("button[aria-label^='Добавить в контакты']"),
      ).toBeNull();
    });
  });

  it("CP-ADD-PERSON: без права на клиентов («чтение») нет ни «Добавить человека», ни «Добавить в контакты»", async () => {
    await open("accountant@demo.example", "/crm/clients/3?panel=open&tab=card");
    const panel = await panelEl();
    await within(panel).findByRole("heading", { name: "ООО Ровно-Сервис Демо" });
    expect(within(panel).queryByRole("button", { name: "Добавить человека" })).toBeNull();
    expect(within(panel).queryByRole("button", { name: /Добавить в контакты/ })).toBeNull();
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

/** Строка таблицы «Контрагенты» (КОНТР-1): то, что отдаёт `listCounterparties`. */
function row(id: number, name: string, over: Record<string, unknown> = {}) {
  return {
    id,
    name,
    inn: null,
    in_erp: true,
    open_requests: 0,
    last_activity_at: null,
    handoff_status: null,
    relation: id < 0 ? "partner" : "client",
    price_terms: null,
    ...over,
  };
}

function tablePage(items: unknown[], over: Record<string, unknown> = {}) {
  return { items, total: items.length, page: 1, page_size: 50, view: "all", ...over };
}

function tab(name: RegExp | string) {
  return screen.getByRole("tab", { name });
}

describe("Контрагенты: последняя активность", () => {
  it("вчера — словом, раньше — дата с годом (время без даты ничего не говорит)", async () => {
    const day = 24 * 60 * 60 * 1000;
    const dated = (id: number, at: string) =>
      row(id, `Клиент ${String(id)}`, { inn: `10000000${String(id)}`, last_activity_at: at });
    server.use(
      http.get("*/crm/counterparties", () =>
        HttpResponse.json(
          tablePage([
            dated(1, new Date(Date.now() - day).toISOString()),
            dated(2, new Date(Date.now() - 5 * day).toISOString()),
          ]),
        ),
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
  it("партнёр в общем списке, тип «Клиент и партнёр» от сервера; вид «Партнёры» просит у сервера свой список", async () => {
    const asked: string[] = [];
    const one = row(1, "Клиент Один", { inn: "100000001" });
    const two = row(2, "Клиент Два", { inn: "100000002", relation: "both" });
    const seven = row(-7, "Партнёр Семь", { inn: "700000007" });
    server.use(
      http.get("*/crm/counterparties", ({ request }) => {
        const view = new URL(request.url).searchParams.get("view") ?? "all";
        asked.push(view);
        return HttpResponse.json(
          tablePage(view === "partners" ? [two, seven] : [one, two, seven], { view }),
        );
      }),
    );
    signIn("director@demo.example");
    renderAt("/crm/clients");

    const partner = await screen.findByRole("link", { name: /Партнёр Семь/ });
    expect(partner.getAttribute("href")).toContain("/crm/clients?partner=7");
    expect(screen.getAllByText("Клиент и партнёр")).toHaveLength(1);

    fireEvent.click(tab(/^Партнёры/));
    await waitFor(() => {
      expect(screen.queryByRole("link", { name: /Клиент Один/ })).toBeNull();
    });
    expect(screen.getByRole("link", { name: /Партнёр Семь/ })).toBeInTheDocument();
    expect(asked).toEqual(["all", "partners"]);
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

    fireEvent.click(tab(/^Клиенты/));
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

    fireEvent.click(tab(/^Не работаем/));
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

    fireEvent.click(tab(/^Тестовые/));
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
      http.get("*/crm/counterparties", () =>
        HttpResponse.json(
          tablePage([
            row(3, "ООО Ровно-Сервис Демо", {
              inn: "300000003",
              handoff_status: "done",
              logo_url: "/api/v1/people/counterparties/1003/logo?v=v7",
            }),
            row(4, "ООО Без Логотипа", { in_erp: false }),
          ]),
        ),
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

describe("Контрагенты · виды одной таблицы (КОНТР-1)", () => {
  it("число у вида — столько же строк в его таблице; «Ждут решения» — отдельный вид со своим числом", async () => {
    await open("director@demo.example");
    const all = await screen.findByRole("tab", { name: /^Все \d+$/ });
    const total = Number(/(\d+)$/.exec(all.textContent)?.[1]);
    expect(total).toBeGreaterThan(0);
    const table = await screen.findByRole("table", { name: "Клиенты" });
    expect(within(table).getAllByRole("row")).toHaveLength(total + 1);
    expect(tab(/^Ждут решения/)).toBeVisible();
    // двух старых вкладок-очередей больше нет
    expect(screen.queryByRole("tab", { name: /Заявки на подключение/ })).toBeNull();
    expect(screen.queryByRole("tab", { name: /Смена реквизитов/ })).toBeNull();
  });

  it("«Ждут решения»: число у вида равно строкам обеих секций, решённые заявки не показываются", async () => {
    await open("director@demo.example");
    const tab = await screen.findByRole("tab", { name: /^Ждут решения \d+$/ });
    const total = Number(/(\d+)$/.exec(tab.textContent)?.[1]);
    expect(total).toBeGreaterThan(0);
    fireEvent.click(tab);
    const applications = (
      await screen.findByRole("heading", { level: 2, name: "Заявки на подключение" })
    ).closest("section") as HTMLElement;
    const bank = screen
      .getByRole("heading", { level: 2, name: "Смена реквизитов" })
      .closest("section") as HTMLElement;
    expect(screen.queryByRole("searchbox")).toBeNull();
    await waitFor(() => {
      const appRows = within(applications).queryAllByRole("row").length - 1;
      const bankRows = within(bank).queryAllByRole("listitem").length;
      expect(Math.max(appRows, 0) + bankRows).toBe(total);
    });
    // по умолчанию — только ждущие решения; решённые видны лишь под «Все заявки»
    for (const decided of ["Одобрена", "Отклонена", "Договор отправлен"]) {
      expect(within(within(applications).getByRole("table")).queryByText(decided)).toBeNull();
    }
  });

  it("роль без клиентов видит только партнёров и очередь, «Все» и «Клиенты» ей не показываются", async () => {
    await open("supply@demo.example");
    expect(await screen.findByRole("tab", { name: /^Партнёры/ })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(screen.queryByRole("tab", { name: /^Все/ })).toBeNull();
    expect(screen.queryByRole("tab", { name: /^Клиенты/ })).toBeNull();
  });

  it("страницы: «Дальше» просит у сервера следующую, поиск начинает с первой", async () => {
    const asked: string[] = [];
    server.use(
      http.get("*/crm/counterparties", ({ request }) => {
        const query = new URL(request.url).searchParams;
        asked.push(`${query.get("page") ?? ""}|${query.get("q") ?? ""}`);
        return HttpResponse.json(
          tablePage([row(1, `Клиент стр. ${query.get("page") ?? ""}`)], {
            total: 120,
            page: Number(query.get("page")),
          }),
        );
      }),
    );
    await open("director@demo.example");
    expect(await screen.findByText("1–50 из 120")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Дальше" }));
    expect(await screen.findByText("51–100 из 120")).toBeVisible();

    const search = screen.getByRole("searchbox", { name: "Поиск по названию и ИНН" });
    fireEvent.change(search, { target: { value: "демо" } });
    fireEvent.keyDown(search, { key: "Enter", code: "Enter" });
    await waitFor(() => {
      expect(asked.at(-1)).toBe("1|демо");
    });
    expect(asked[0]).toBe("1|");
    expect(asked).toContain("2|");
  });

  it("старый адрес ?kind=applications открывает «Ждут решения»", async () => {
    signIn("supply@demo.example");
    renderAt("/crm/clients?kind=applications");
    await waitFor(() => {
      expect(screen.getByRole("tab", { name: /^Ждут решения/ })).toHaveAttribute(
        "aria-selected",
        "true",
      );
    });
  });
});

describe("Контрагенты: «Новая заявка» (CLIENTS-NEW-REQUEST)", () => {
  it("держатель crm.clients full: главная кнопка ведёт на форму заявки, «Добавить партнёра» остаётся рядом", async () => {
    await open("director@demo.example");
    const link = screen.getByRole("link", { name: "Новая заявка" });
    expect(link).toHaveAttribute("href", expect.stringContaining("/crm/clients?create=1"));
    expect(screen.getByRole("button", { name: "Добавить партнёра" })).toBeVisible();
  });

  it("без права (клиенты — чтение) кнопки нет", async () => {
    await open("accountant@demo.example");
    expect(screen.queryByRole("link", { name: "Новая заявка" })).toBeNull();
  });

  it("пустой список: новый текст и та же кнопка; пустой результат поиска — без неё", async () => {
    server.use(http.get("*/crm/counterparties", () => HttpResponse.json(tablePage([]))));
    await open("manager@demo.example");
    expect(await screen.findByText("Клиент появится с первой заявкой.")).toBeVisible();
    expect(screen.queryByText(/из лида/)).toBeNull();
    expect(screen.getAllByRole("link", { name: "Новая заявка" })).toHaveLength(2);
    const search = screen.getByRole("searchbox", { name: "Поиск по названию и ИНН" });
    fireEvent.change(search, { target: { value: "нет такого" } });
    fireEvent.keyDown(search, { key: "Enter", code: "Enter" });
    expect(await screen.findByText("Проверьте название или ИНН.")).toBeVisible();
    expect(screen.getAllByRole("link", { name: "Новая заявка" })).toHaveLength(1);
  });
});
