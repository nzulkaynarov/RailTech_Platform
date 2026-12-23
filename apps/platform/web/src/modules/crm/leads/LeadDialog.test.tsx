import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import {
  MOCK_TELEGRAM_DOWN_KEY,
  MOCK_TELEGRAM_UNKNOWN_KEY,
  readMessages,
  resetMessages,
  writeMessages,
} from "../../../mocks/fixtures/messages";
import { invalidateTopics } from "../../../shared/api/useEventStream";
import { chooseOption } from "../../../test/fields";
import { renderAt, setupBotTests, signIn } from "../../../test/botKit";
import { setViewportWidth } from "../../../test/viewport";
import i18n from "../../../shared/i18n";
import { ApiError } from "../../../shared/api/errors";
import { channelLabel, contextLabel, reasonLabels, sendFailure } from "../messages/labels";
import { mergeThread } from "../messages/logic";
import { durationParts } from "../messages/sla";
import { ReplyState } from "../messages/ReplyState";

setupBotTests();

beforeEach(() => {
  resetMessages();
});

/** Карточка лида справа (ЛИД-3): `?lead=…&tab=dialog` — вкладка «Переписка» */
async function open(email: string, search: string, tab = "dialog") {
  signIn(email);
  const view = renderAt(`/crm/leads${search}&panel=open&tab=${tab}`);
  expect(await screen.findByRole("heading", { level: 1 })).toBeVisible();
  return view;
}

function field(): HTMLTextAreaElement {
  return screen.getByLabelText<HTMLTextAreaElement>(/Сообщение клиенту|Заметка для команды/);
}

describe("длительность словами", () => {
  it("минуты, часы и дни", () => {
    expect(durationParts(12)).toEqual({ key: "minutes", values: { count: 12 } });
    expect(durationParts(125)).toEqual({ key: "hours", values: { h: 2, m: 5 } });
    expect(durationParts(60 * 26)).toEqual({ key: "days", values: { d: 1, h: 2 } });
  });
});

describe("Клиенты · Ждут ответа: менеджер", () => {
  it("CHAT-1: беседа из кабинета — значок канала, имя контакта, метка КП и ответ уйдёт в кабинет", async () => {
    await open("manager@demo.example", "?lead=L-2070");
    expect(
      await screen.findByRole("heading", { level: 3, name: "ООО «Пример-Снаб»" }),
    ).toBeVisible();
    expect(
      await screen.findByText("Можно ли поставку разбить на две партии?", {
        selector: ".pf-msg-bubble",
      }),
    ).toBeVisible();
    expect(screen.getAllByText("Анна Примерова")[0]).toBeVisible();
    expect(screen.getAllByText("Кабинет", { selector: ".pf-msg-tag-channel" }).length).toBe(3);
    const labels = screen.getAllByLabelText("Написал со страницы документа: КП KP-2026-0042");
    expect(labels).toHaveLength(2);
    expect(labels[0]).toHaveTextContent("КП KP-2026-0042");
    expect(screen.getByText("Уйдёт клиенту в кабинет")).toBeVisible();
    expect(screen.queryByText("Уйдёт клиенту в Telegram")).toBeNull();
  });

  it("CH-1: лид только с телефоном — поля ответа нет, есть «Позвонить» и «Записать звонок» (заметка с заготовкой)", async () => {
    await open("manager@demo.example", "?lead=L-2080");
    expect(await screen.findByRole("heading", { level: 3, name: "Алишер Звонков" })).toBeVisible();
    expect(screen.getByText("Ответить можно только звонком")).toBeVisible();
    expect(screen.queryByLabelText("Сообщение клиенту")).toBeNull();
    expect(screen.queryByText("Уйдёт клиенту в Telegram")).toBeNull();
    expect(screen.queryByRole("link", { name: "Позвонить" })).toBeNull(); // на компьютере tel: нет
    expect(screen.getByRole("button", { name: "Записать звонок" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Подсказать ответ" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Записать звонок" }));
    expect(field().value).toBe("Звонок: ");
    fireEvent.change(field(), { target: { value: "Звонок: договорились о КП" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить заметку" }));
    expect(
      await screen.findByText("Звонок: договорились о КП", { selector: ".pf-msg-bubble" }),
    ).toBeVisible();
  });

  it("CH-1: лид с почтой — подпись «Уйдёт письмом…», у веб-лида нет «Вернуть боту»", async () => {
    await open("manager@demo.example", "?lead=L-2081");
    expect(await screen.findByRole("heading", { level: 3, name: "Дильбар Почтова" })).toBeVisible();
    fireEvent.click(await screen.findByRole("button", { name: "Взять" }));
    expect(
      await screen.findByText("Уйдёт письмом на dilbar@example.org с почты компании"),
    ).toBeVisible();
    expect(screen.getByRole("button", { name: "Отправить" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Вернуть боту" })).toBeNull();
  });

  it("CH-1: у лида с чатом Telegram «Вернуть боту» остаётся", async () => {
    await open("manager@demo.example", "?lead=L-2050");
    expect(await screen.findByRole("heading", { level: 3, name: "Отабек Демо" })).toBeVisible();
    expect(await screen.findByRole("button", { name: "Вернуть боту" })).toBeVisible();
  });

  it("CH-1: без согласия Telegram — причина словами и только заметка команде", async () => {
    await open("manager@demo.example", "?lead=L-2060");
    expect(
      await screen.findByText(/Клиент не дал согласие — писать ему в Telegram нельзя/),
    ).toBeVisible();
    expect(screen.queryByLabelText("Сообщение клиенту")).toBeNull();
    expect(screen.getByLabelText("Заметка для команды")).toBeVisible();
  });

  it("CH-1: передача из кабинета, где ответственный — я: «Взять» видно", async () => {
    await open("manager@demo.example", "?lead=L-2090");
    expect(await screen.findByRole("button", { name: "Взять" })).toBeVisible();
  });

  it("лид назначен мне, но его ведёт бот: в шапке диалога есть «Взять»", async () => {
    const state = readMessages();
    const row = state.leads.find((l) => l.item.lead === "L-2050");
    if (!row) throw new Error("нет лида в моках");
    row.card.owner_mode = "bot";
    writeMessages(state);
    await open("manager@demo.example", "?lead=L-2050");
    const head = await screen.findByRole("heading", { level: 3, name: "Отабек Демо" });
    const card = head.closest(".pf-lead-card");
    if (!(card instanceof HTMLElement)) throw new Error("нет карточки лида");
    expect(await within(card).findByRole("button", { name: "Взять" })).toBeVisible();
    expect(field()).toBeEnabled(); // RESP-1: первый ответ сам берёт лида у бота
  });

  it("СЦ-9: ответ заместителя подписан «<заместитель> за <владелец лида>», свой ответ — без «за»", async () => {
    const state = readMessages();
    const row = state.leads.find((l) => l.item.lead === "L-2041");
    if (!row) throw new Error("нет лида в моках");
    const base = {
      author: "manager" as const,
      author_name: "Демо Менеджеров",
      created_at: new Date().toISOString(),
      attachments: [],
      delivery: null,
      channel: "telegram" as const,
      context: null,
    };
    row.messages.push(
      { ...base, id: 2041901, text: "Отвечу по ценам после обеда", on_behalf_of_name: "Мадина Р." },
      { ...base, id: 2041902, text: "Цену подтверждаю", on_behalf_of_name: null },
    );
    writeMessages(state);
    await open("manager@demo.example", "?lead=L-2041");

    const bubble = await screen.findByText("Отвечу по ценам после обеда", {
      selector: ".pf-msg-bubble",
    });
    const own = await screen.findByText("Цену подтверждаю", { selector: ".pf-msg-bubble" });
    expect(bubble.closest("li")).toHaveTextContent("Демо Менеджеров за Мадина Р.");
    expect(own.closest("li")).not.toHaveTextContent(" за ");
  });

  it("CHAT-1: причина передачи «Написал в кабинете» и подписи канала словами", () => {
    const t = i18n.getFixedT("ru");
    expect(reasonLabels(t, ["cabinet_message"])).toEqual(["Написал в кабинете"]);
    expect(channelLabel(t, "cabinet")).toBe("Кабинет");
    expect(contextLabel(t, { kind: "invoice", number: "S-2026-0124" })).toBe("Счёт S-2026-0124");
    expect(contextLabel(t, { kind: "act", number: "A-2026-0090" })).toBe("Акт A-2026-0090");
    expect(contextLabel(t, { kind: "deal", number: "D-35" })).toBe("Заявка D-35");
  });

  it("диалог: записка передачи, лента с вложением, подпись «Уйдёт клиенту в Telegram» и заметка команде", async () => {
    await open("manager@demo.example", "?lead=L-2050");
    expect(await screen.findByRole("heading", { level: 3, name: "Отабек Демо" })).toBeVisible();
    expect(
      await screen.findByText("Счёт пришлёте сегодня?", { selector: ".pf-msg-bubble" }),
    ).toBeVisible();
    expect(screen.getByText("Клиент платит после поставки — уточнить у бухгалтера")).toBeVisible();
    expect(screen.getByText("Уйдёт клиенту в Telegram")).toBeVisible();

    fireEvent.click(screen.getByText("Заметка команде", { selector: ".ant-segmented-item-label" }));
    expect(screen.getByText("Увидит только команда")).toBeVisible();
    fireEvent.change(field(), { target: { value: "Перезвонить после обеда" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить заметку" }));
    expect(
      await screen.findByText("Перезвонить после обеда", { selector: ".pf-msg-bubble" }),
    ).toBeVisible();
    expect(field().value).toBe("");
  });

  it("Telegram не ответил: текст остаётся в поле, «Повторить» шлёт тот же ключ и не дублирует сообщение", async () => {
    await open("manager@demo.example", "?lead=L-2050");
    await screen.findByRole("heading", { level: 3, name: "Отабек Демо" });
    window.localStorage.setItem(MOCK_TELEGRAM_DOWN_KEY, "1");
    fireEvent.change(field(), { target: { value: "Счёт пришлю до 17:00" } });
    fireEvent.click(screen.getByRole("button", { name: "Отправить" }));

    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText("Не отправлено: Telegram не ответил.")).toBeVisible();
    expect(field().value).toBe("Счёт пришлю до 17:00");
    const before = readMessages().leads.find((l) => l.item.lead === "L-2050")?.messages.length ?? 0;

    window.localStorage.removeItem(MOCK_TELEGRAM_DOWN_KEY);
    fireEvent.click(within(alert).getByRole("button", { name: "Повторить" }));
    await waitFor(() => {
      expect(Object.keys(readMessages().sent)).toHaveLength(2); // демо-ответ «не подтверждён» + этот
    });
    expect(
      await screen.findByText("Счёт пришлю до 17:00", { selector: ".pf-msg-bubble" }),
    ).toBeVisible();
    const state = readMessages();
    expect(state.leads.find((l) => l.item.lead === "L-2050")?.messages.length).toBe(before + 1);
    expect(Object.keys(state.sent)).toHaveLength(2);
    expect(field().value).toBe("");
  });

  it("итог неизвестен (B-013): «Доставка не подтверждена», текст в поле, «Повторить» без второго сообщения и без «Отправлено»", async () => {
    await open("manager@demo.example", "?lead=L-2050");
    // в ленте — прежний ответ, доставку которого не подтвердили
    expect(
      await screen.findByText(
        "Доставка не подтверждена — проверьте у клиента, получил ли он ответ",
      ),
    ).toBeVisible();

    window.localStorage.setItem(MOCK_TELEGRAM_UNKNOWN_KEY, "1");
    fireEvent.change(field(), { target: { value: "Счёт в течение часа" } });
    fireEvent.click(screen.getByRole("button", { name: "Отправить" }));
    const alert = await screen.findByRole("alert");
    expect(
      within(alert).getByText(/Доставка не подтверждена: Telegram не ответил вовремя/),
    ).toBeVisible();
    expect(field().value).toBe("Счёт в течение часа");
    window.localStorage.removeItem(MOCK_TELEGRAM_UNKNOWN_KEY);
    const count = readMessages().leads.find((l) => l.item.lead === "L-2050")?.messages.length;

    fireEvent.click(within(alert).getByRole("button", { name: "Повторить" }));
    await waitFor(() => {
      expect(
        within(screen.getByRole("alert")).getByText(
          "Доставка не подтверждена — проверьте у клиента, получил ли он ответ",
        ),
      ).toBeVisible();
    });
    expect(screen.queryByText("Отправлено клиенту")).toBeNull();
    expect(field().value).toBe("Счёт в течение часа");
    expect(readMessages().leads.find((l) => l.item.lead === "L-2050")?.messages.length).toBe(count);

    fireEvent.change(field(), { target: { value: "Счёт в течение часа, извините за задержку" } });
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("правка текста после неизвестного итога — предупреждение «уйдёт новым сообщением»", async () => {
    await open("manager@demo.example", "?lead=L-2050");
    await screen.findByRole("heading", { level: 3, name: "Отабек Демо" });
    window.localStorage.setItem(MOCK_TELEGRAM_UNKNOWN_KEY, "1");
    fireEvent.change(field(), { target: { value: "Первый вариант" } });
    fireEvent.click(screen.getByRole("button", { name: "Отправить" }));
    await screen.findByRole("alert");
    window.localStorage.removeItem(MOCK_TELEGRAM_UNKNOWN_KEY);
    fireEvent.change(field(), { target: { value: "Второй вариант" } });
    expect(
      screen.getByText(
        "Текст изменён — он уйдёт новым сообщением; прежнее, возможно, уже доставлено",
      ),
    ).toBeVisible();
  });

  it("шаблон и «Подсказать ответ» вставляют текст в поле, отправляет человек", async () => {
    await open("manager@demo.example", "?lead=L-2050");
    await screen.findByRole("heading", { level: 3, name: "Отабек Демо" });
    fireEvent.click(screen.getByRole("button", { name: "Подсказать ответ" }));
    await waitFor(() => {
      expect(field().value).toContain("Подготовлю коммерческое предложение");
    });
    expect(screen.getByText("Подсказка в поле — проверьте и отправьте сами")).toBeVisible();

    fireEvent.mouseDown(screen.getByRole("combobox", { name: "Шаблон ответа" }));
    fireEvent.click(
      await screen.findByText("Пришлю КП сегодня", { selector: ".ant-select-item-option-content" }),
    );
    expect(field().value).toBe(
      "Тимур Образцов, добрый день! Пришлю коммерческое предложение сегодня до конца дня. Демо Менеджеров",
    );
  });

  it("подсказка потока `messages` перечитывает открытую ленту без опроса", async () => {
    const { queryClient } = await open("manager@demo.example", "?lead=L-2050");
    await screen.findByRole("heading", { level: 3, name: "Отабек Демо" });
    const state = readMessages();
    const row = state.leads.find((l) => l.item.lead === "L-2050");
    row?.messages.push({
      id: 999_001,
      author: "lead",
      author_name: null,
      text: "Новое сообщение клиента из бота",
      created_at: new Date().toISOString(),
      attachments: [],
      delivery: null,
      channel: "telegram",
      context: null,
    });
    writeMessages(state);
    expect(screen.queryByText("Новое сообщение клиента из бота")).toBeNull();

    invalidateTopics(queryClient, ["counters", "queue", "messages"]);
    expect(
      await screen.findByText("Новое сообщение клиента из бота", { selector: ".pf-msg-bubble" }),
    ).toBeVisible();
  });
});

describe("Клиенты · Ждут ответа: директор", () => {
  it("RESP-1: у директора возможность «Чужие лиды» — лид коллеги можно взять и ответить по ответу CRM", async () => {
    await open("director@demo.example", "?lead=L-2041");
    expect(await screen.findByRole("heading", { level: 3, name: "Азиз Демо" })).toBeVisible();
    expect(screen.queryByText("Только просмотр.")).toBeNull();
  });
});

describe("Клиенты · Ждут ответа: делопроизводитель (D17G-1)", () => {
  it("не забирает и не отвечает: «Передать менеджеру» и пояснение «Ответ клиенту — менеджер»", async () => {
    await open("registrar@demo.example", "?lead=L-2041");
    expect(await screen.findByRole("heading", { level: 3, name: "Азиз Демо" })).toBeVisible();
    expect(screen.queryByRole("button", { name: /Взять/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Вернуть боту" })).toBeNull();
    expect(screen.queryByLabelText("Сообщение клиенту")).toBeNull();
    expect(screen.getByText(/^Ответ клиенту — менеджер\./)).toBeVisible();
    expect(screen.getByRole("button", { name: "Передать менеджеру: Азиз Демо" })).toBeVisible();
  });

  it("передаёт с запиской: без записки — подсказка; лид у менеджера, клиенту ничего не ушло", async () => {
    await open("registrar@demo.example", "?lead=L-2041");
    const before = readMessages().leads[0]?.messages.length;
    fireEvent.click(await screen.findByRole("button", { name: "Передать менеджеру: Азиз Демо" }));
    const dialog = await screen.findByRole("dialog", { name: "Передать менеджеру" });
    await chooseOption(within(dialog).getByLabelText("Менеджер"), "Демо Широков");
    fireEvent.click(within(dialog).getByRole("button", { name: "Передать" }));
    expect(await within(dialog).findByText(/Напишите записку/)).toBeInTheDocument();

    fireEvent.change(within(dialog).getByLabelText("Записка менеджеру"), {
      target: { value: "Нужен расчёт 40 т к пятнице" },
    });
    await chooseOption(within(dialog).getByLabelText("Тип обращения (необязательно)"), "Товары");
    fireEvent.click(within(dialog).getByRole("button", { name: "Передать" }));
    expect(
      await screen.findByText("Лид передан: Демо Широков. Клиенту ничего не ушло."),
    ).toBeVisible();
    await waitFor(() => {
      const row = readMessages().leads[0];
      expect(row?.item.assigned?.name).toBe("Демо Широков");
      expect(row?.item.handoff?.reasons).toContain("handed_over");
      expect(row?.item.handoff?.reason_text).toBe("Нужен расчёт 40 т к пятнице");
      expect(row?.item.handoff?.request_type).toBe("goods");
      expect(row?.messages.length).toBe(before);
    });
  });
});

describe("Клиенты · Ждут ответа: переданный лид (D17G-1)", () => {
  it("забирает только тот, кому передали; записка — «Передано» и «Тип обращения»", async () => {
    const state = readMessages();
    const row = state.leads[0];
    if (!row?.item.handoff) throw new Error("нет передачи в моке");
    const target = { id: "u-demo-universal", name: "Демо Широков", initials: "ДШ" };
    row.item.assigned = target;
    row.item.handoff = {
      ...row.item.handoff,
      reasons: [...row.item.handoff.reasons, "handed_over"],
      reason_text: "Нужен расчёт 40 т к пятнице",
      handed_by: { id: "u-demo-registrar", name: "Демо Канцелярова", initials: "ДК" },
      request_type: "goods",
    };
    writeMessages(state);

    await open("universal@demo.example", "?lead=L-2041");
    const note = await screen.findByRole("region", { name: "Записка передачи" });
    expect(within(note).getByText("Демо Канцелярова")).toBeVisible();
    expect(within(note).getByText("Товары")).toBeVisible();
    expect(within(note).getByText(/Нужен расчёт 40 т к пятнице/)).toBeVisible();
    expect(screen.getAllByRole("button", { name: /^Взять/ }).length).toBeGreaterThan(0);
  });
});

describe("лента: склейка страниц и заметок", () => {
  it("без повторов по id; заметки не старше загруженной истории, пока она не догружена", () => {
    const m = (id: number, at: string) => ({
      id,
      author: "lead" as const,
      author_name: null,
      text: String(id),
      created_at: at,
      attachments: [],
      delivery: null,
      channel: "telegram",
      context: null,
    });
    const note = {
      id: 1,
      author_name: null,
      text: "n",
      created_at: "2026-10-27T08:00:00Z",
      visible_to_bot: false,
    };
    const latest = {
      items: [m(2, "2026-10-27T09:00:00Z"), m(3, "2026-10-27T09:05:00Z")],
      notes: [note],
      has_more: true,
    };
    expect(mergeThread([], latest, false).map((e) => e.kind)).toEqual(["message", "message"]);
    const all = mergeThread(
      [m(1, "2026-10-27T07:00:00Z"), m(2, "2026-10-27T09:00:00Z")],
      latest,
      true,
    );
    expect(all.map((e) => (e.kind === "message" ? e.message.id : "note"))).toEqual([
      1,
      "note",
      2,
      3,
    ]);
  });
});

describe("CH-1: причина «отвечать некуда»", () => {
  it("слова по причине CRM; «Позвонить» — если телефон известен, при любой причине (на телефоне)", () => {
    setViewportWidth(390);
    void i18n.changeLanguage("ru");
    const contacts = { telegram: null, phone: null, email: "a@b.example", company: null };
    const { rerender } = render(
      <ReplyState card={{ reply_blocked: "no_email_consent", contacts }} onLogCall={() => {}} />,
    );
    expect(
      screen.getByText(
        "Есть почта, но нет основания обработки — отметьте его, чтобы ответить письмом",
      ),
    ).toBeVisible();
    expect(screen.queryByRole("link", { name: "Позвонить" })).toBeNull();
    rerender(
      <ReplyState
        card={{
          reply_blocked: "email_undeliverable",
          contacts: { ...contacts, phone: "+998900000001" },
        }}
        onLogCall={() => {}}
      />,
    );
    expect(screen.getByText("Письма на этот адрес не доходят")).toBeVisible();
    expect(screen.getByRole("link", { name: "Позвонить" })).toHaveAttribute(
      "href",
      "tel:+998900000001",
    );
  });

  it("на компьютере ссылки tel: нет, «Записать звонок» остаётся", () => {
    setViewportWidth(1440);
    const contacts = { telegram: null, phone: "+998900000001", email: null, company: null };
    render(<ReplyState card={{ reply_blocked: "no_contact", contacts }} onLogCall={() => {}} />);
    expect(screen.queryByRole("link", { name: "Позвонить" })).toBeNull();
    expect(screen.getByRole("button", { name: "Записать звонок" })).toBeVisible();
  });
});

describe("итог неудачной отправки", () => {
  const t = i18n.getFixedT("ru");

  it("«Повторить» — при сбое Telegram, CRM и пока ответ ещё отправляется; без сравнения строк", () => {
    expect(
      sendFailure(
        t,
        new ApiError(502, "INTEGRATION_FAILED", "x", "crm", { reason: "delivery_failed" }),
      ),
    ).toEqual({
      text: "Не отправлено: Telegram не ответил.",
      retry: true,
    });
    expect(sendFailure(t, new ApiError(503, "BACKEND_UNAVAILABLE", "x", "crm")).retry).toBe(true);
    expect(
      sendFailure(
        t,
        new ApiError(502, "INTEGRATION_FAILED", "x", "crm", { reason: "delivery_unknown" }),
      ),
    ).toMatchObject({ retry: true, unknown: true });
    expect(
      sendFailure(t, new ApiError(409, "CONFLICT", "x", "crm", { reason: "delivery_unconfirmed" })),
    ).toEqual({
      text: "Доставка не подтверждена — проверьте у клиента, получил ли он ответ",
      retry: false,
    });
    expect(sendFailure(t, new TypeError("Failed to fetch")).retry).toBe(true);
    // CH-1: текст по каналу ответа — без слова «Telegram» у кабинета и письма; письмо не повторяется
    const refused = new ApiError(502, "INTEGRATION_FAILED", "x", "crm", {
      reason: "delivery_failed",
    });
    expect(sendFailure(t, refused, "cabinet")).toEqual({
      text: "Не отправлено: кабинет клиента недоступен.",
      retry: true,
    });
    expect(sendFailure(t, refused, "email")).toEqual({
      text: "Не отправлено: письмо не ушло.",
      retry: false,
    });
    expect(
      sendFailure(
        t,
        new ApiError(409, "CONFLICT", "x", "crm", { reason: "smtp_not_configured" }),
        "email",
      ),
    ).toEqual({ text: "Почта не подключена — письмо клиенту не уйдёт", retry: false });
    const busy = sendFailure(
      t,
      new ApiError(409, "CONFLICT", "x", "crm", { reason: "reply_in_progress" }),
    );
    expect(busy).toEqual({
      text: "Сообщение ещё отправляется — подождите немного и нажмите «Повторить»",
      retry: true,
    });
    expect(
      sendFailure(t, new ApiError(409, "CONFLICT", "x", "crm", { reason: "take_first" })),
    ).toEqual({
      text: "Сначала заберите лида",
      retry: false,
    });
  });
});

describe("черновик ответа переживает вкладки, но не переходит к другому лиду (UI-LAYOUT-4)", () => {
  for (const width of [1440, 390]) {
    it(`ширина ${String(width)}: «О лиде» и обратно — текст на месте, у другого лида поле пустое`, async () => {
      setViewportWidth(width);
      const view = await open("manager@demo.example", "?lead=L-2081");
      fireEvent.click(await screen.findByRole("radio", { name: "Заметка команде" }));
      fireEvent.change(field(), { target: { value: "Перезвонить после обеда" } });

      fireEvent.click(screen.getByRole("tab", { name: "О лиде" }));
      await waitFor(() => {
        expect(screen.queryByLabelText("Заметка для команды")).toBeNull();
      });
      fireEvent.click(screen.getByRole("tab", { name: "Переписка" }));
      expect(await screen.findByLabelText("Заметка для команды")).toHaveValue(
        "Перезвонить после обеда",
      );

      // другой лид — своё пустое поле
      void view.router.navigate("/crm/leads?lead=L-2070&panel=open&tab=dialog");
      expect(
        await screen.findByRole("heading", { level: 3, name: "ООО «Пример-Снаб»" }),
      ).toBeVisible();
      await waitFor(() => {
        expect(field()).toHaveValue("");
      });
    });
  }
});
