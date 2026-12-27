import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, delay, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { resetCompanyMock, updateCompanyMock } from "../../../mocks/fixtures/company";
import { resetMarks, setMark } from "../../../mocks/doNotWorkMarks";
import { readLeads, resetLeads, writeLeads } from "../../../mocks/fixtures/leads";
import { MOCK_ERP_DOWN_KEY } from "../../../mocks/feedHandlers";
import { readMessages, resetMessages, writeMessages } from "../../../mocks/fixtures/messages";
import { panelEl, renderAt, setupBotTests, signIn } from "../../../test/botKit";
import {
  addCompany,
  chooseOption,
  pickCompany,
  searchCompany,
  selectedLabel,
} from "../../../test/fields";
import { server } from "../../../test/server";
import { buttonsSettled } from "../../../test/settled";
import { setViewportWidth } from "../../../test/viewport";
import type { InviteTargetView, Me, RequestFormIn } from "../../../shared/api/generated/model";
import { canCreateFromLead } from "../common/access";
import { requestDraftScope } from "./draft";
import {
  type RequestContext,
  emptyRequestForm,
  noteConsentBlock,
  toRequestPayload,
  validateRequest,
} from "./formModel";

setupBotTests();

beforeEach(() => {
  resetLeads();
  resetMessages();
});

/**
 * Открыть форму. Компания в ней выбирается (ЕД-6): название из переписки лида стоит в поле серым, и по умолчанию тест
 * выбирает именно его — «Завести» по подсказке или существующую; `pick: false` оставляет поле пустым.
 */
async function openForm(path: string, pick = true): Promise<HTMLElement> {
  signIn("manager@demo.example");
  renderAt(path);
  const panel = await panelEl();
  // Лид с партнёрской формы сайта (L-2044) начинает с «Партнёр» (ЛП-1): здесь нужна заявка клиента.
  const client = await within(panel)
    .findByRole("radio", { name: "Клиент" })
    .catch(() => null);
  if (client && !(client as HTMLInputElement).checked) fireEvent.click(client);
  await within(panel).findByRole("form", { name: "Создать заявку" });
  const field = within(panel).queryByLabelText("Название компании");
  const suggested = panel.querySelector(".ant-select-selection-placeholder")?.textContent.trim();
  if (pick && field && suggested && suggested !== "Название или ИНН") {
    await addCompany(field, suggested);
  }
  return panel;
}

/** Открыть секцию формы (секции по шагам, platform-frontend.md §4.1a), если она свёрнута. */
function open(panel: HTMLElement, title: string): void {
  const head = within(panel).queryByRole("button", {
    name: new RegExp(`^${title}`),
    expanded: false,
  });
  if (head) fireEvent.click(head);
}

/** Отметка «это Telegram этого человека» выключена по умолчанию: сотрудник ставит её сам. */
function tickTelegram(panel: HTMLElement): void {
  open(panel, "Контакт");
  fireEvent.click(within(panel).getByRole("checkbox", { name: /^Telegram лида/ }));
}

/** «Создать заявку» — в последней секции «Проверка и отправка». */
async function submitButton(panel: HTMLElement): Promise<HTMLElement> {
  open(panel, "Проверка и отправка");
  // кнопка с приглашением ждёт ответа CRM «кому уйдёт» (OUTBOX-INVITE-2)
  await waitFor(() => {
    expect(within(panel).queryByText(/Проверяем, куда уйдёт/)).toBeNull();
  });
  return within(panel).getByRole("button", { name: /Создать заявку/ });
}

/** Основание заявки (план 0.4): письмо или файл запроса в секции «Запрос». */
async function attach(panel: HTMLElement, name = "pismo.pdf"): Promise<void> {
  open(panel, "Запрос");
  fireEvent.change(within(panel).getByLabelText("Письмо или файл запроса"), {
    target: { files: [new File(["%PDF-1.4"], name, { type: "application/pdf" })] },
  });
  expect(await within(panel).findByText(`Загружено: ${name}`)).toBeVisible();
}

/** Заголовок шага (кнопка раскрытия), а не ссылка с тем же словом в списке «Осталось». */
function stepHead(panel: HTMLElement, title: string): HTMLElement {
  const head = within(panel)
    .getAllByRole("button", { name: new RegExp(`^${title}`) })
    .find((button) => button.hasAttribute("aria-controls"));
  if (!head) throw new Error(`нет шага ${title}`);
  return head;
}

/** Список «Осталось» на шаге «Проверка и отправка» — причина, по которой «Создать заявку» недоступна. */
function remainingList(panel: HTMLElement): HTMLElement {
  const list = panel.querySelector<HTMLElement>(".pf-fstep-remaining");
  if (!list) throw new Error("нет списка «Осталось»");
  return list;
}

function requestsOf(clientName: string): number {
  return readLeads().clients.find((c) => c.name === clientName)?.requests.length ?? 0;
}

describe("форма «Создать заявку»: правила до отправки", () => {
  const lead: RequestContext = {
    lead: "L-2077",
    leadChannel: "phone",
    leadTelegram: null,
    consentGiven: false,
    contacts: [],
  };

  it("пустая форма: компания, контакт, канал, суть, основание и согласие", () => {
    expect(validateRequest(emptyRequestForm(), lead)).toEqual({
      company: "company",
      contact: "contact",
      channel: "channel",
      summary: "summary",
      letter: "letter_call_consent",
      consent: "consent",
    });
    // Телефонный лид с согласием: основание — записка или файл, текст обычный.
    expect(validateRequest({ ...emptyRequestForm(), consentMarked: true }, lead).letter).toBe(
      "letter_required",
    );
  });

  it("лид из Telegram без согласия — согласие только в боте", () => {
    const state = {
      ...emptyRequestForm(),
      company: { id: "7", name: "ООО Демо", inn: null },
      fullName: "Демо",
      letter: { name: "pismo.pdf", status: "done" as const, id: "f-1" },
    };
    const errors = validateRequest(
      { ...state, useLeadTelegram: true, summary: "Задвижки" },
      { ...lead, leadChannel: "telegram", leadTelegram: "demo" },
    );
    expect(errors).toEqual({ consent: "consent_via_bot" });
  });

  it("контакт клиента без каналов не подходит", () => {
    const state = {
      ...emptyRequestForm(),
      clientId: 4,
      contactId: 41,
      summary: "Кабели",
      letter: { name: "pismo.pdf", status: "done" as const, id: "f-1" },
    };
    const ctx: RequestContext = {
      lead: null,
      leadChannel: null,
      leadTelegram: null,
      consentGiven: true,
      contacts: [
        {
          id: 41,
          name: "Демо",
          position: null,
          phone: null,
          email: null,
          telegram: null,
          channels: [],
          preferred_channel: null,
          is_primary: true,
        },
      ],
    };
    expect(validateRequest(state, ctx)).toEqual({ channel: "contact_channel_required" });
  });

  it("тело запроса: новая компания, новый контакт с Telegram лида, письмо и согласие сотрудника", () => {
    const payload = toRequestPayload(
      {
        ...emptyRequestForm(),
        company: { id: "9001", name: "ООО Демо", inn: null, crmClientId: null },
        fullName: "Демо",
        phone: "+998900000077",
        summary: "Кабели",
        urgency: "urgent",
        letter: { name: "pismo.pdf", status: "done", id: "f-1" },
        consentMarked: true,
        consentMethod: "paper",
      },
      lead,
      "11111111-1111-4111-8111-111111111111",
    );
    expect(payload).toEqual<RequestFormIn>({
      request_key: "11111111-1111-4111-8111-111111111111",
      lead: "L-2077",
      company: { name: "ООО Демо", inn: null },
      contact: {
        full_name: "Демо",
        position: null,
        phone: "+998900000077",
        email: null,
        use_lead_telegram: false,
      },
      summary: "Кабели",
      urgency: "urgent",
      letter_file_id: "f-1",
      consent: { method: "paper", comment: null },
    });
  });
});

describe("новая компания без лида и без карточки клиента: согласие отмечает сотрудник (D-8)", () => {
  const ctx: RequestContext = {
    lead: null,
    leadChannel: null,
    leadTelegram: null,
    consentGiven: false,
    contacts: [],
  };
  const filled = {
    ...emptyRequestForm(),
    company: { id: "9001", name: "ООО Демо", inn: null, crmClientId: null },
    fullName: "Демо",
    phone: "+998900000077",
    summary: "Кабели",
    letter: { name: "zapiska.pdf", status: "done" as const, id: "f-1", kind: "call_note" as const },
  };

  it("без отметки форма не уходит: ошибка у поля согласия", () => {
    expect(validateRequest(filled, ctx)).toEqual({ consent: "consent" });
  });

  it("с отметкой «по телефону» в теле — способ телефон, а не письмо", () => {
    const state = { ...filled, consentMarked: true, consentMethod: "phone" as const };
    expect(validateRequest(state, ctx)).toEqual({});
    const payload = toRequestPayload(state, ctx, "11111111-1111-4111-8111-111111111111");
    expect(payload.consent).toEqual({ method: "phone", comment: null });
  });

  it("клиент с карточкой — отметка не нужна", () => {
    const state = { ...filled, company: null, clientId: 4 };
    expect(validateRequest(state, { ...ctx, consentGiven: true })).toEqual({});
  });
});

describe("«Создать заявку» из лида и из клиента (D1-2b)", () => {
  it("лид «Просит КП»: поля из переписки, письмо директору, «Что произойдёт»; заявка — в карточке клиента", async () => {
    const panel = await openForm("/crm/leads?lead=L-2041&create=1&panel=open&tab=card");
    expect(selectedLabel(within(panel).getByLabelText("Название компании"))).toBe(
      "ООО Демо-Логистик",
    );
    open(panel, "Контакт");
    expect(within(panel).getByLabelText("Имя")).toHaveValue("Азиз Демо");
    const tick = within(panel).getByRole("checkbox", { name: "Telegram лида (@aziz_demo)" });
    expect(tick).not.toBeChecked();
    expect(
      within(panel).getByText(
        /уведомления, вход в кабинет из мессенджера лида и документы компании/,
      ),
    ).toBeVisible();
    fireEvent.click(tick);
    expect(
      within(panel).getByText(
        /уведомления, вход в кабинет из мессенджера лида и документы компании/,
      ),
    ).toBeVisible();
    open(panel, "Запрос");
    expect(within(panel).getByLabelText("Суть запроса")).toHaveValue("Насосы Н65, 40 т");

    await attach(panel);
    fireEvent.click(within(panel).getByRole("radio", { name: "Срочная" }));

    const submit = await submitButton(panel);
    // Двойной клик — одна заявка: кнопка занята, а ключ формы тот же
    fireEvent.click(submit);
    fireEvent.click(submit);
    expect(await within(panel).findByText("Заявка создана")).toBeVisible();
    expect(requestsOf("ООО Демо-Логистик")).toBe(1);
    const created = readLeads().clients.find((c) => c.name === "ООО Демо-Логистик");
    expect(created?.requests[0]?.letter_file_id).toBeTruthy();
    expect(created?.requests[0]?.urgency).toBe("urgent");
    // Б-7: номер заявки, что дальше и «Открыть заявку»
    expect(await within(panel).findByText("Ждёт резолюции.")).toBeVisible();
    expect(created?.requests[0]?.number).toBeTruthy();
    expect(within(panel).getByText(String(created?.requests[0]?.number))).toBeVisible();
    expect(within(panel).getByRole("link", { name: "Открыть заявку" })).toHaveAttribute(
      "href",
      `/erp/calc/${encodeURIComponent(String(created?.requests[0]?.number))}`,
    );
  });

  it("на проверке сказано, что будет дальше: по настройке, «сразу в расчёт» без ложных обещаний (РЕЗ-1)", async () => {
    const LEAD = "/crm/leads?lead=L-2041&create=1&panel=open&tab=card";
    const says = async (text: string | RegExp) => {
      const panel = await openForm(LEAD);
      open(panel, "Проверка");
      expect(await within(panel).findByText(text)).toBeVisible();
      cleanup();
    };
    await says("Заявка уйдёт на резолюцию, затем в расчёт.");

    updateCompanyMock((state) => {
      state.quote.request_resolution = "never";
    });
    await says("Заявка сразу уйдёт в расчёт ответственному.");

    // расчёт не может встать на сотрудника — причина вслух, обещания нет
    updateCompanyMock((state) => {
      state.quote.request_resolution = "never";
    });
    window.localStorage.setItem("rt-pf-mock-intake-not-ready", "1");
    await says(/Сразу в расчёт нельзя: вы не подключены к расчёту/);
    window.localStorage.removeItem("rt-pf-mock-intake-not-ready");
    resetCompanyMock();
  });

  it("на проверке не обещано, чего не будет: нет ни Telegram, ни e-mail — «Клиенту ничего не уйдёт» (БЕЗ-КАНАЛА-1)", async () => {
    const panel = await openForm("/crm/leads?lead=L-2041&create=1&panel=open&tab=card");
    tickTelegram(panel);
    open(panel, "Проверка");
    expect(await within(panel).findByText(/^Клиент получит:/)).toBeVisible();

    open(panel, "Контакт");
    fireEvent.click(within(panel).getByRole("checkbox", { name: "Telegram лида (@aziz_demo)" }));
    fireEvent.change(within(panel).getByLabelText("Почта"), { target: { value: "" } });
    open(panel, "Проверка");
    expect(
      await within(panel).findByText(
        "Клиенту ничего не уйдёт: у контакта нет почты и мессенджера.",
      ),
    ).toBeVisible();
    expect(within(panel).queryByText(/^Клиент получит:/)).toBeNull();
  });

  it("RESP-CALC: резолюция не нужна — после создания «В расчёте», а не «Ждёт резолюции»", async () => {
    updateCompanyMock((state) => {
      state.quote.request_resolution = "never";
    });
    const panel = await openForm("/crm/leads?lead=L-2041&create=1&panel=open&tab=card");
    tickTelegram(panel);
    open(panel, "Запрос");
    await attach(panel);
    fireEvent.click(await submitButton(panel));
    expect(await within(panel).findByText("Заявка создана")).toBeVisible();
    expect(await within(panel).findByText("В расчёте: резолюция не нужна.")).toBeVisible();
    expect(within(panel).queryByText("Ждёт резолюции.")).toBeNull();
    resetCompanyMock();
  });

  it("учёт недоступен: номера нет, вместо «Ждёт резолюции» — «Не передана в учёт» (Б-7)", async () => {
    window.localStorage.setItem(MOCK_ERP_DOWN_KEY, "1");
    const panel = await openForm("/crm/leads?lead=L-2041&create=1&panel=open&tab=card");
    tickTelegram(panel);
    open(panel, "Запрос");
    await attach(panel);
    fireEvent.click(await submitButton(panel));
    expect(await within(panel).findByText("Заявка создана")).toBeVisible();
    expect(within(panel).getByText(/Не передана в учёт/)).toBeVisible();
    expect(within(panel).queryByText("Ждёт резолюции.")).toBeNull();
    window.localStorage.removeItem(MOCK_ERP_DOWN_KEY);
  });

  it("передача в учёт ещё идёт: «Ждёт резолюции» не обещаем, карточка перечитывается и номер появляется сам (Б-7)", async () => {
    let calls = 0;
    server.use(
      http.get("*/api/v1/crm/clients/:id", ({ params }) => {
        calls += 1;
        const client = readLeads().clients.find((c) => String(c.id) === String(params["id"]));
        if (!client) return HttpResponse.json({}, { status: 404 });
        const requests =
          calls <= 2
            ? client.requests.map((r, i) =>
                i === 0 ? { ...r, number: null, transfer: "pending" as const } : r,
              )
            : client.requests;
        return HttpResponse.json({ ...client, requests, do_not_work: null });
      }),
    );
    const panel = await openForm("/crm/leads?lead=L-2041&create=1&panel=open&tab=card");
    tickTelegram(panel);
    open(panel, "Запрос");
    await attach(panel);
    fireEvent.click(await submitButton(panel));
    expect(await within(panel).findByText("Заявка создана")).toBeVisible();
    expect(within(panel).queryByText("Ждёт резолюции.")).toBeNull();
    expect(within(panel).queryByText(/Не передана в учёт/)).toBeNull();
    // через 2 с карточка перечитана, номер выдан, передача завершена
    expect(
      await within(panel).findByText("Ждёт резолюции.", undefined, { timeout: 8000 }),
    ).toBeVisible();
    expect(calls).toBeGreaterThan(2);
  }, 20000);

  it("сбой сервера оставляет введённое; повтор с тем же ключом создаёт одну заявку", async () => {
    const keys: string[] = [];
    server.use(
      http.post(
        "*/api/v1/crm/requests",
        async ({ request }) => {
          keys.push(((await request.clone().json()) as RequestFormIn).request_key);
          return HttpResponse.json(
            {
              code: "BACKEND_UNAVAILABLE",
              message: "Раздел «Контакты» не отвечает",
              source: "crm",
              details: {},
            },
            { status: 503 },
          );
        },
        { once: true },
      ),
    );
    const panel = await openForm("/crm/leads?lead=L-2044&create=1&panel=open&tab=card");
    open(panel, "Запрос");
    fireEvent.change(within(panel).getByLabelText("Суть запроса"), {
      target: { value: "Задвижки, 300 шт, до конца месяца" },
    });
    await attach(panel);
    fireEvent.click(await submitButton(panel));
    expect(
      await within(panel).findByText(
        "Не удалось создать заявку. Данные формы сохранены — повторите",
      ),
    ).toBeVisible();
    expect(within(panel).getByLabelText("Суть запроса")).toHaveValue(
      "Задвижки, 300 шт, до конца месяца",
    );

    // Текст ошибки появляется раньше, чем AntD снимает с кнопки «загрузку» (отдельная перерисовка после ответа),
    // а клик по кнопке в загрузке AntD игнорирует: на загруженном раннере CI повтор терялся.
    const submit = await submitButton(panel);
    await waitFor(() => {
      expect(submit).not.toHaveClass("ant-btn-loading");
    });
    fireEvent.click(submit);
    // Повтор идёт после ответа 503 и полной перерисовки формы: на загруженном раннере CI это дольше
    // секунды по умолчанию у findBy*.
    expect(
      await within(panel).findByText("Заявка создана", undefined, { timeout: 5000 }),
    ).toBeVisible();
    expect(keys).toHaveLength(1);
    expect(readLeads().keys[keys[0] ?? ""]).toBeDefined();
    expect(requestsOf("ООО Демо-Строй")).toBe(1);
  });

  it("шаг готов по тому же валидатору: требования видны на шаге после ухода с него, «Осталось» — на проверке, кнопка недоступна", async () => {
    // компания не выбрана: подсказка из переписки в поле только серым
    const panel = await openForm("/crm/leads?lead=L-2044&create=1&panel=open&tab=card", false);
    expect(within(panel).getByText("ООО Демо-Строй")).toBeVisible();
    fireEvent.change(within(panel).getByLabelText("Суть запроса"), { target: { value: " " } });
    // пока с шага не уходили, он не пестрит требованиями
    expect(within(panel).queryByText("Чтобы шаг был готов:")).toBeNull();
    open(panel, "Запрос");
    // «Клиент» покинут с невыполненным: отметка у заголовка, требование на самом шаге, поле помечено
    expect(within(panel).getByRole("button", { name: /^Клиент.*нужно исправить/i })).toBeVisible();
    expect(within(panel).getByLabelText("Название компании")).toHaveAttribute(
      "aria-invalid",
      "true",
    );
    // шаг «Запрос» открыт впервые: его требования не показаны, галочки у него нет
    expect(within(panel).queryByText("Опишите суть запроса")).toBeNull();

    const submit = await submitButton(panel);
    expect(submit).toBeDisabled();
    const list = remainingList(panel);
    expect(within(list).getByText(/Выберите компанию/)).toBeVisible();
    expect(within(list).getByText(/Опишите суть запроса/)).toBeVisible();
    expect(submit).toHaveAttribute("aria-describedby", list.id);
    // ссылка из списка ведёт на шаг, где это исправить
    fireEvent.click(within(list).getByRole("button", { name: "Клиент" }));
    expect(within(panel).getByLabelText("Название компании")).toBeVisible();
    expect(readLeads().clients.some((c) => c.name === "ООО Демо-Строй")).toBe(false);
  });

  it("шаг с выполненным ставит галочку только тем же валидатором: «Запрос» без файла и «Контакт» без согласия не готовы", async () => {
    const panel = await openForm("/crm/leads?lead=L-2077&create=1&panel=open&tab=card");
    open(panel, "Контакт");
    open(panel, "Запрос");
    open(panel, "Проверка и отправка");
    // суть из лида есть, но основания нет — шаг «Запрос» не получил галочку и показывает требование
    expect(stepHead(panel, "Запрос")).toHaveTextContent(/нужно исправить/i);
    // согласия нет — то же у «Контакта»
    expect(stepHead(panel, "Контакт")).toHaveTextContent(/нужно исправить/i);
    expect(within(panel).getByRole("button", { name: /^Создать заявку/ })).toBeDisabled();
  });

  it("лид без согласия (звонок): согласие — на шаге «Контакт»; без отметки кнопка недоступна, с отметкой «по телефону» — заявка", async () => {
    const panel = await openForm("/crm/leads?lead=L-2077&create=1&panel=open&tab=card");
    open(panel, "Контакт");
    expect(within(panel).getByText("Основания обработки данных ещё нет.")).toBeVisible();
    await attach(panel);
    // в «Запросе» согласия больше нет
    open(panel, "Запрос");
    expect(within(panel).queryByText("Основания обработки данных ещё нет.")).not.toBeVisible();

    const blocked = await submitButton(panel);
    expect(blocked).toBeDisabled();
    expect(
      within(remainingList(panel)).getByText(/Без основания обработки данных заявку не создать/),
    ).toBeVisible();

    open(panel, "Контакт");
    fireEvent.click(within(panel).getByRole("checkbox", { name: "Основание получено" }));
    const submit = await submitButton(panel);
    expect(submit).toBeEnabled();
    fireEvent.click(submit);
    expect(await within(panel).findByText("Заявка создана")).toBeVisible();
  });

  it("из карточки клиента: основной контакт по умолчанию, заявка добавляется к клиенту", async () => {
    const before = requestsOf("ООО Ровно-Сервис Демо");
    const panel = await openForm("/crm/clients?client=3&create=1&panel=open&tab=card");
    // клиент уже выбран: форма открыта на «Контакте», клиент — в строке итога первой секции
    expect(
      await within(panel).findByRole("button", { name: /^Клиент.*ООО Ровно-Сервис Демо/ }),
    ).toBeVisible();
    expect(within(panel).queryByLabelText("Название компании")).toBeNull();
    expect(within(panel).queryByRole("group", { name: "Основание обработки данных" })).toBeNull();
    await waitFor(() => {
      expect(within(panel).getByText(/^Бобур Снабженцев.* — Telegram/)).toBeVisible();
    });
    open(panel, "Запрос");
    fireEvent.change(within(panel).getByLabelText("Суть запроса"), {
      target: { value: "Накладки профильные" },
    });
    await attach(panel);
    fireEvent.click(await submitButton(panel));
    expect(await within(panel).findByText("Заявка создана")).toBeVisible();
    expect(requestsOf("ООО Ровно-Сервис Демо")).toBe(before + 1);
  });
});

describe("выбор компании в мастере не подменяет контакт лида (находка 10)", () => {
  it("лид со звонка: после выбора компании контакт лида остаётся, согласие не снимается, контакт компании выбирается явно", async () => {
    const sent: RequestFormIn[] = [];
    server.use(
      http.post("*/api/v1/crm/requests", async ({ request }) => {
        sent.push((await request.clone().json()) as RequestFormIn);
        return undefined;
      }),
    );
    const panel = await openForm("/crm/leads?lead=L-2077&create=1&panel=open&tab=card", false);
    open(panel, "Контакт");
    // согласие отмечено до выбора компании
    fireEvent.click(within(panel).getByRole("checkbox", { name: "Основание получено" }));
    open(panel, "Клиент");
    await pickCompany(
      within(panel).getByLabelText("Название компании"),
      "Насос",
      "ООО Насос-Сервис Демо",
    );
    open(panel, "Контакт");
    // карточка клиента загрузилась — контакты компании доступны для явного выбора
    await waitFor(() => {
      expect(within(panel).getByLabelText("Контакт клиента")).toBeInTheDocument();
    });
    // выбран «Новый контакт» с данными лида, а не основной контакт компании
    expect(selectedLabel(within(panel).getByLabelText("Контакт клиента"))).toBe("Новый контакт");
    expect(within(panel).getByLabelText("Имя")).toHaveValue("Звонок Демо");
    expect(within(panel).getByLabelText("Телефон")).toHaveValue("+998900000077");
    expect(within(panel).getByRole("checkbox", { name: "Основание получено" })).toBeChecked();

    await attach(panel);
    open(panel, "Запрос");
    fireEvent.click(await submitButton(panel));
    expect(await within(panel).findByText("Заявка создана")).toBeVisible();
    expect(sent[0]?.client_id).toBe(3);
    expect(sent[0]?.contact).toMatchObject({
      full_name: "Звонок Демо",
      phone: "+998900000077",
    });
    expect(sent[0]?.contact).not.toHaveProperty("contact_id");
    expect(sent[0]?.consent).toBeDefined();
  });

  it("человек лида — контакт компании: форма не угадывает, сервер отвечает 409, сотрудник выбирает «Это он же» или «Другой человек»", async () => {
    const sent: RequestFormIn[] = [];
    server.use(
      http.get("*/api/v1/crm/clients/:id", ({ params }) => {
        const client = readLeads().clients.find((c) => String(c.id) === String(params["id"]));
        if (!client) return HttpResponse.json({}, { status: 404 });
        const known = {
          id: 33,
          name: "Звонок Знакомый",
          position: null,
          phone: "+998 90 000-00-77",
          email: null,
          telegram: null,
          channels: ["phone" as const],
          preferred_channel: null,
          is_primary: false,
        };
        return HttpResponse.json({
          ...client,
          contacts: [...client.contacts, known],
          do_not_work: null,
        });
      }),
      http.post("*/api/v1/crm/requests", async ({ request }) => {
        const body = (await request.clone().json()) as RequestFormIn;
        sent.push(body);
        // Правило совпадения — только на сервере: он называет контакт, форма его не выбирает
        if (body.contact.contact_id === undefined && !body.contact.new_person) {
          return HttpResponse.json(
            {
              code: "CONFLICT",
              message: "match",
              details: {
                reason: "contact_matches_existing",
                contact_id: 33,
                contact_name: "Звонок Знакомый",
                contact_channel: "phone",
              },
            },
            { status: 409 },
          );
        }
        return undefined;
      }),
    );
    const panel = await openForm("/crm/leads?lead=L-2077&create=1&panel=open&tab=card", false);
    await pickCompany(
      within(panel).getByLabelText("Название компании"),
      "Насос",
      "ООО Насос-Сервис Демо",
    );
    open(panel, "Контакт");
    const pick = await waitFor(() => within(panel).getByLabelText("Контакт клиента"));
    // телефон лида совпадает с контактом компании, но форма сама ничего не подменяет и не подсказывает
    expect(selectedLabel(pick)).toBe("Новый контакт");
    expect(within(panel).queryByText(/Это он же/)).toBeNull();
    fireEvent.click(within(panel).getByRole("checkbox", { name: "Основание получено" }));
    await attach(panel);
    fireEvent.click(await submitButton(panel));
    expect(await within(panel).findByText(/Это он же — Звонок Знакомый/)).toBeVisible();
    expect(sent).toHaveLength(1);
    expect(sent[0]?.contact).not.toHaveProperty("contact_id");
    // выбор не сделан — заявка не уходит, причина названа
    expect(await submitButton(panel)).toBeDisabled();

    open(panel, "Контакт");
    fireEvent.click(within(panel).getByRole("radio", { name: /Это он же/ }));
    fireEvent.click(await submitButton(panel));
    expect(await within(panel).findByText("Заявка создана")).toBeVisible();
    expect(sent[1]?.contact).toEqual({ contact_id: 33 });
    expect(sent[1]?.consent).toBeDefined();
  });

  it("«Это другой человек»: в заявку уходит новый контакт с new_person, сервер его создаёт", async () => {
    const sent: RequestFormIn[] = [];
    server.use(
      http.post("*/api/v1/crm/requests", async ({ request }) => {
        const body = (await request.clone().json()) as RequestFormIn;
        sent.push(body);
        if (!body.contact.new_person) {
          return HttpResponse.json(
            {
              code: "CONFLICT",
              message: "match",
              details: {
                reason: "contact_matches_existing",
                contact_id: 32,
                contact_name: "Лола Бухгалтерова",
                contact_channel: "email",
              },
            },
            { status: 409 },
          );
        }
        return undefined;
      }),
    );
    const panel = await openForm("/crm/leads?lead=L-2077&create=1&panel=open&tab=card", false);
    await pickCompany(
      within(panel).getByLabelText("Название компании"),
      "Насос",
      "ООО Насос-Сервис Демо",
    );
    open(panel, "Контакт");
    await waitFor(() => within(panel).getByLabelText("Контакт клиента"));
    fireEvent.click(within(panel).getByRole("checkbox", { name: "Основание получено" }));
    await attach(panel);
    fireEvent.click(await submitButton(panel));
    await within(panel).findByText(/Лола Бухгалтерова/);
    open(panel, "Контакт");
    fireEvent.click(await within(panel).findByRole("radio", { name: "Это другой человек" }));
    fireEvent.click(await submitButton(panel));
    expect(await within(panel).findByText("Заявка создана")).toBeVisible();
    expect(sent[1]?.contact).toMatchObject({ full_name: "Звонок Демо", new_person: true });
    expect(sent[1]?.contact).not.toHaveProperty("contact_id");
  });

  /** Мок сервера: любой «новый человек» без явного выбора — 409 с контактом 33 (правило совпадения только на сервере) */
  function matchOnServer(sent: RequestFormIn[]) {
    return http.post("*/api/v1/crm/requests", async ({ request }) => {
      const body = (await request.clone().json()) as RequestFormIn;
      sent.push(body);
      if (body.contact.contact_id === undefined && !body.contact.new_person) {
        return HttpResponse.json(
          {
            code: "CONFLICT",
            message: "match",
            details: {
              reason: "contact_matches_existing",
              contact_id: 99,
              contact_name: "Сервер Назвал",
              contact_channel: "phone",
            },
          },
          { status: 409 },
        );
      }
      return undefined;
    });
  }

  it("совпадение и выбор сбрасываются, когда меняются телефон, почта или компания: следующая отправка идёт без new_person и contact_id", async () => {
    const sent: RequestFormIn[] = [];
    server.use(matchOnServer(sent));
    const panel = await openForm("/crm/leads?lead=L-2077&create=1&panel=open&tab=card", false);
    await pickCompany(
      within(panel).getByLabelText("Название компании"),
      "Насос",
      "ООО Насос-Сервис Демо",
    );
    open(panel, "Контакт");
    await waitFor(() => within(panel).getByLabelText("Контакт клиента"));
    fireEvent.click(within(panel).getByRole("checkbox", { name: "Основание получено" }));
    await attach(panel);

    const chooseOther = async () => {
      fireEvent.click(await submitButton(panel));
      open(panel, "Контакт");
      fireEvent.click(await within(panel).findByRole("radio", { name: "Это другой человек" }));
    };
    const expectDropped = async (count: number) => {
      expect(within(panel).queryByRole("radio", { name: "Это другой человек" })).toBeNull();
      fireEvent.click(await submitButton(panel));
      await waitFor(() => {
        expect(sent).toHaveLength(count);
      });
      expect(sent[count - 1]?.contact).not.toHaveProperty("new_person");
      expect(sent[count - 1]?.contact).not.toHaveProperty("contact_id");
    };

    await chooseOther();
    expect(sent).toHaveLength(1);
    open(panel, "Контакт");
    fireEvent.change(within(panel).getByLabelText("Телефон"), {
      target: { value: "+998901112233" },
    });
    await expectDropped(2);

    await within(panel).findByRole("radio", { name: "Это другой человек" });
    fireEvent.click(within(panel).getByRole("radio", { name: "Это другой человек" }));
    fireEvent.change(within(panel).getByLabelText("Почта"), {
      target: { value: "x@example.test" },
    });
    await expectDropped(3);

    await within(panel).findByRole("radio", { name: "Это другой человек" });
    fireEvent.click(within(panel).getByRole("radio", { name: "Это другой человек" }));
    open(panel, "Клиент");
    await pickCompany(
      within(panel).getByLabelText("Название компании"),
      "Демо-Путь",
      "АО «Демо-Путь»",
    );
    open(panel, "Контакт");
    await expectDropped(4);
  });

  it("компания без карточки в форме, клиента нашёл сервер: «Это он же» принимается без списка контактов, в заявку уходит contact_id", async () => {
    const sent: RequestFormIn[] = [];
    server.use(matchOnServer(sent));
    const panel = await openForm("/crm/leads?lead=L-2077&create=1&panel=open&tab=card", false);
    await pickCompany(
      within(panel).getByLabelText("Название компании"),
      "Поставщик",
      "ООО «Поставщик Север»",
    );
    open(panel, "Контакт");
    expect(within(panel).queryByLabelText("Контакт клиента")).toBeNull();
    fireEvent.click(within(panel).getByRole("checkbox", { name: "Основание получено" }));
    await attach(panel);
    fireEvent.click(await submitButton(panel));
    open(panel, "Контакт");
    fireEvent.click(await within(panel).findByRole("radio", { name: /Это он же — Сервер Назвал/ }));
    // имя и канал берутся из ответа сервера, ошибки «Выберите контакт» нет
    fireEvent.click(await submitButton(panel));
    expect(await within(panel).findByText("Заявка создана")).toBeVisible();
    expect(sent[1]?.contact).toEqual({ contact_id: 99 });
  });

  it("«Это другой человек»: на проверке контакт назван новым", async () => {
    server.use(matchOnServer([]));
    const panel = await openForm("/crm/leads?lead=L-2077&create=1&panel=open&tab=card", false);
    await pickCompany(
      within(panel).getByLabelText("Название компании"),
      "Поставщик",
      "ООО «Поставщик Север»",
    );
    open(panel, "Контакт");
    fireEvent.click(within(panel).getByRole("checkbox", { name: "Основание получено" }));
    await attach(panel);
    fireEvent.click(await submitButton(panel));
    open(panel, "Контакт");
    fireEvent.click(await within(panel).findByRole("radio", { name: "Это другой человек" }));
    open(panel, "Проверка и отправка");
    expect(stepHead(panel, "Контакт")).toHaveTextContent("Новый контакт: Звонок Демо");
  });

  it("лид привязан к клиенту, телефон равен неосновному контакту: выбран он, а не основной контакт компании", async () => {
    const sent: RequestFormIn[] = [];
    server.use(
      http.post("*/api/v1/crm/requests", async ({ request }) => {
        sent.push((await request.clone().json()) as RequestFormIn);
        return undefined;
      }),
    );
    const panel = await openForm("/crm/leads?lead=L-2100&create=1&panel=open&tab=card", false);
    open(panel, "Контакт");
    const pick = await waitFor(() => within(panel).getByLabelText("Контакт клиента"));
    await waitFor(() => {
      expect(selectedLabel(pick)).toContain("Малика Тестова");
    });
    expect(selectedLabel(pick)).not.toContain("Бобур");
    await attach(panel);
    fireEvent.click(await submitButton(panel));
    expect(await within(panel).findByText("Заявка создана")).toBeVisible();
    expect(sent[0]?.contact).toEqual({ contact_id: 33 });
  });

  it("лид привязан к клиенту, телефон не равен ни одному контакту: человек лида — новый контакт, основной контакт не подставляется", async () => {
    const sent: RequestFormIn[] = [];
    server.use(
      http.post("*/api/v1/crm/requests", async ({ request }) => {
        sent.push((await request.clone().json()) as RequestFormIn);
        return undefined;
      }),
    );
    const panel = await openForm("/crm/leads?lead=L-2101&create=1&panel=open&tab=card", false);
    open(panel, "Контакт");
    const pick = await waitFor(() => within(panel).getByLabelText("Контакт клиента"));
    expect(selectedLabel(pick)).toBe("Новый контакт");
    expect(within(panel).getByLabelText("Имя")).toHaveValue("Новый Человек");
    expect(within(panel).getByLabelText("Телефон")).toHaveValue("+998909990000");
    await attach(panel);
    fireEvent.click(await submitButton(panel));
    expect(await within(panel).findByText("Заявка создана")).toBeVisible();
    expect(sent[0]?.contact).toMatchObject({ full_name: "Новый Человек", phone: "+998909990000" });
    expect(sent[0]?.contact).not.toHaveProperty("contact_id");
  });

  it("контакт компании выбирается явно: тогда в заявку уходит он", async () => {
    const sent: RequestFormIn[] = [];
    server.use(
      http.post("*/api/v1/crm/requests", async ({ request }) => {
        sent.push((await request.clone().json()) as RequestFormIn);
        return undefined;
      }),
    );
    const panel = await openForm("/crm/leads?lead=L-2077&create=1&panel=open&tab=card", false);
    await pickCompany(
      within(panel).getByLabelText("Название компании"),
      "Насос",
      "ООО Насос-Сервис Демо",
    );
    open(panel, "Контакт");
    const pick = await waitFor(() => within(panel).getByLabelText("Контакт клиента"));
    await chooseOption(pick, "Лола Бухгалтерова, Бухгалтер — Почта");
    expect(within(panel).queryByLabelText("Имя")).toBeNull();
    fireEvent.click(within(panel).getByRole("checkbox", { name: "Основание получено" }));
    await attach(panel);
    fireEvent.click(await submitButton(panel));
    expect(await within(panel).findByText("Заявка создана")).toBeVisible();
    expect(sent[0]?.contact).toEqual({ contact_id: 32 });
  });
});

describe("«Создать · Заявка» второй раз (Б-6)", () => {
  it("при открытой форме метка `fresh` начинает форму заново, а смена адреса окном — нет", async () => {
    signIn("manager@demo.example");
    const { router } = renderAt("/crm/clients?create=1&panel=open&tab=card");
    const panel = await panelEl();
    await within(panel).findByRole("form", { name: "Создать заявку" });
    open(panel, "Запрос");
    fireEvent.change(within(panel).getByLabelText("Суть запроса"), {
      target: { value: "Накладки профильные" },
    });
    await router.navigate("/crm/clients?create=1&panel=open&tab=card", { replace: true });
    expect(within(panel).getByLabelText("Суть запроса")).toHaveValue("Накладки профильные");
    await router.navigate("/crm/clients?create=1&panel=open&tab=card", { state: { fresh: 1 } });
    await waitFor(() => {
      expect(within(panel).queryByDisplayValue("Накладки профильные")).toBeNull();
    });
  });
});

describe("компания с отметкой «Не работать» (Х-8, Б-6)", () => {
  const ctx: RequestContext = {
    lead: null,
    leadChannel: null,
    leadTelegram: null,
    consentGiven: true,
    contacts: [],
    doNotWork: true,
  };

  it("валидатор: отметка закрывает заявку даже у выбранного клиента", () => {
    const state = { ...emptyRequestForm(), clientId: 3 };
    expect(validateRequest(state, ctx).company).toBe("do_not_work");
    expect(validateRequest(state, { ...ctx, doNotWork: false }).company).toBeUndefined();
  });

  it("форма: полоса «С компанией не работаем», «Создать заявку» недоступна, в «Осталось» названа причина", async () => {
    resetMarks();
    setMark("1003", "ООО Ровно-Сервис Демо", {
      reason: "Спор по оплате",
      set_by: "Менеджер Демо",
      set_at: "2026-11-23T09:30:00Z",
      until: null,
    });
    const panel = await openForm("/crm/clients?client=3&create=1&panel=open&tab=card");
    expect(
      await within(panel).findByText(/С компанией не работаем: Спор по оплате/),
    ).toBeInTheDocument();
    open(panel, "Проверка и отправка");
    await waitFor(() => {
      expect(remainingList(panel)).toHaveTextContent(
        "С компанией не работаем: заявку создать нельзя",
      );
    });
    expect(within(panel).getByRole("button", { name: /Создать заявку/ })).toBeDisabled();
    resetMarks();
  });
});

describe("компания и человек выбираются, а не вписываются (ЕД-6)", () => {
  it("компания — любой контрагент без клиента CRM: заявка уходит с названием и ИНН, человек из карточки заполняет контакт", async () => {
    let asked: URLSearchParams | undefined;
    const sent: RequestFormIn[] = [];
    server.use(
      http.get("*/people/counterparties", ({ request }) => {
        asked = new URL(request.url).searchParams;
        return undefined;
      }),
      http.post("*/api/v1/crm/requests", async ({ request }) => {
        sent.push((await request.clone().json()) as RequestFormIn);
        return undefined;
      }),
    );
    const panel = await openForm("/crm/leads?lead=L-2044&create=1&panel=open&tab=card", false);
    const company = within(panel).getByLabelText("Название компании");
    // вписанный текст компанией не становится: «Осталось» всё ещё просит выбор
    searchCompany(company, "ГНИ");
    await waitFor(() => {
      expect(asked?.get("role")).toBe("client");
    });
    expect(within(remainingList(panel)).getByText(/Выберите компанию/)).toBeInTheDocument();
    // компания есть среди контрагентов, но не клиент CRM — её выбирают, заявка сделает её клиентом
    await pickCompany(company, "ГНИ", "ГНИ Мирабадского района");
    // ВХОД-1: без карточки клиента форма говорит, что карточка заведётся с заявкой, а не падает на отправке
    expect(within(panel).getByText(/ещё нет карточки клиента/)).toBeVisible();

    open(panel, "Контакт");
    const person = within(panel).getByLabelText("Человек из карточки компании");
    await chooseOption(person, "Абдуллаев Б. Т.");
    expect(within(panel).getByLabelText("Имя")).toHaveValue("Абдуллаев Б. Т.");
    expect(within(panel).getByLabelText("Должность")).toHaveValue("Начальник отдела");
    expect(within(panel).getByLabelText("Почта")).toHaveValue("abdullaev@gni.example");

    open(panel, "Запрос");
    fireEvent.change(within(panel).getByLabelText("Суть запроса"), {
      target: { value: "Задвижки" },
    });
    await attach(panel);
    fireEvent.click(await submitButton(panel));
    expect(await within(panel).findByText("Заявка создана")).toBeVisible();
    expect(sent).toHaveLength(1);
    expect(sent[0]?.client_id).toBeUndefined();
    expect(sent[0]?.company).toEqual({ name: "ГНИ Мирабадского района", inn: "200145778" });
    expect(sent[0]?.contact).toMatchObject({
      full_name: "Абдуллаев Б. Т.",
      position: "Начальник отдела",
      email: "abdullaev@gni.example",
    });
  });

  it("компания уже клиент CRM: в заявку уходит id клиента, названия и ИНН в теле нет", () => {
    const payload = toRequestPayload(
      {
        ...emptyRequestForm(),
        company: { id: "7", name: "АО «Демо-Путь»", inn: "300000777", crmClientId: 41 },
        clientId: 41,
        clientName: "АО «Демо-Путь»",
        contactId: 5,
        summary: "Кабели",
        letter: { name: "pismo.pdf", status: "done", id: "f-1" },
      },
      { lead: null, leadChannel: null, leadTelegram: null, consentGiven: true, contacts: [] },
      "11111111-1111-4111-8111-111111111111",
    );
    expect(payload.client_id).toBe(41);
    expect(payload.company).toBeUndefined();
  });
});

describe("письмо директору: из переписки и при сбое загрузки", () => {
  it("«В заявку» у файла клиента в «Ждут ответа» — форма с этим файлом как письмом директору", async () => {
    signIn("manager@demo.example");
    const { router } = renderAt("/crm/messages?lead=L-2041");
    const button = await screen.findByRole(
      "link",
      { name: "В заявку: Заявка-демо.pdf — письмом на согласование" },
      { timeout: 10_000 },
    );
    fireEvent.click(button);
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/crm/leads");
    });
    const panel = await panelEl();
    await within(panel).findByRole("form", { name: "Создать заявку" });
    await addCompany(within(panel).getByLabelText("Название компании"), "ООО Демо-Логистик");
    tickTelegram(panel);
    open(panel, "Запрос");
    expect(await within(panel).findByText("Загружено: письмо-директору.pdf")).toBeVisible();
    fireEvent.click(await submitButton(panel));
    expect(await within(panel).findByText("Заявка создана")).toBeVisible();
    const created = readLeads().clients.find((c) => c.name === "ООО Демо-Логистик");
    expect(created?.requests[0]?.letter_file_id).toBeTruthy();
  });

  it("лид с файлом клиента: форма сама берёт его как письмо директору, без «В заявку» (ЛИД-ФАЙЛ-1)", async () => {
    let copies = 0;
    server.events.on("request:start", ({ request }) => {
      if (request.url.includes("/crm/request-files/from-message")) copies += 1;
    });
    const panel = await openForm("/crm/leads?lead=L-2041&create=1&panel=open&tab=card");
    tickTelegram(panel);
    open(panel, "Запрос");
    expect(await within(panel).findByText("Загружено: письмо-директору.pdf")).toBeVisible();
    expect(copies).toBe(1);
    fireEvent.click(await submitButton(panel));
    expect(await within(panel).findByText("Заявка создана")).toBeVisible();
    const created = readLeads().clients.find((c) => c.name === "ООО Демо-Логистик");
    expect(created?.requests[0]?.letter_file_id).toBeTruthy();
    server.events.removeAllListeners();
  });

  it("Telegram-лид с голосовым: голосовое не становится письмом, остаётся записка о запросе (ЛИД-ФАЙЛ-1)", async () => {
    const state = readMessages();
    const thread = state.leads.find((l) => l.item.lead === "L-2041")?.messages ?? [];
    for (const message of thread) message.attachments = [];
    const last = thread.filter((m) => m.author === "lead").at(-1);
    if (!last) throw new Error("нет сообщения клиента");
    last.attachments = [
      { index: 0, name: "voice.ogg", mime: "audio/ogg", size: 9_000, url: "/api/v1/x/0" },
      {
        index: 1,
        name: "sticker.webp.tgs",
        mime: "application/x-tgsticker",
        size: 900,
        url: "/api/v1/x/1",
      },
    ];
    writeMessages(state);
    let copies = 0;
    server.events.on("request:start", ({ request }) => {
      if (request.url.includes("/crm/request-files/from-message")) copies += 1;
    });
    const panel = await openForm("/crm/leads?lead=L-2041&create=1&panel=open&tab=card");
    open(panel, "Запрос");
    expect(within(panel).queryByText(/Загружено: письмо-директору/)).toBeNull();
    expect(copies).toBe(0);
    server.events.removeAllListeners();
  });

  it("два файла клиента: основанием берётся самый новый, не первый (повторное обращение)", async () => {
    const state = readMessages();
    const thread = state.leads.find((l) => l.item.lead === "L-2041")?.messages ?? [];
    const old = thread.find((m) => m.attachments.length > 0);
    const newest = thread.filter((m) => m.author === "lead").at(-1);
    if (!old || !newest || old.id === newest.id) throw new Error("нет двух сообщений клиента");
    newest.attachments = [
      {
        index: 0,
        name: "новый-запрос.docx",
        mime: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        size: 5_000,
        url: "/api/v1/x/0",
      },
    ];
    writeMessages(state);
    const asked: { message: number; index: number }[] = [];
    server.events.on("request:start", ({ request }) => {
      if (request.url.includes("/crm/request-files/from-message"))
        void request
          .clone()
          .json()
          .then((body) => asked.push(body as { message: number; index: number }));
    });
    const panel = await openForm("/crm/leads?lead=L-2041&create=1&panel=open&tab=card");
    open(panel, "Запрос");
    expect(await within(panel).findByText(/Загружено:/)).toBeVisible();
    await waitFor(() => {
      expect(asked).toHaveLength(1);
    });
    expect(asked[0]?.message).toBe(newest.id);
    server.events.removeAllListeners();
  });

  it("лид без файлов клиента: основание не подставляется, файл просят приложить", async () => {
    let copies = 0;
    server.events.on("request:start", ({ request }) => {
      if (request.url.includes("/crm/request-files/from-message")) copies += 1;
    });
    const panel = await openForm("/crm/leads?lead=L-2044&create=1&panel=open&tab=card");
    expect(await submitButton(panel)).toBeDisabled();
    expect(copies).toBe(0);
    server.events.removeAllListeners();
  });

  it("чужой лид по адресу `create=1`: формы нет, вложение в EDS не копируется", async () => {
    const state = readLeads();
    const other = { id: "u-other", name: "Другой Менеджер", initials: "ДМ" };
    const lead = state.leads.find((l) => l.row.lead === "L-2041");
    if (!lead) throw new Error("нет L-2041");
    lead.row.assigned = other;
    lead.card.assigned = other;
    writeLeads(state);
    let copies = 0;
    server.events.on("request:start", ({ request }) => {
      if (request.url.includes("/crm/request-files/from-message")) copies += 1;
    });
    signIn("manager@demo.example");
    renderAt("/crm/leads?lead=L-2041&create=1&letter=2041000-0&panel=open&tab=card");
    const panel = await panelEl();
    expect(await within(panel).findByText("Лида ведёт другой сотрудник")).toBeVisible();
    expect(within(panel).queryByRole("form", { name: "Создать заявку" })).toBeNull();
    expect(copies).toBe(0);
    server.events.removeAllListeners();
  });

  it("без основания и со сбоем загрузки заявка не уходит (план 0.4, FR-9)", async () => {
    const panel = await openForm("/crm/leads?lead=L-2044&create=1&panel=open&tab=card");
    expect(await submitButton(panel)).toBeDisabled();
    expect(
      within(remainingList(panel)).getByText(/Приложите письмо клиента или файл запроса/),
    ).toBeVisible();
    expect(requestsOf("ООО Демо-Строй")).toBe(0);

    open(panel, "Запрос");
    fireEvent.change(within(panel).getByLabelText("Письмо или файл запроса"), {
      target: { files: [new File(["MZ"], "virus.exe", { type: "application/x-msdownload" })] },
    });
    expect(
      await within(panel).findByText(
        "Подходит PDF, изображение или файл Word, Excel или PowerPoint",
      ),
    ).toBeVisible();
    expect(await submitButton(panel)).toBeDisabled();
    expect(within(remainingList(panel)).getByText(/Файл не загрузился — выберите/)).toBeVisible();
    expect(requestsOf("ООО Демо-Строй")).toBe(0);

    open(panel, "Запрос");
    fireEvent.click(within(panel).getByRole("button", { name: "Убрать файл" }));
    await attach(panel, "zapros.pdf");
    fireEvent.click(await submitButton(panel));
    expect(await within(panel).findByText("Заявка создана")).toBeVisible();
  });
});

describe("черновик заявки и лид из Telegram без согласия (СЦ-6)", () => {
  const PATH = "/crm/leads?lead=L-2044&create=1&panel=open&tab=card";

  it("закрыли форму — при открытии «Продолжить / Начать заново»; молча ничего не подставляется; ключ формы и файл те же", async () => {
    const panel = await openForm(PATH);
    open(panel, "Запрос");
    fireEvent.change(within(panel).getByLabelText("Суть запроса"), {
      target: { value: "Задвижки, 300 шт, до конца месяца" },
    });
    await attach(panel, "zapros.pdf");
    const stored = window.sessionStorage.getItem(
      Object.keys(window.sessionStorage).find((k) => k.includes("request-draft")) ?? "",
    );
    const draftKey = (JSON.parse(stored ?? "{}") as { requestKey?: string }).requestKey;
    expect(draftKey).toBeTruthy();

    cleanup();
    const again = await openForm(PATH);
    expect(within(again).getByText(/Есть черновик заявки от/)).toBeVisible();
    open(again, "Запрос");
    expect(within(again).getByLabelText("Суть запроса")).not.toHaveValue(
      "Задвижки, 300 шт, до конца месяца",
    );

    fireEvent.click(within(again).getByRole("button", { name: "Продолжить" }));
    expect(within(again).queryByText(/Есть черновик заявки от/)).toBeNull();
    expect(within(again).getByLabelText("Суть запроса")).toHaveValue(
      "Задвижки, 300 шт, до конца месяца",
    );
    expect(within(again).getByText("Загружено: zapros.pdf")).toBeVisible();
    fireEvent.click(await submitButton(again));
    expect(await within(again).findByText("Заявка создана")).toBeVisible();
    // ключ из черновика: повтор после потерянного ответа вернёт ту же заявку; созданная заявка стирает черновик
    expect(Object.keys(readLeads().keys)).toContain(draftKey);
    expect(Object.keys(window.sessionStorage).some((k) => k.includes("request-draft"))).toBe(false);
  });

  it("«Начать заново» стирает черновик, форма — с данными лида", async () => {
    const panel = await openForm(PATH, false);
    open(panel, "Запрос");
    fireEvent.change(within(panel).getByLabelText("Суть запроса"), { target: { value: "Другое" } });
    cleanup();
    const again = await openForm(PATH, false);
    fireEvent.click(within(again).getByRole("button", { name: "Начать заново" }));
    expect(within(again).queryByText(/Есть черновик заявки от/)).toBeNull();
    open(again, "Запрос");
    expect(within(again).getByLabelText("Суть запроса")).not.toHaveValue("Другое");
    cleanup();
    const third = await openForm(PATH, false);
    // форму не меняли — черновика нет
    expect(within(third).queryByText(/Есть черновик заявки от/)).toBeNull();
  });

  it("лид из Telegram без согласия: вместо формы причина — отметить согласие здесь нельзя", async () => {
    const state = readLeads();
    const lead = state.leads.find((l) => l.row.lead === "L-2041");
    if (!lead) throw new Error("нет L-2041");
    lead.card.consent = { given_at: null, method: null };
    writeLeads(state);
    signIn("manager@demo.example");
    renderAt("/crm/leads?lead=L-2041&create=1&panel=open&tab=card");
    const panel = await panelEl();
    expect(await within(panel).findByText(/Лид из Telegram даёт согласие в боте/)).toBeVisible();
    expect(within(panel).queryByRole("form", { name: "Создать заявку" })).toBeNull();
  });
});

describe("основание заявки без согласия", () => {
  it("Telegram: согласие даёт только бот, остальные каналы — отметка на шаге «Контакт»", () => {
    expect(noteConsentBlock("telegram", false)).toBe("via_bot");
    expect(noteConsentBlock("web", false)).toBe("mark");
    expect(noteConsentBlock("phone", false)).toBe("mark");
    expect(noteConsentBlock("telegram", true)).toBeNull();
  });
});

describe("кнопка «Создать заявку»: решает ответ CRM", () => {
  const me = (resources: Record<string, "full" | "read">) =>
    ({ id: "7", resources }) as unknown as Me;

  it("нужно право на клиентов и «да» от CRM; ведущего экран не сравнивает, администратора в правиле нет", () => {
    const manager = me({ "crm.clients": "full" });
    expect(canCreateFromLead(manager, true)).toBe(true);
    expect(canCreateFromLead(manager, false)).toBe(false);
    expect(canCreateFromLead(manager, undefined)).toBe(false);
    expect(canCreateFromLead(me({ "crm.clients": "full", admin: "full" }), false)).toBe(false);
    expect(canCreateFromLead(me({ "crm.clients": "read" }), true)).toBe(false);
  });
});

describe("«Создать заявку» на телефоне", () => {
  it("390: форма — лист на весь экран, кнопки внизу", async () => {
    setViewportWidth(390);
    signIn("manager@demo.example");
    renderAt("/crm/leads?lead=L-2041&create=1");
    const sheet = await screen.findByRole("dialog", { name: "Создать заявку" });
    const form = await within(sheet).findByRole("form", { name: "Создать заявку" });
    const actions = form.querySelector(".pf-crm-actions");
    expect(actions).toHaveAttribute("data-sheet", "true");
    open(sheet, "Проверка и отправка");
    expect(within(sheet).getByRole("button", { name: "Отмена" })).toBeVisible();
  });
});

describe("ключ черновика заявки по месту открытия (СЦ-6)", () => {
  it("форма из входящего с файлом ВХ ведёт свой черновик, не общий «new» из «Создать → Заявка»", () => {
    expect(requestDraftScope(null, null)).toBe("new");
    expect(requestDraftScope(null, null, "doc-7")).toBe("letter:doc-7");
    expect(requestDraftScope(null, null, "doc-7")).not.toBe(requestDraftScope(null, null));
    expect(requestDraftScope("L-2044", null)).toBe("L-2044");
    expect(requestDraftScope(null, 5)).toBe("client:5");
  });
});

describe("записка о звонке как основание заявки (СЦ-6)", () => {
  const PHONE = "/crm/leads?lead=L-2077&create=1&panel=open&tab=card";
  const NOTE_URL = "*/api/v1/crm/request-files/call-note";

  /** Тела заказов записки: сколько раз форма заказывала её и с чем. */
  function recordNotes(): { bodies: Record<string, unknown>[] } {
    const seen: { bodies: Record<string, unknown>[] } = { bodies: [] };
    server.events.on("request:start", ({ request }) => {
      if (request.method === "POST" && request.url.endsWith("/crm/request-files/call-note")) {
        void request
          .clone()
          .json()
          .then((body: Record<string, unknown>) => seen.bodies.push(body));
      }
    });
    return seen;
  }

  function markConsent(panel: HTMLElement): void {
    open(panel, "Контакт");
    fireEvent.click(within(panel).getByRole("checkbox", { name: "Основание получено" }));
  }

  it("лид со звонка и согласием: записка собирается сама на шаге «Запрос», файл не нужен, заявка уходит с её id", async () => {
    const notes = recordNotes();
    const panel = await openForm(PHONE);
    markConsent(panel);
    open(panel, "Запрос");
    expect(await within(panel).findByText("Записка о звонке приложена")).toBeVisible();
    expect(within(panel).getByRole("button", { name: /^Открыть/ })).toBeVisible();
    expect(within(panel).getByText("Заменить файлом")).toBeVisible();
    await waitFor(() => {
      expect(notes.bodies).toHaveLength(1);
    });
    expect(notes.bodies[0]).toMatchObject({ lead: "L-2077", consent: true, lang: "ru" });

    const submit = await submitButton(panel);
    expect(submit).toBeEnabled();
    fireEvent.click(submit);
    expect(await within(panel).findByText("Заявка создана")).toBeVisible();
    const created = readLeads().clients.find((c) => c.name === "ООО Демо-Сервис");
    expect(created?.requests[0]?.letter_file_id).toBeTruthy();
    server.events.removeAllListeners();
  });

  it("без согласия записка не собирается: кнопка недоступна, причина видна, «Осталось» ведёт к согласию", async () => {
    const notes = recordNotes();
    const panel = await openForm(PHONE);
    open(panel, "Запрос");
    expect(within(panel).queryByText("Записка о звонке приложена")).toBeNull();
    expect(within(panel).getByRole("button", { name: "Основание — звонок" })).toBeDisabled();
    expect(
      within(panel).getByText(
        "Записка о звонке соберётся, когда на шаге «Контакт» отмечено основание обработки",
      ),
    ).toBeVisible();
    open(panel, "Проверка и отправка");
    expect(
      within(panel).getAllByText(
        "Отметьте согласие на шаге «Контакт» — записка соберётся сама, или приложите файл",
      ).length,
    ).toBeGreaterThan(0);
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(notes.bodies).toHaveLength(0);
    server.events.removeAllListeners();
  });

  it("лид не со звонка (сайт, Кабинет, Telegram): «Записка о запросе» собирается сама из лида, файл не нужен (Х-18)", async () => {
    const notes = recordNotes();
    const panel = await openForm("/crm/leads?lead=L-2044&create=1&panel=open&tab=card");
    open(panel, "Запрос");
    expect(await within(panel).findByText("Записка о запросе приложена")).toBeVisible();
    expect(within(panel).queryByText("Записка о звонке приложена")).toBeNull();
    await waitFor(() => {
      expect(notes.bodies).toHaveLength(1);
    });
    expect(notes.bodies[0]).toMatchObject({ lead: "L-2044", lang: "ru" });
    // файла нет, а шаг и заявка не требуют основания
    open(panel, "Проверка и отправка");
    expect(within(panel).queryByText(/Приложите письмо клиента/)).toBeNull();
    server.events.removeAllListeners();
  });

  it("без лида (повторный звонок клиента): записка — по кнопке «Основание — звонок» из полей формы", async () => {
    server.events.removeAllListeners();
    const notes = recordNotes();
    const panel = await openForm("/crm/clients?client=3&create=1&panel=open&tab=card");
    await waitFor(() => {
      expect(within(panel).getByText(/^Бобур Снабженцев.* — Telegram/)).toBeVisible();
    });
    open(panel, "Запрос");
    fireEvent.change(within(panel).getByLabelText("Суть запроса"), {
      target: { value: "Повторный заказ накладок" },
    });
    // сама записка без лида не собирается
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(notes.bodies).toHaveLength(0);

    fireEvent.click(within(panel).getByRole("button", { name: "Основание — звонок" }));
    expect(await within(panel).findByText("Записка о звонке приложена")).toBeVisible();
    expect(notes.bodies).toHaveLength(1);
    expect(notes.bodies[0]).toMatchObject({
      caller: { name: "Бобур Снабженцев", company: "ООО Ровно-Сервис Демо" },
      need: "Повторный заказ накладок",
    });
    expect(notes.bodies[0]).not.toHaveProperty("lead");
    fireEvent.click(await submitButton(panel));
    expect(await within(panel).findByText("Заявка создана")).toBeVisible();
    server.events.removeAllListeners();
  });

  it("нет бланка у компании: причина и «приложите файл»; загруженный файл заменяет записку, заявка уходит", async () => {
    server.use(
      http.post(NOTE_URL, () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message: "Бланк",
            source: "eds",
            details: { reason: "letterhead_missing" },
          },
          { status: 409 },
        ),
      ),
    );
    const panel = await openForm(PHONE);
    markConsent(panel);
    open(panel, "Запрос");
    expect(
      await within(panel).findByText(
        "Записку о звонке не собрать: в компании не настроен бланк. Приложите файл.",
      ),
    ).toBeVisible();
    expect(await submitButton(panel)).toBeDisabled();
    await attach(panel, "zapros.pdf");
    expect(within(panel).queryByText("Записка о звонке приложена")).toBeNull();
    fireEvent.click(await submitButton(panel));
    expect(await within(panel).findByText("Заявка создана")).toBeVisible();
  });

  it("записка строится в воркере: «Собираем…», затем опрос до готовности", async () => {
    const id = "50000000-0000-4000-8000-000000000001";
    const file = {
      id: "60000000-0000-4000-8000-000000000001",
      name: "Записка.pdf",
      content_type: "application/pdf",
      size: 10,
    };
    let polls = 0;
    server.use(
      http.post(NOTE_URL, () =>
        HttpResponse.json({ id, status: "pending", error: null, file: null }, { status: 202 }),
      ),
      http.get(`${NOTE_URL}/${id}`, () => {
        polls += 1;
        return HttpResponse.json({ id, status: "ready", error: null, file });
      }),
    );
    const panel = await openForm(PHONE);
    markConsent(panel);
    open(panel, "Запрос");
    expect(await within(panel).findByText("Собираем записку о звонке…")).toBeVisible();
    expect(await submitButton(panel)).toBeDisabled();
    // шаг ушёл с ожиданием, а не с ошибкой: «Нужно исправить» нет (CONFIRM-TRIM)
    expect(stepHead(panel, "Запрос")).not.toHaveTextContent(/нужно исправить/i);
    open(panel, "Запрос");
    expect(
      await within(panel).findByText("Записка о звонке приложена", undefined, { timeout: 4000 }),
    ).toBeVisible();
    expect(polls).toBe(1);
    open(panel, "Проверка и отправка");
    expect(await submitButton(panel)).toBeEnabled();
  });

  it("«Убрать файл» не пускает автосборку второй раз: записку можно вернуть кнопкой", async () => {
    const notes = recordNotes();
    const panel = await openForm(PHONE);
    markConsent(panel);
    open(panel, "Запрос");
    expect(await within(panel).findByText("Записка о звонке приложена")).toBeVisible();
    fireEvent.click(within(panel).getByRole("button", { name: "Убрать файл" }));
    const again = await within(panel).findByRole("button", { name: "Основание — звонок" });
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(notes.bodies).toHaveLength(1);
    fireEvent.click(again);
    expect(await within(panel).findByText("Записка о звонке приложена")).toBeVisible();
    expect(notes.bodies).toHaveLength(2);
    server.events.removeAllListeners();
  });

  it("черновик хранит записку: после «Продолжить» она приложена и заново не заказывается", async () => {
    const notes = recordNotes();
    const panel = await openForm(PHONE);
    markConsent(panel);
    open(panel, "Запрос");
    expect(await within(panel).findByText("Записка о звонке приложена")).toBeVisible();
    fireEvent.change(within(panel).getByLabelText("Суть запроса"), {
      target: { value: "Кабели" },
    });
    cleanup();

    const again = await openForm(PHONE);
    fireEvent.click(within(again).getByRole("button", { name: "Продолжить" }));
    open(again, "Запрос");
    expect(within(again).getByText("Записка о звонке приложена")).toBeVisible();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(notes.bodies).toHaveLength(1);
    server.events.removeAllListeners();
  });

  it("файл, выбранный во время сборки записки, готовая записка не затирает", async () => {
    const id = "50000000-0000-4000-8000-000000000001";
    server.use(
      http.post(NOTE_URL, () =>
        HttpResponse.json({ id, status: "pending", error: null, file: null }, { status: 202 }),
      ),
      http.get(`${NOTE_URL}/${id}`, () =>
        HttpResponse.json({
          id,
          status: "ready",
          error: null,
          file: {
            id: "60000000-0000-4000-8000-000000000001",
            name: "Записка.pdf",
            content_type: "application/pdf",
            size: 10,
          },
        }),
      ),
    );
    const panel = await openForm(PHONE);
    markConsent(panel);
    open(panel, "Запрос");
    expect(await within(panel).findByText("Собираем записку о звонке…")).toBeVisible();
    await attach(panel, "pismo.pdf");
    await new Promise((resolve) => setTimeout(resolve, 1600));
    expect(within(panel).getByText("Загружено: pismo.pdf")).toBeVisible();
    expect(within(panel).queryByText("Записка о звонке приложена")).toBeNull();
  });

  it("без лида: пока не заполнена суть, записку не собрать; правка после сборки — новая записка с новым ключом", async () => {
    server.events.removeAllListeners();
    const notes = recordNotes();
    const panel = await openForm("/crm/clients?client=3&create=1&panel=open&tab=card");
    await waitFor(() => {
      expect(within(panel).getByText(/^Бобур Снабженцев.* — Telegram/)).toBeVisible();
    });
    open(panel, "Запрос");
    const button = within(panel).getByRole("button", { name: "Основание — звонок" });
    expect(button).toBeDisabled();
    expect(within(panel).getByText("Сначала заполните «Суть запроса»")).toBeVisible();

    const need = within(panel).getByLabelText("Суть запроса");
    fireEvent.change(need, { target: { value: "Накладки" } });
    fireEvent.click(within(panel).getByRole("button", { name: "Основание — звонок" }));
    expect(await within(panel).findByText("Записка о звонке приложена")).toBeVisible();
    fireEvent.click(within(panel).getByRole("button", { name: "Убрать файл" }));
    fireEvent.change(need, { target: { value: "Накладки и болты" } });
    fireEvent.click(await within(panel).findByRole("button", { name: "Основание — звонок" }));
    await waitFor(() => {
      expect(notes.bodies).toHaveLength(2);
    });
    expect(notes.bodies[1]).toMatchObject({ need: "Накладки и болты" });
    expect(notes.bodies[1]?.["request_key"]).not.toBe(notes.bodies[0]?.["request_key"]);
    server.events.removeAllListeners();
  });

  it("форма без правки черновиком не становится: записка, собранная системой, «Продолжить» не вызывает", async () => {
    const state = readLeads();
    const lead = state.leads.find((l) => l.row.lead === "L-2077");
    if (!lead) throw new Error("нет L-2077");
    lead.card.consent = { given_at: "2026-10-27T08:00:00Z", method: "phone" };
    writeLeads(state);
    const panel = await openForm(PHONE, false);
    open(panel, "Запрос");
    expect(await within(panel).findByText("Записка о звонке приложена")).toBeVisible();
    cleanup();
    const again = await openForm(PHONE, false);
    expect(within(again).queryByText(/Есть черновик заявки от/)).toBeNull();
  });
});

describe("форма «Создать заявку»: по образцу", () => {
  it("строка «По образцу заявки» несёт номер заявки, а не номер проекта", async () => {
    // Ключ карточки в адресе — номер сделки (ЗВ-…), номер заявки (RQ-…) — отдельное поле карточки
    const panel = await openForm(
      "/crm/clients?create=1&template=%D0%97%D0%92-2026-079&panel=open&tab=card",
      false,
    );
    open(panel, "Запрос");
    const summary = await within(panel).findByRole("textbox", { name: /Суть запроса/ });
    await waitFor(() => {
      expect((summary as HTMLTextAreaElement).value).toContain("По образцу заявки RQ-2026-079.");
    });
    expect((summary as HTMLTextAreaElement).value).not.toContain("ЗВ-2026-079");
  });
});

describe("OUTBOX-INVITE-2: шаг «Проверка» — окно приглашения (получателя считает CRM)", () => {
  const LEAD = "/crm/leads?lead=L-2041&create=1&panel=open&tab=card";
  const SEND = "Создать заявку и отправить приглашение";
  const target = (over: Partial<InviteTargetView> = {}): InviteTargetView => ({
    applies: true,
    name: "Демо Контакт",
    email: null,
    telegram: null,
    channel: "telegram",
    ...over,
  });

  /** Что CRM ответит на «кому уйдёт приглашение»; вызывается при каждом открытии и обновлении окна. */
  function crmAnswers(next: () => InviteTargetView): { asked: number } {
    const seen = { asked: 0 };
    server.use(
      http.post("*/api/v1/crm/requests/invite-target", () => {
        seen.asked += 1;
        return HttpResponse.json(next());
      }),
    );
    return seen;
  }

  function captureRequests(): RequestFormIn[] {
    const sent: RequestFormIn[] = [];
    server.use(
      http.post("*/api/v1/crm/requests", async ({ request }) => {
        sent.push((await request.json()) as RequestFormIn);
        return HttpResponse.json(
          { client_id: 9, deal: 1, lead: "L-2041", created: true, transfer: "pending" },
          { status: 201 },
        );
      }),
    );
    return sent;
  }

  it("включено: строки «Кому · Как · Что уйдёт» из ответа CRM; заявка уходит только по кнопке, в теле канал из ответа", async () => {
    crmAnswers(() => target({ channel: "telegram" }));
    const sent = captureRequests();
    const panel = await openForm(LEAD);
    tickTelegram(panel);
    await attach(panel);
    open(panel, "Проверка");
    expect(await within(panel).findByText("Демо Контакт")).toBeVisible();
    expect(within(panel).getByRole("switch", { name: "Пригласить в кабинет" })).toBeChecked();
    expect(within(panel).getByText("Кому")).toBeVisible();
    expect(within(panel).getByText("Как")).toBeVisible();
    expect(within(panel).getByText("Что уйдёт")).toBeVisible();
    expect(sent).toHaveLength(0);

    fireEvent.click(within(panel).getByRole("button", { name: SEND }));

    await waitFor(() => {
      expect(sent).toHaveLength(1);
    });
    expect(sent[0]?.invite_channel).toBe("telegram");
    expect(sent[0]?.invite).not.toBe(false);
  });

  it("лид из Telegram без @имени и с почтой: окно говорит «оба канала», в теле `both` — форма канал не пересчитывает", async () => {
    crmAnswers(() => target({ email: "contact@demo.example", telegram: null, channel: "both" }));
    const sent = captureRequests();
    const panel = await openForm(LEAD);
    tickTelegram(panel);
    await attach(panel);
    open(panel, "Проверка");
    expect(await within(panel).findByText(/contact@demo\.example, Мессенджер/)).toBeVisible();

    fireEvent.click(within(panel).getByRole("button", { name: SEND }));

    await waitFor(() => {
      expect(sent).toHaveLength(1);
    });
    expect(sent[0]?.invite_channel).toBe("both");
  });

  it("только телефон, но лид пишет из Telegram: приглашение предлагается в Telegram и уходит (`invite` не выключается)", async () => {
    crmAnswers(() => target({ email: null, telegram: "@demo_user", channel: "telegram" }));
    const sent = captureRequests();
    const panel = await openForm(LEAD);
    tickTelegram(panel);
    await attach(panel);
    open(panel, "Проверка");
    expect(await within(panel).findByText("@demo_user")).toBeVisible();
    expect(within(panel).getByRole("switch", { name: "Пригласить в кабинет" })).toBeEnabled();

    fireEvent.click(within(panel).getByRole("button", { name: SEND }));

    await waitFor(() => {
      expect(sent).toHaveLength(1);
    });
    expect(sent[0]?.invite).not.toBe(false);
    expect(sent[0]?.invite_channel).toBe("telegram");
  });

  it("выключено: кнопка «Создать заявку», строк отправки нет, в теле `invite: false` и без канала", async () => {
    crmAnswers(() => target());
    const sent = captureRequests();
    const panel = await openForm(LEAD);
    tickTelegram(panel);
    await attach(panel);
    open(panel, "Проверка");
    expect(await within(panel).findByText("Демо Контакт")).toBeVisible();
    fireEvent.click(within(panel).getByRole("switch", { name: "Пригласить в кабинет" }));
    expect(within(panel).queryByText("Что уйдёт")).toBeNull();
    const submit = within(panel).getByRole("button", { name: /^Создать заявку$/ });

    fireEvent.click(submit);

    await waitFor(() => {
      expect(sent).toHaveLength(1);
    });
    expect(sent[0]?.invite).toBe(false);
    expect(sent[0]?.invite_channel).toBeUndefined();
  });

  it("пока CRM не ответила: «Проверяем, куда уйдёт приглашение…», кнопка с приглашением недоступна; ответ — кнопка оживает", async () => {
    let release: () => void = () => undefined;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.use(
      http.post("*/api/v1/crm/requests/invite-target", async () => {
        await gate;
        return HttpResponse.json(target());
      }),
    );
    const sent = captureRequests();
    const panel = await openForm(LEAD);
    tickTelegram(panel);
    await attach(panel);
    open(panel, "Проверка");

    expect(await within(panel).findByText("Проверяем, куда уйдёт приглашение…")).toBeVisible();
    const submit = within(panel).getByRole("button", { name: SEND });
    expect(submit).toBeDisabled();
    fireEvent.submit(submit.closest("form") as HTMLFormElement);
    expect(sent).toHaveLength(0);

    release();
    expect(await within(panel).findByText("Демо Контакт")).toBeVisible();
    expect(within(panel).getByRole("button", { name: SEND })).toBeEnabled();
  });

  it("пока CRM не ответила, приглашение можно выключить: «Создать заявку» доступна, в теле `invite: false`", async () => {
    server.use(
      http.post("*/api/v1/crm/requests/invite-target", async () => {
        await new Promise<void>(() => undefined);
        return HttpResponse.json(target());
      }),
    );
    const sent = captureRequests();
    const panel = await openForm(LEAD);
    tickTelegram(panel);
    await attach(panel);
    open(panel, "Проверка");
    expect(await within(panel).findByText("Проверяем, куда уйдёт приглашение…")).toBeVisible();

    fireEvent.click(within(panel).getByRole("switch", { name: "Пригласить в кабинет" }));
    fireEvent.click(await within(panel).findByRole("button", { name: /^Создать заявку$/ }));

    await waitFor(() => {
      expect(sent).toHaveLength(1);
    });
    expect(sent[0]?.invite).toBe(false);
    expect(sent[0]?.invite_channel).toBeUndefined();
  });

  it("CRM не ответила: «не удалось проверить» и «Повторить»; приглашения нет — заявка без него, в теле `invite: false`", async () => {
    server.use(
      http.post("*/api/v1/crm/requests/invite-target", () =>
        HttpResponse.json(
          { code: "BACKEND_UNAVAILABLE", message: "crm down", details: {} },
          { status: 503 },
        ),
      ),
    );
    const sent = captureRequests();
    const panel = await openForm(LEAD);
    tickTelegram(panel);
    await attach(panel);
    open(panel, "Проверка");

    expect(
      await within(panel).findByText(/Не удалось проверить, куда уйдёт приглашение/),
    ).toBeVisible();
    expect(within(panel).getByRole("button", { name: "Повторить" })).toBeVisible();
    expect(within(panel).queryByText("Что уйдёт")).toBeNull();
    expect(within(panel).getByRole("switch", { name: "Пригласить в кабинет" })).not.toBeChecked();
    expect(within(panel).queryByRole("button", { name: SEND })).toBeNull();

    fireEvent.click(within(panel).getByRole("button", { name: /^Создать заявку$/ }));

    await waitFor(() => {
      expect(sent).toHaveLength(1);
    });
    expect(sent[0]?.invite).toBe(false);
    expect(sent[0]?.invite_channel).toBeUndefined();
  });

  it("«Повторить» после сбоя спрашивает CRM снова: пришёл ответ — строки и кнопка с приглашением", async () => {
    let up = false;
    server.use(
      http.post("*/api/v1/crm/requests/invite-target", () =>
        up
          ? HttpResponse.json(target({ channel: "telegram" }))
          : HttpResponse.json(
              { code: "BACKEND_UNAVAILABLE", message: "crm down", details: {} },
              { status: 503 },
            ),
      ),
    );
    const panel = await openForm(LEAD);
    tickTelegram(panel);
    await attach(panel);
    open(panel, "Проверка");
    fireEvent.click(await within(panel).findByRole("button", { name: "Повторить" }));
    expect(await within(panel).findByRole("button", { name: "Повторить" })).toBeVisible();

    up = true;
    fireEvent.click(within(panel).getByRole("button", { name: "Повторить" }));

    expect(await within(panel).findByText("Демо Контакт")).toBeVisible();
    expect(within(panel).getByRole("button", { name: SEND })).toBeEnabled();
    expect(within(panel).queryByRole("button", { name: "Повторить" })).toBeNull();
  });

  it("после 409 окно спрашивает CRM заново: строки показывают канал сейчас, второе нажатие уходит с ним", async () => {
    let channel: InviteTargetView["channel"] = "telegram";
    const seen = crmAnswers(() =>
      target(
        channel === "email"
          ? { email: "new@demo.example", telegram: null, channel }
          : { telegram: "@demo_user", channel },
      ),
    );
    const sent: RequestFormIn[] = [];
    server.use(
      http.post("*/api/v1/crm/requests", async ({ request }) => {
        const body = (await request.json()) as RequestFormIn;
        sent.push(body);
        if (body.invite_channel !== "email") {
          await delay(100); // late enough for the button to show its spinner
          channel = "email"; // у контакта поменялся канал, пока форма была открыта
          return HttpResponse.json(
            {
              code: "CONFLICT",
              message: "conflict",
              details: { reason: "contact_channel_required", current_channel: "email" },
            },
            { status: 409 },
          );
        }
        return HttpResponse.json(
          { client_id: 9, deal: 1, lead: "L-2041", created: true, transfer: "pending" },
          { status: 201 },
        );
      }),
    );
    const panel = await openForm(LEAD);
    tickTelegram(panel);
    await attach(panel);
    open(panel, "Проверка");
    expect(await within(panel).findByText("@demo_user")).toBeVisible();

    fireEvent.click(within(panel).getByRole("button", { name: SEND }));

    expect(await within(panel).findByText(/Канал приглашения изменился/)).toBeVisible();
    expect(await within(panel).findByText("new@demo.example")).toBeVisible();
    expect(seen.asked).toBeGreaterThanOrEqual(2);
    // The window re-reads the channel after 409: click only once the button is back and enabled.
    await buttonsSettled(panel);
    const again = within(panel).getByRole("button", { name: SEND });
    await waitFor(() => expect(again).toBeEnabled());
    fireEvent.click(again);
    await waitFor(() => {
      expect(sent).toHaveLength(2);
    });
    expect(sent[0]?.invite_channel).toBe("telegram");
    expect(sent[1]?.invite_channel).toBe("email");
  });

  it("409 без current_channel: адреса не стало — прежнее сообщение, после обновления переключатель недоступен", async () => {
    let channel: InviteTargetView["channel"] = "telegram";
    crmAnswers(() => target({ channel }));
    server.use(
      http.post("*/api/v1/crm/requests", () => {
        channel = null;
        return HttpResponse.json(
          {
            code: "CONFLICT",
            message: "conflict",
            details: { reason: "contact_channel_required" },
          },
          { status: 409 },
        );
      }),
    );
    const panel = await openForm(LEAD);
    tickTelegram(panel);
    await attach(panel);
    open(panel, "Проверка");
    expect(await within(panel).findByText("Демо Контакт")).toBeVisible();

    fireEvent.click(within(panel).getByRole("button", { name: SEND }));

    expect(
      await within(panel).findByText(/У контакта нет ни Telegram, ни телефона, ни почты/),
    ).toBeVisible();
    await waitFor(() => {
      expect(within(panel).getByRole("switch", { name: "Пригласить в кабинет" })).toBeDisabled();
    });
  });

  it("нет ни почты, ни мессенджера: переключатель выключен и недоступен, причина названа, приглашения в теле нет", async () => {
    crmAnswers(() => target({ name: null, channel: null }));
    const sent = captureRequests();
    const panel = await openForm("/crm/leads?lead=L-2077&create=1&panel=open&tab=card");
    open(panel, "Контакт");
    open(panel, "Проверка");
    await waitFor(() => {
      expect(within(panel).getByRole("switch", { name: "Пригласить в кабинет" })).toBeDisabled();
    });
    expect(within(panel).getByRole("switch", { name: "Пригласить в кабинет" })).not.toBeChecked();
    expect(
      within(panel).getByText(/Приглашения не будет: у контакта нет почты и мессенджера\./),
    ).toBeVisible();
    expect(within(panel).queryByText("Что уйдёт")).toBeNull();
    expect(within(panel).getByRole("button", { name: /^Создать заявку$/ })).toBeVisible();
    expect(sent).toHaveLength(0);
  });
});

describe("Telegram лида и названная им компания", () => {
  const base = {
    ...emptyRequestForm(),
    clientId: 4,
    contactId: 41,
    summary: "Кабели",
    letter: { name: "pismo.pdf", status: "done" as const, id: "f-1" },
  };
  const ctx: RequestContext = {
    lead: "L-2041",
    leadChannel: "telegram",
    leadTelegram: "",
    consentGiven: true,
    contacts: [],
  };
  const sent = (useLeadTelegram: boolean) =>
    toRequestPayload({ ...base, useLeadTelegram }, ctx, "11111111-1111-4111-8111-111111111111")
      .contact;

  it("выбранный контакт компании получает Telegram лида только по отметке, и без @имени тоже", () => {
    expect(sent(false)).toEqual({ contact_id: 41 });
    expect(sent(true)).toEqual({ contact_id: 41, use_lead_telegram: true });
  });

  it("у отметки сказано всё, что она даёт, — и без названной компании", async () => {
    const panel = await openForm("/crm/leads?lead=L-2041&create=1&panel=open&tab=card", false);
    open(panel, "Контакт");
    expect(
      within(panel).getByText(
        /уведомления, вход в кабинет из мессенджера лида и документы компании/,
      ),
    ).toBeVisible();
  });

  it("мессенджер лида уже у другого контакта: отметки нет, сказано у кого и что делать", async () => {
    const state = readLeads();
    const lead = state.leads.find((l) => l.row.lead === "L-2041");
    if (!lead) throw new Error("нет L-2041");
    lead.card.messenger_holder = {
      contact_id: 9999,
      contact_name: "Демо Держатель",
      client_name: "Демо Компания",
    };
    writeLeads(state);

    const panel = await openForm("/crm/leads?lead=L-2041&create=1&panel=open&tab=card", false);
    open(panel, "Контакт");
    expect(
      within(panel).getByText(/уже у контакта «Демо Держатель» \(компания «Демо Компания»\)/),
    ).toBeVisible();
    expect(
      within(panel).queryByRole("checkbox", { name: /Telegram лида|Мессенджер лида/ }),
    ).not.toBeInTheDocument();
  });

  it("сотрудник видит, что компанию человек назвал сам: на шагах формы и в «Контактах»", async () => {
    const state = readLeads();
    const lead = state.leads.find((l) => l.row.lead === "L-2077");
    if (!lead) throw new Error("нет L-2077");
    lead.card.unconfirmed_company = "ООО Насос-Сервис Демо";
    lead.card.contacts.company = "Насос-Сервис";
    writeLeads(state);

    const panel = await openForm("/crm/leads?lead=L-2077&create=1&panel=open&tab=card", false);
    const note = /Человек сам назвал компанию «ООО Насос-Сервис Демо», это не подтверждено/;
    expect(within(panel).getAllByText(note)[0]).toBeVisible();
    open(panel, "Контакт");
    expect(within(panel).getAllByText(note).at(-1)).toBeVisible();

    cleanup();
    signIn("manager@demo.example");
    renderAt("/crm/leads?lead=L-2077&panel=open&tab=card");
    expect(await screen.findByText("Насос-Сервис · со слов")).toBeVisible();
  });
});
