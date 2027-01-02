import type {
  ConversationCard,
  HandoffInfo,
  MessageInboxItem,
  TeamNote,
  ThreadMessage,
} from "../../shared/api/generated/model";

/**
 * Состояние моков «Клиенты · Ждут ответа» (D1-1): очередь передач, карточки лидов, переписка, заметки. Данные выдуманы
 * (репозиторий публичный). Время — относительно момента сброса, чтобы таймер SLA показывал «ждёт 12 мин» и «срок прошёл»
 * в любой день. Хранится в `localStorage` страницы (как «База знаний»); без хранилища — в памяти.
 */
const KEY = "rt-pf-mock-messages";
/** `localStorage[...] = "1"`: Telegram «не отвечает» — ответ клиенту падает с 502 (сценарий «Повторить»). */
export const MOCK_TELEGRAM_DOWN_KEY = "rt-pf-mock-telegram-down";
/** `localStorage[...] = "1"`: Telegram не ответил вовремя — итог отправки неизвестен (502 `delivery_unknown`). */
export const MOCK_TELEGRAM_UNKNOWN_KEY = "rt-pf-mock-telegram-unknown";
/** `localStorage[...] = "1"`: очередь пуста (пустое состояние экрана). */
export const MOCK_INBOX_EMPTY_KEY = "rt-pf-mock-inbox-empty";

export interface LeadMock {
  item: MessageInboxItem;
  card: ConversationCard;
  messages: ThreadMessage[];
  notes: TeamNote[];
  /** Закрыт, отброшен или «принят к сведению» (LH-1): в очереди «Ждут ответа» его нет, карточка по номеру открывается */
  hidden?: boolean;
}

/** «Передать менеджеру» (D17G-1): кому, кто передал, записка — для «Моих задач» и колокольчика менеджера */
export interface HandOverMock {
  seq: number;
  lead: string;
  name: string;
  to: string;
  by: string;
  note: string;
  at: string;
  read: boolean;
}

export interface MessagesMock {
  leads: LeadMock[];
  /** Передачи первой линией (D17G-1); в старом сохранённом состоянии поля нет */
  handovers?: HandOverMock[];
  nextId: number;
  /** Ключи повтора отправленных ответов → id сообщения («Повторить» не дублирует) */
  sent: Record<string, number>;
}

const MINUTE = 60_000;

function ago(base: number, minutes: number): string {
  return new Date(base - minutes * MINUTE).toISOString();
}

const MANAGER = { id: "u-demo-manager", name: "Демо Менеджеров", initials: "ДМ" };

function handoff(base: number, over: Partial<HandoffInfo>): HandoffInfo {
  return {
    priority: "hot",
    state: "open",
    reasons: ["price_or_contract_asked"],
    reason_text: null,
    recommendation: null,
    created_at: ago(base, 12),
    sla_due_at: ago(base, -3),
    snoozed_until: null,
    taken_by: null,
    handed_by: null,
    request_type: null,
    ...over,
  };
}

function thread(base: number, lead: string, lines: [ThreadMessage["author"], string][]) {
  return lines.map(([author, text], index): ThreadMessage => ({
    id: Number(lead.slice(2)) * 1000 + index,
    author,
    author_name: author === "manager" ? MANAGER.name : null,
    text,
    created_at: ago(base, lines.length - index + 10),
    attachments: [],
    delivery: null,
    channel: "telegram",
    context: null,
  }));
}

function history(): [ThreadMessage["author"], string][] {
  const out: [ThreadMessage["author"], string][] = [];
  for (let i = 1; i <= 15; i += 1) {
    out.push(["lead", `Ранее: вопрос о поставке, часть ${String(i)}`]);
    out.push(["bot", `Ранее: ответ бота по базе знаний, часть ${String(i)}`]);
  }
  return out;
}

function initial(): MessagesMock {
  const base = Date.now();
  const pumps: LeadMock = {
    item: {
      lead: "L-2041",
      name: "Азиз Демо",
      group: "handoff",
      language: "ru",
      channel: "telegram",
      unread: true,
      last_message_at: ago(base, 12),
      assigned: null,
      handoff: handoff(base, {
        reason_text: "Просит цену на 40 т",
        recommendation: "Уточнить объём и прислать КП сегодня",
      }),
      note: {
        request: "Насосы Н65, 40 т, доставка до склада",
        facts: {
          interest: ["Профили"],
          timeline: "<3m",
          decision_role: "decision_maker",
          budget_hint: null,
          company: "ООО «Демо-Логистик»",
          company_size: null,
          region: "Ташкентская область",
        },
        last_message: "Сколько будет стоить 40 тонн с доставкой?",
      },
    },
    card: {
      lead: "L-2041",
      name: "Азиз Демо",
      language: "ru",
      channel: "telegram",
      reply_channel: "telegram",
      reply_via: "telegram",
      reply_blocked: null,
      can_return_to_bot: true,
      owner_mode: "waiting",
      assigned: null,
      consent_given_at: ago(base, 60),
      contacts: {
        telegram: "aziz_demo",
        phone: "+998900000041",
        email: null,
        company: "ООО «Демо-Логистик»",
      },
      facts: {
        interest: ["Профили"],
        timeline: "<3m",
        decision_role: "decision_maker",
        budget_hint: null,
        company: "ООО «Демо-Логистик»",
        company_size: null,
        region: "Ташкентская область",
      },
      request: "Насосы Н65, 40 т, доставка до склада",
      handoff: null,
      client_in_erp: false,
    },
    messages: thread(base, "L-2041", [
      ...history(),
      ["lead", "Здравствуйте! Нужны насосы Н65, 40 тонн."],
      ["bot", "Здравствуйте! Насосы Н65 есть в каталоге. Уточните, пожалуйста, склад доставки."],
      ["lead", "Склад Демо-Северный. Заявку прикладываю."],
      ["lead", "Сколько будет стоить 40 тонн с доставкой?"],
      ["bot", "Цену и условия назовёт менеджер — передаю ему ваш вопрос."],
    ]),
    notes: [],
  };
  pumps.card.handoff = pumps.item.handoff;
  const withFile = pumps.messages[pumps.messages.length - 3];
  if (withFile) {
    withFile.attachments = [
      {
        index: 0,
        name: "Заявка-демо.pdf",
        mime: "application/pdf",
        size: 48_213,
        url: `/api/v1/crm/messages/L-2041/attachments/${String(withFile.id)}/0`,
      },
    ];
  }

  const overdue: LeadMock = {
    item: {
      lead: "L-2047",
      name: "Нигора Пример",
      group: "handoff",
      language: "uz",
      channel: "telegram",
      unread: true,
      last_message_at: ago(base, 41),
      assigned: null,
      handoff: handoff(base, {
        priority: "warm",
        reasons: ["human_requested"],
        created_at: ago(base, 40),
        sla_due_at: ago(base, 10),
      }),
      note: {
        request: "Задвижки чугунные, партия на ремонт насосной станции",
        facts: {
          interest: ["Задвижки"],
          timeline: "<1m",
          decision_role: "influencer",
          budget_hint: null,
          company: null,
          company_size: null,
          region: null,
        },
        last_message: "Menejer bilan gaplashsam bo'ladimi?",
      },
    },
    card: {
      lead: "L-2047",
      name: "Нигора Пример",
      language: "uz",
      channel: "telegram",
      reply_channel: "telegram",
      reply_via: "telegram",
      reply_blocked: null,
      can_return_to_bot: true,
      owner_mode: "waiting",
      assigned: null,
      consent_given_at: ago(base, 90),
      contacts: { telegram: "nigora_example", phone: null, email: null, company: null },
      facts: {
        interest: ["Задвижки"],
        timeline: "<1m",
        decision_role: "influencer",
        budget_hint: null,
        company: null,
        company_size: null,
        region: null,
      },
      request: "Задвижки чугунные, партия на ремонт насосной станции",
      handoff: null,
      client_in_erp: false,
    },
    messages: thread(base, "L-2047", [
      ["lead", "Assalomu alaykum! Yog'och shpallar kerak."],
      ["bot", "Assalomu alaykum! Qancha miqdorda kerak?"],
      ["lead", "Menejer bilan gaplashsam bo'ladimi?"],
    ]),
    notes: [],
  };
  overdue.card.handoff = overdue.item.handoff;

  const mine: LeadMock = {
    item: {
      lead: "L-2050",
      name: "Тимур Образцов",
      group: "mine",
      language: "ru",
      channel: "telegram",
      unread: true,
      last_message_at: ago(base, 5),
      assigned: MANAGER,
      handoff: null,
      note: {
        request: "Крепёж для профилей, повторный заказ",
        facts: {
          interest: ["Крепёж"],
          timeline: "<1m",
          decision_role: "decision_maker",
          budget_hint: null,
          company: "АО «Пример-Путь»",
          company_size: null,
          region: null,
        },
        last_message: "Счёт пришлёте сегодня?",
      },
    },
    card: {
      lead: "L-2050",
      name: "Тимур Образцов",
      language: "ru",
      channel: "telegram",
      reply_channel: "telegram",
      reply_via: "telegram",
      reply_blocked: null,
      can_return_to_bot: true,
      owner_mode: "manager",
      assigned: MANAGER,
      consent_given_at: ago(base, 300),
      contacts: {
        telegram: "timur_obrazec",
        phone: null,
        email: "zakupki@example.org",
        company: "АО «Пример-Путь»",
      },
      facts: {
        interest: ["Крепёж"],
        timeline: "<1m",
        decision_role: "decision_maker",
        budget_hint: null,
        company: "АО «Пример-Путь»",
        company_size: null,
        region: null,
      },
      request: "Крепёж для профилей, повторный заказ",
      handoff: null,
      client_in_erp: true,
    },
    messages: thread(base, "L-2050", [
      ["lead", "Добрый день, нужен крепёж как в прошлый раз."],
      ["manager", "Добрый день! Подготовлю КП на тот же состав."],
      ["lead", "Счёт пришлёте сегодня?"],
    ]),
    notes: [
      {
        id: 1,
        author_name: MANAGER.name,
        text: "Клиент платит после поставки — уточнить у бухгалтера",
        created_at: ago(base, 20),
        visible_to_bot: false,
      },
    ],
  };

  const free: LeadMock = {
    item: {
      lead: "L-2060",
      name: "Лид без имени",
      group: "unassigned",
      language: "en",
      channel: "telegram",
      unread: false,
      last_message_at: ago(base, 120),
      assigned: null,
      handoff: null,
      note: {
        request: null,
        facts: {
          interest: [],
          timeline: null,
          decision_role: null,
          budget_hint: null,
          company: null,
          company_size: null,
          region: null,
        },
        last_message: "Hello, do you ship to Kazakhstan?",
      },
    },
    card: {
      lead: "L-2060",
      name: "Лид без имени",
      language: "en",
      channel: "telegram",
      reply_channel: "telegram",
      reply_via: null,
      reply_blocked: "no_consent",
      can_return_to_bot: true,
      owner_mode: "waiting",
      assigned: null,
      consent_given_at: null,
      contacts: { telegram: null, phone: null, email: null, company: null },
      facts: {
        interest: [],
        timeline: null,
        decision_role: null,
        budget_hint: null,
        company: null,
        company_size: null,
        region: null,
      },
      request: null,
      handoff: null,
      client_in_erp: false,
    },
    messages: thread(base, "L-2060", [["lead", "Hello, do you ship to Kazakhstan?"]]),
    notes: [],
  };
  // B-013: ответ, доставку которого Telegram так и не подтвердил (таймаут), — пометка в ленте.
  mine.messages.push({
    id: 2_050_900,
    author: "manager",
    author_name: MANAGER.name,
    text: "Счёт пришлю до конца дня.",
    created_at: ago(base, 4),
    attachments: [],
    delivery: "unconfirmed",
    channel: "telegram",
    context: null,
  });
  // CHAT-1: клиент написал из кабинета со страницы КП — канал «Кабинет», ответ уйдёт туда же.
  const cabinet = cabinetLead(base);
  return {
    leads: [pumps, overdue, mine, cabinet, free, ...channelLeads(base)],
    nextId: 900_000,
    sent: { "draft-demo-unconfirmed": 2_050_900 },
  };
}

/** Беседа кабинета (CHAT-1): компания пишет менеджеру из кабинета, у сообщения — метка КП. Данные выдуманы. */
function cabinetLead(base: number): LeadMock {
  const company = "ООО «Пример-Снаб»";
  const message = (
    id: number,
    author: ThreadMessage["author"],
    text: string,
    minutes: number,
    over: Partial<ThreadMessage> = {},
  ): ThreadMessage => ({
    id,
    author,
    author_name: author === "manager" ? MANAGER.name : null,
    text,
    created_at: ago(base, minutes),
    attachments: [],
    delivery: null,
    channel: "cabinet",
    context: null,
    ...over,
  });
  return {
    item: {
      lead: "L-2070",
      name: company,
      group: "mine",
      language: "ru",
      channel: "cabinet",
      unread: true,
      last_message_at: ago(base, 3),
      assigned: MANAGER,
      handoff: null,
      note: {
        request: null,
        facts: {
          interest: [],
          timeline: null,
          decision_role: null,
          budget_hint: null,
          company,
          company_size: null,
          region: null,
        },
        last_message: "Можно ли поставку разбить на две партии?",
      },
    },
    card: {
      lead: "L-2070",
      name: company,
      language: "ru",
      channel: "cabinet",
      reply_channel: "cabinet",
      reply_via: "cabinet",
      reply_blocked: null,
      can_return_to_bot: false,
      owner_mode: "manager",
      assigned: MANAGER,
      consent_given_at: null,
      contacts: { telegram: null, phone: null, email: "snab@example.org", company },
      facts: {
        interest: [],
        timeline: null,
        decision_role: null,
        budget_hint: null,
        company,
        company_size: null,
        region: null,
      },
      request: null,
      handoff: null,
      client_in_erp: true,
    },
    messages: [
      message(2_070_001, "lead", "Добрый день! Посмотрели КП, есть вопрос по срокам.", 30, {
        author_name: "Анна Примерова",
        context: { kind: "quote", number: "KP-2026-0042" },
      }),
      message(2_070_002, "manager", "Здравствуйте! Слушаю вас.", 20),
      message(2_070_003, "lead", "Можно ли поставку разбить на две партии?", 3, {
        author_name: "Анна Примерова",
        context: { kind: "quote", number: "KP-2026-0042" },
      }),
    ],
    notes: [],
  };
}

const NO_FACTS = {
  interest: [],
  timeline: null,
  decision_role: null,
  budget_hint: null,
  company: null,
  company_size: null,
  region: null,
};

/**
 * CH-1: лиды, у которых канал ответа не Telegram. Веб-форма только с телефоном — отвечать некуда, «Позвонить»; веб-форма с
 * почтой — ответ письмом; передача из кабинета клиента, у которого есть владелец (я): «Взять» видно именно ему.
 */
function channelLeads(base: number): LeadMock[] {
  const row = (
    lead: string,
    name: string,
    group: MessageInboxItem["group"],
    over: Partial<ConversationCard>,
    request: string,
    handoffInfo: HandoffInfo | null = null,
  ): LeadMock => {
    const channel = over.channel ?? "web";
    return {
      item: {
        lead,
        name,
        group,
        language: "ru",
        channel,
        unread: true,
        last_message_at: ago(base, 25),
        assigned: over.assigned ?? null,
        handoff: handoffInfo,
        note: {
          request,
          facts: { ...NO_FACTS, company: over.contacts?.company ?? null },
          last_message: null,
        },
      },
      card: {
        lead,
        name,
        language: "ru",
        channel,
        reply_channel: null,
        reply_via: null,
        reply_blocked: "no_contact",
        can_return_to_bot: false,
        owner_mode: "waiting",
        assigned: null,
        consent_given_at: ago(base, 25),
        contacts: { telegram: null, phone: null, email: null, company: null },
        facts: { ...NO_FACTS, company: over.contacts?.company ?? null },
        request,
        handoff: handoffInfo,
        client_in_erp: false,
        ...over,
      },
      messages: [],
      notes: [],
    };
  };
  const leads = [
    row(
      "L-2080",
      "Алишер Звонков",
      "unassigned",
      {
        reply_blocked: "phone_only",
        contacts: {
          telegram: null,
          phone: "+998900000080",
          email: null,
          company: "ООО «Демо-Сервис»",
        },
      },
      "Нужны кабели силовые, 200 шт",
    ),
    row(
      "L-2081",
      "Дильбар Почтова",
      "unassigned",
      {
        reply_via: "email",
        reply_blocked: null,
        letter: { id: 18, subject: "Нужен прайс на задвижки" },
        contacts: {
          telegram: null,
          phone: "+998900000081",
          email: "dilbar@example.org",
          company: null,
        },
      },
      "Нужен прайс на задвижки",
    ),
    row(
      "L-2090",
      "ООО «Пример-Волна»",
      "handoff",
      {
        channel: "cabinet",
        reply_channel: "cabinet",
        reply_via: "cabinet",
        reply_blocked: null,
        assigned: MANAGER,
        contacts: {
          telegram: null,
          phone: null,
          email: "cargo@example.org",
          company: "ООО «Пример-Волна»",
        },
      },
      "Вопрос по графику поставки",
      handoff(base, {
        reasons: ["cabinet_message"],
        priority: "warm",
        created_at: ago(base, 7),
        sla_due_at: ago(base, -8),
      }),
    ),
  ];
  // LEADS-WAIT-1: the request of the site form is the first item of the conversation
  const called = leads[0];
  if (called) {
    called.messages = [
      {
        id: 2_000_000_000,
        author: "lead",
        author_name: "Алишер Звонков",
        text: "Нужны кабели силовые, 200 шт",
        created_at: ago(base, 25),
        attachments: [],
        delivery: null,
        channel: "web",
        context: null,
      },
    ];
  }
  // A repeat request from the site form is an incoming message of the feed (channel `web`).
  const post = leads[1];
  if (post) {
    // CONV-1: письмо клиента в переписке лида (синтетический номер = 2 000 000 000 + номер письма) и копия для ответа
    post.card.reply_cc = ["boss@client.example"];
    post.messages = [
      {
        id: 2_000_000_018,
        author: "lead",
        author_name: "Дильбар Почтова",
        text: "Добрый день! Пришлите, пожалуйста, прайс на задвижки.\n\nПозиция | Кол-во\nЗадвижка DN50 | 10\nЗадвижка DN80 | 4",
        created_at: ago(base, 40),
        attachments: [],
        delivery: null,
        channel: "email",
        context: null,
        letter: {
          mail_id: 18,
          subject: "Нужен прайс на задвижки",
          from_email: "dilbar@example.org",
          from_name: "Дильбар Почтова",
          cc: ["boss@client.example"],
          quote: "> Ранее: мы обсуждали поставку задвижек\n\n-- \nС уважением, Дильбар",
        },
      },
      {
        id: 2_081_001,
        author: "lead",
        author_name: "Дильбар Почтова",
        text: "Нужен прайс на задвижки и сроки поставки",
        created_at: ago(base, 25),
        attachments: [],
        delivery: null,
        channel: "web",
        context: null,
      },
    ];
  }
  const pumps = leads[2];
  if (pumps) {
    pumps.messages = [
      {
        id: 2_090_001,
        author: "lead",
        author_name: "Руслан Орлов",
        text: "Подскажите, когда придёт вторая партия?",
        created_at: ago(base, 8),
        attachments: [],
        delivery: null,
        channel: "cabinet",
        context: null,
      },
    ];
  }
  return leads;
}

let memory: MessagesMock | null = null;

export function readMessages(): MessagesMock {
  try {
    const raw = window.localStorage.getItem(KEY);
    if (raw) return JSON.parse(raw) as MessagesMock;
  } catch {
    if (memory) return structuredClone(memory);
  }
  if (memory) return structuredClone(memory);
  const state = initial();
  writeMessages(state);
  return state;
}

export function writeMessages(state: MessagesMock): void {
  memory = state;
  try {
    window.localStorage.setItem(KEY, JSON.stringify(state));
  } catch {
    // Остаётся копия в памяти.
  }
}

export function resetMessages(): void {
  memory = null;
  try {
    window.localStorage.removeItem(KEY);
  } catch {
    // Нечего сбрасывать.
  }
}

export function mockFlag(key: string): boolean {
  try {
    return window.localStorage.getItem(key) === "1";
  } catch {
    return false;
  }
}
