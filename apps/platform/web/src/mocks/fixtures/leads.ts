import { teamOf } from "../leadTeam";
import type {
  ClientCard,
  ClientInvitation,
  ClientRow,
  HandoffFacts,
  HandoffInfo,
  LeadCard,
  LeadPlatformStatus,
  LeadRow,
  LeadViewCounts,
  PersonRef,
} from "../../shared/api/generated/model";

/**
 * Состояние моков «Клиенты · Лиды, Клиенты и „Создать заявку“» (D1-2b). Данные выдуманы (репозиторий
 * публичный): имена, компании, ИНН и телефоны — демо. Время — относительно момента сброса. Хранится в `localStorage`
 * страницы (ключ `rt-pf-mock-crm-leads`), без хранилища — в памяти; тесты чистят `localStorage` целиком, `resetLeads` —
 * то же для памяти.
 */
const KEY = "rt-pf-mock-crm-leads";
/** `localStorage[...] = "1"`: ERP недоступна — новая заявка не доходит до ERP (`transfer: failed`, «Повторить»). */
export const MOCK_ERP_DOWN_KEY = "rt-pf-mock-erp-down";
/** Сотрудник демо-сессии «Менеджер» — ведёт один из лидов (`scope=mine`). */
export const MOCK_MANAGER_ID = "u-demo-manager";

export interface LeadMockRow {
  row: LeadRow;
  card: LeadCard;
  /** Как в CRM: согласие и канал лида решают отказы «Создать заявку» */
  consent: boolean;
}

export interface LeadsMock {
  leads: LeadMockRow[];
  clients: ClientCard[];
  /** `request_key` → id заявки (повтор формы не создаёт вторую) */
  keys: Record<string, number>;
  nextDeal: number;
  nextClient: number;
  /** NNN следующего номера ЗВ */
  nextNumber: number;
}

const MINUTE = 60_000;

function ago(base: number, minutes: number): string {
  return new Date(base - minutes * MINUTE).toISOString();
}

const MANAGER: PersonRef = { id: MOCK_MANAGER_ID, name: "Демо Менеджеров", initials: "ДМ" };

function facts(over: Partial<HandoffFacts> = {}): HandoffFacts {
  return {
    interest: [],
    timeline: null,
    decision_role: null,
    budget_hint: null,
    company: null,
    company_size: null,
    region: null,
    ...over,
  };
}

function handoff(base: number, over: Partial<HandoffInfo>): HandoffInfo {
  return {
    priority: "hot",
    state: "open",
    reasons: ["price_or_contract_asked"],
    reason_text: null,
    recommendation: null,
    created_at: ago(base, 12),
    sla_due_at: new Date(base + 3 * MINUTE).toISOString(),
    snoozed_until: null,
    taken_by: null,
    handed_by: null,
    request_type: null,
    ...over,
  };
}

/** Письмо целиком (~40 строк): так приходит «need» лида из почты. */
export const LONG_LETTER = [
  "Добрый день!",
  "",
  ...Array.from(
    { length: 18 },
    (_, i) =>
      `Пункт ${String(i + 1)}: просим выставить коммерческое предложение на поставку крепёжных наборов.`,
  ),
  "",
  "С уважением,",
  "Отдел снабжения",
].join("\n");

export interface Spec {
  id: number;
  name: string;
  status: LeadPlatformStatus;
  channel: string;
  need: string | null;
  minutes: number;
  consent: boolean;
  telegram?: string;
  phone?: string;
  email?: string;
  company?: string;
  assigned?: PersonRef;
  handoff?: Partial<HandoffInfo>;
  overdue?: boolean;
  unread?: boolean;
  clientId?: number;
  /** Лид уже привязан к клиенту (веб-лид по телефону): карточка называет клиента и контакт клиента, в котором CRM узнала лида */
  linked?: { client: { id: number; name: string; inn: string | null }; contact: number | null };
  interest?: string[];
  origin?: LeadCard["origin"];
  emailProblem?: LeadCard["email_problem"];
  /** PARTNER-GUARD: компания лида по его почте уже на пути партнёра (заявка на подключение, приглашён, поставщик) */
  partnerHint?: LeadCard["partner_hint"];
  /** Лид из письма: тема и номер письма вместо копии текста (`need` — только тема) */
  letter?: { id: number; subject: string };
  /** КАН-1: что клиент выбрал в форме для ответа */
  replyTo?: "email" | "telegram";
  /** Причина отказа: текст записи, у новых записей — ещё код справочника ERP и подписи */
  lost?: { text: string; code?: string; names?: LeadCard["lost_reason_names"] };
}

export function lead(base: number, spec: Spec): LeadMockRow {
  const number = `L-${String(spec.id).padStart(4, "0")}`;
  const lastAt = ago(base, spec.minutes);
  const info = spec.handoff ? handoff(base, spec.handoff) : null;
  const row: LeadRow = {
    lead: number,
    name: spec.name,
    status: spec.status,
    channel: spec.channel,
    language: "ru",
    assigned: spec.assigned ?? null,
    need: spec.need,
    last_message_at: lastAt,
    waiting_since: null, // считается при отдаче, как в CRM (`crmLeads.served`)
    unread: spec.unread ?? false,
    handoff_open: info !== null && (info.state === "open" || info.state === "snoozed"),
    take: spec.assigned == null,
    overdue: spec.overdue ?? false,
    client_id: spec.clientId ?? null,
    ...(spec.lost
      ? {
          lost_reason: spec.lost.text,
          lost_reason_code: spec.lost.code ?? null,
          lost_reason_names: spec.lost.names ?? null,
        }
      : {}),
  };
  // CH-1: канал ответа, как считает CRM (`domain/reply_channel.py`): Telegram при согласии, письмо веб- и почтовому лиду.
  const viaEmail = Boolean(spec.email) && (spec.channel === "web" || spec.channel === "email");
  // Адрес не доставляет (отчёт о недоставке): письмом отвечать нельзя, как у CRM (`email_undeliverable`)
  const mailDead = Boolean(spec.emailProblem);
  // КАН-1: «почта» у живого адреса веб-лида стоит выше умолчательного порядка — как `reply_via` в CRM
  const chosenMail = spec.replyTo === "email" && viaEmail && !mailDead;
  const via = chosenMail
    ? "email"
    : spec.telegram && spec.consent
      ? "telegram"
      : spec.consent && spec.email && !mailDead
        ? "email"
        : viaEmail && !mailDead
          ? "email"
          : null;
  const blocked = via
    ? null
    : spec.telegram
      ? "no_consent"
      : spec.email
        ? mailDead
          ? "email_undeliverable"
          : "no_email_consent"
        : spec.phone
          ? "phone_only"
          : "no_contact";
  const card: LeadCard = {
    lead: number,
    name: spec.name,
    status: spec.status,
    channel: spec.channel,
    language: "ru",
    assigned: spec.assigned ?? null,
    contacts: {
      telegram: spec.telegram ?? null,
      phone: spec.phone ?? null,
      email: spec.email ?? null,
      company: spec.company ?? null,
    },
    reply_via: via,
    reply_blocked: blocked,
    reply_to: spec.replyTo ?? null,
    phone_requested_at: null,
    consent: {
      given_at: spec.consent ? ago(base, 60 * 24) : null,
      method:
        spec.consent && (spec.channel === "phone" || spec.letter)
          ? spec.letter
            ? "email"
            : "phone"
          : null,
    },
    facts: facts({ interest: spec.interest ?? [], company: spec.company ?? null }),
    need: spec.need,
    ...(spec.letter ? { letter: spec.letter } : {}),
    interest: spec.interest ?? [],
    handoff: info,
    last_messages: spec.need
      ? [
          { author: "lead", text: spec.need, at: ago(base, spec.minutes + 3) },
          {
            author: "bot",
            text: "Уточню у менеджера и вернусь с ответом.",
            at: ago(base, spec.minutes + 2),
          },
          { author: "lead", text: "Сколько это будет стоить?", at: lastAt },
        ]
      : [],
    client: spec.linked?.client ?? null,
    client_contact: spec.linked?.contact ?? null,
    confirmation: null,
    first_response: { due_at: null, overdue: false },
    invitation: null,
    email_problem: spec.emailProblem ?? null,
    origin: spec.origin ?? null,
    ...(spec.partnerHint ? { partner_hint: spec.partnerHint } : {}),
    ...(spec.lost
      ? {
          lost_reason: spec.lost.text,
          lost_reason_code: spec.lost.code ?? null,
          lost_reason_names: spec.lost.names ?? null,
        }
      : {}),
  };
  return { row, card, consent: spec.consent };
}

function invitation(base: number): ClientInvitation {
  return {
    status: "sent",
    channel: "telegram",
    sent_via: ["telegram"],
    sent_at: ago(base, 60 * 26),
    contact_name: "Бобур Снабженцев",
    error_text: null,
    available_channels: ["email", "telegram", "both"],
    suggested_channel: "email",
    can_resend: true,
  };
}

function clientCards(base: number): ClientCard[] {
  const ok = { contacts: "ok", requests: "ok", documents: "ok" } as const;
  return [
    {
      id: 3,
      name: "ООО Ровно-Сервис Демо",
      inn: "300000003",
      segment: "Промышленность",
      in_erp: true,
      in_cabinet: true,
      handoff: { status: "done", error: null },
      contacts: [
        {
          id: 31,
          name: "Бобур Снабженцев",
          position: "Начальник снабжения",
          phone: null,
          email: null,
          telegram: "bobur_demo",
          channels: ["telegram"],
          preferred_channel: "telegram",
          is_primary: true,
        },
        {
          id: 32,
          name: "Лола Бухгалтерова",
          position: "Бухгалтер",
          phone: null,
          email: "buh@relservice.example",
          telegram: null,
          channels: ["email"],
          preferred_channel: "email",
          email_problem: { reason: "mailbox_not_found", at: "2026-10-27T09:30:00Z" },
          is_primary: false,
        },
        {
          id: 33,
          name: "Малика Тестова",
          position: null,
          phone: "+998 90 123-00-99",
          email: "malika@relservice.example",
          telegram: null,
          channels: ["phone", "email"],
          preferred_channel: null,
          is_primary: false,
        },
      ],
      leads: [
        {
          lead: "L-2033",
          name: "Бобур Снабженцев",
          status: "client",
          last_message_at: ago(base, 90),
          contact: 31,
          can_add_contact: false,
        },
        {
          lead: "L-2012",
          name: "Ровно-Сервис (сайт)",
          status: "client",
          last_message_at: ago(base, 60 * 30),
          contact: null,
          can_add_contact: false,
        },
        {
          // CP-ADD-PERSON: человек из лида, которого среди контактов нет — «Добавить в контакты»
          lead: "L-2018",
          name: "Сардор Директоров",
          status: "client",
          last_message_at: ago(base, 60 * 26),
          contact: null,
          can_add_contact: true,
        },
      ],
      requests: [
        {
          deal: 301,
          number: "ПР-2026-018",
          title: "Заявка: ООО Ровно-Сервис Демо",
          summary: "Насосы Н65, 4 комплекта",
          step: "PAYMENT",
          project: true,
          client_sees: "awaiting_payment",
          cabinet_status: null,
          urgency: "normal",
          transfer: "done",
          transfer_error: null,
          created_at: ago(base, 60 * 24 * 20),
          letter_file_id: null,
        },
        {
          deal: 302,
          number: "ЗВ-2026-031",
          title: "Заявка: ООО Ровно-Сервис Демо",
          summary: "Накладки 4-дырные, 600 шт",
          step: "QUOTE",
          project: false,
          client_sees: "awaiting_decision",
          cabinet_status: "quoted",
          urgency: "urgent",
          transfer: "done",
          transfer_error: null,
          created_at: ago(base, 60 * 24 * 5),
          letter_file_id: null,
        },
        {
          deal: 303,
          number: null,
          title: "Заявка: ООО Ровно-Сервис Демо",
          summary: "Болты закладные, 2000 шт",
          step: "REQUEST",
          project: false,
          client_sees: "in_work",
          cabinet_status: "new",
          urgency: "normal",
          transfer: "failed",
          transfer_error: "erp_unavailable",
          created_at: ago(base, 60 * 3),
          letter_file_id: null,
        },
      ],
      documents: [
        {
          id: 3101,
          title: "Договор поставки",
          type: "contract",
          number: "ДОГ-2026/018",
          date: "2026-10-12",
          visible_to_client: true,
        },
        {
          id: 3102,
          title: "Счёт на предоплату",
          type: "invoice",
          number: "СЧ-2026/044",
          date: "2026-10-15",
          visible_to_client: true,
        },
      ],
      invitation: invitation(base),
      partner_requests: [],
      sources: ok,
    },
    {
      id: 4,
      name: "ООО Демо-Волна",
      inn: "300000004",
      segment: null,
      in_erp: true,
      in_cabinet: false,
      handoff: { status: "done", error: null },
      contacts: [
        {
          id: 41,
          name: "Тимур Орлов",
          position: null,
          phone: "+998900000041",
          email: null,
          telegram: null,
          channels: ["phone"],
          preferred_channel: null,
          is_primary: true,
        },
      ],
      leads: [
        {
          lead: "L-2055",
          name: "Тимур Орлов",
          status: "client",
          last_message_at: ago(base, 60 * 5),
          contact: null,
          can_add_contact: false,
        },
      ],
      requests: [],
      documents: [],
      invitation: null,
      partner_requests: [],
      sources: ok,
    },
    {
      id: 5,
      name: "ИП Демо-Путь",
      inn: null,
      segment: null,
      in_erp: false,
      in_cabinet: false,
      handoff: { status: "failed", error: "erp_inn_conflict" },
      contacts: [],
      leads: [],
      requests: [],
      documents: [],
      invitation: null,
      partner_requests: [],
      sources: ok,
    },
    {
      // Длинное официальное название и длинное имя человека, телефон которого совпадает с лидом L-2077 (WIZ-CONTACT):
      // сервер узнаёт его, форма просит выбрать «Это он же» или «Это другой человек»
      id: 7,
      name: "Общество с ограниченной ответственностью «Объединённая транспортно-логистическая компания Юг»",
      inn: "300000004",
      segment: null,
      in_erp: true,
      in_cabinet: false,
      handoff: { status: "done", error: null },
      contacts: [
        {
          id: 71,
          name: "Абдурахмонов Шохжахон Мирзаахмад-оглы",
          position: null,
          phone: "+998 90 000-00-77",
          email: null,
          telegram: null,
          channels: ["phone"],
          preferred_channel: null,
          is_primary: true,
        },
      ],
      leads: [],
      requests: [],
      documents: [],
      // INVITE-PATH: клиент в учёте, приглашений не было — CRM отдаёт заготовку «не отправлялось» без канала и времени
      invitation: {
        status: "skipped",
        channel: null,
        sent_via: [],
        sent_at: null,
        contact_name: null,
        error_text: null,
        available_channels: ["email", "telegram", "both"],
        suggested_channel: "email",
        can_resend: true,
      },
      partner_requests: [],
      sources: ok,
    },
    {
      id: 6,
      name: "АО Демо-Терминал",
      inn: "300000006",
      segment: "Порты",
      in_erp: true,
      in_cabinet: false,
      handoff: { status: "done", error: null },
      contacts: [
        {
          id: 61,
          name: "Дилноза Терминалова",
          position: null,
          phone: null,
          email: "dilnoza@terminal.example",
          telegram: null,
          channels: ["email"],
          preferred_channel: null,
          is_primary: true,
        },
      ],
      leads: [],
      requests: [],
      documents: [],
      // B-MAIL-1: письмо-приглашение не ушло — почта не настроена (итог из журнала почты CRM)
      invitation: {
        status: "failed",
        channel: "email",
        sent_via: [],
        sent_at: null,
        contact_name: "Дилноза Терминалова",
        error_text: "Почта не настроена (Настройки · Подключения · Почта), письмо не отправлено.",
        available_channels: ["email"],
        suggested_channel: "email",
        can_resend: true,
      },
      // PART-CRM: партнёр из кабинета ERP совпал по ИНН, привязка только с подтверждения менеджера
      partner_requests: [
        {
          id: 31,
          erp_company_id: 214,
          company_name: "Демо Мануфактуринг ООО",
          matched_by: "inn",
          contacts: [{ full_name: "Иванов Пётр", email: "ivanov@manufacturing.example" }],
          created_at: ago(base, 45),
          request: false,
        },
      ],
      sources: ok,
    },
  ];
}

function initial(): LeadsMock {
  const base = Date.now();
  const leads = [
    lead(base, {
      id: 2041,
      name: "Азиз Демо",
      status: "wants_quote",
      channel: "telegram",
      need: "Насосы Н65, 40 т",
      minutes: 12,
      consent: true,
      telegram: "aziz_demo",
      company: "ООО Демо-Логистик",
      handoff: {},
      unread: true,
      interest: ["Профили"],
      // лид бота по ссылке ?start=src-google_cmp-spring: форма не пишется, только кампания и источник (LID-5b)
      origin: {
        form: null,
        page: null,
        referrer: null,
        utm_medium: null,
        campaign: "spring",
        utm_source: "google",
        language: "uz",
      },
    }),
    lead(base, {
      id: 2044,
      name: "Шахноза Демо",
      status: "wants_quote",
      channel: "web",
      need: "Частотные преобразователи, 20 шт",
      minutes: 40,
      consent: true,
      email: "shakhnoza@demo.example",
      replyTo: "email",
      company: "ООО Демо-Строй",
      assigned: MANAGER,
      handoff: { state: "taken", taken_by: MANAGER },
      origin: {
        form: "site-partner",
        page: "/contacts/",
        referrer: "t.me/railtech_news",
        campaign: "depo-nov",
        utm_source: "tg",
        utm_medium: "post",
        language: "ru",
      },
    }),
    lead(base, {
      id: 2046,
      name: "Дилшод Демо",
      status: "new",
      channel: "email",
      need: "Подшипники для вагонов",
      minutes: 55,
      consent: true,
      email: "dilshod@demo.example",
      // выбрал Telegram, но бот не открывал — CRM ответит на почту (reply_via=email)
      replyTo: "telegram",
    }),
    lead(base, {
      id: 2048,
      name: "Новый посетитель",
      status: "new",
      channel: "telegram",
      need: null,
      minutes: 3,
      consent: true,
      telegram: "visitor_demo",
      replyTo: "telegram",
    }),
    lead(base, {
      id: 2050,
      name: "Отабек Демо",
      status: "dialog",
      channel: "telegram",
      need: "Подшипники роликовые",
      minutes: 25,
      consent: true,
      telegram: "otabek_demo",
      assigned: MANAGER,
    }),
    lead(base, {
      id: 2060,
      name: "Ждёт ответа Демо",
      status: "no_answer",
      channel: "email",
      // длинное письмо с сайта почтой: проверка свёртки «Показать полностью» (СЦ-7)
      need: [
        "Крепёжные наборы, срочно",
        ...Array.from(
          { length: 18 },
          (_, i) =>
            `Позиция ${String(i + 1)}: крепёжный набор КН-957-Г, по ГОСТ 8240, поставка на склад в Ташкенте.`,
        ),
        "Просим выставить коммерческое предложение и назвать срок поставки.",
      ].join("\n"),
      minutes: 95,
      consent: true,
      email: "wait@demo.example",
      handoff: {
        reasons: ["callback_requested"],
        priority: "warm",
        created_at: ago(base, 95),
        sla_due_at: ago(base, 35),
      },
      overdue: true,
    }),
    // Лид со звонка уже привязан к клиенту по телефону; его телефон совпал с НЕосновным контактом клиента (WIZ-CONTACT-2)
    lead(base, {
      id: 2100,
      name: "Малика Тестова",
      status: "dialog",
      channel: "phone",
      need: "Подшипники насосные, 40 шт",
      minutes: 40,
      consent: true,
      phone: "+998901230099",
      company: "ООО Ровно-Сервис Демо",
      clientId: 3,
      linked: {
        client: { id: 3, name: "ООО Ровно-Сервис Демо", inn: "300000003" },
        contact: 33,
      },
    }),
    // Тот же клиент, но телефон лида не совпал ни с одним контактом: лид для компании новый человек
    lead(base, {
      id: 2101,
      name: "Новый Человек",
      status: "dialog",
      channel: "phone",
      need: "Подшипники опорные",
      minutes: 41,
      consent: true,
      phone: "+998909990000",
      company: "ООО Ровно-Сервис Демо",
      clientId: 3,
      linked: {
        client: { id: 3, name: "ООО Ровно-Сервис Демо", inn: "300000003" },
        contact: null,
      },
    }),
    lead(base, {
      id: 2033,
      name: "Бобур Снабженцев",
      status: "client",
      channel: "telegram",
      need: "Насосы Н65",
      minutes: 90,
      consent: true,
      telegram: "bobur_demo",
      company: "ООО Ровно-Сервис Демо",
      clientId: 3,
    }),
    lead(base, {
      id: 2020,
      name: "Отказ Демо",
      status: "lost",
      channel: "referral",
      need: "Цена ниже рынка",
      minutes: 60 * 48,
      consent: true,
      phone: "+998900000020",
      // запись прежней версии: причина — только текст, кода нет; показывается как есть
      lost: { text: "Выбрал другого поставщика" },
    }),
    lead(base, {
      id: 2077,
      name: "Звонок Демо",
      status: "dialog",
      channel: "phone",
      need: "Кабели силовые, 200 шт",
      minutes: 50,
      consent: false,
      phone: "+998900000077",
      company: "ООО Демо-Сервис",
    }),
    // Беседа из кабинета (CHAT-1): лид из «Сообщений» есть и в списке, его диалог открывается из строки
    lead(base, {
      id: 2070,
      name: "ООО «Пример-Снаб»",
      status: "dialog",
      channel: "cabinet",
      need: "Можно ли поставку разбить на две партии?",
      minutes: 3,
      consent: false,
      email: "snab@example.org",
      assigned: MANAGER,
      unread: true,
    }),
    // Лид формы сайта без повторов: его запрос — первое сообщение переписки (LEADS-WAIT-1)
    lead(base, {
      id: 2080,
      name: "Алишер Звонков",
      status: "new",
      channel: "web",
      need: "Нужны кабели силовые, 200 шт",
      minutes: 25,
      consent: true,
      phone: "+998900000080",
      company: "ООО «Демо-Сервис»",
      unread: true,
    }),
    // Повторная заявка с сайта (#1030): входящее «Сайт» поднимает лид в «Ждут ответа»
    lead(base, {
      id: 2081,
      name: "Дильбар Почтова",
      status: "dialog",
      channel: "email",
      need: "Нужен прайс на задвижки",
      minutes: 25,
      consent: false,
      phone: "+998900000081",
      email: "dilbar@example.org",
      unread: true,
    }),
    // Лид из письма: в «need» целое письмо с переводами строк (L-0015 на проде) — в таблице две строки
    lead(base, {
      id: 2090,
      name: "Письмо Демо",
      status: "dialog",
      channel: "email",
      need: LONG_LETTER,
      minutes: 70,
      consent: false,
      email: "letter@demo.example",
    }),
    // Лид из настоящего письма: тема и «Открыть письмо» вместо текста, основание обработки записано само (письмом)
    lead(base, {
      id: 2091,
      name: "Письмо с темой Демо",
      status: "new",
      channel: "email",
      need: "Запрос КП на насосные агрегаты",
      letter: { id: 18, subject: "Запрос КП на насосные агрегаты" },
      minutes: 30,
      consent: true,
      email: "buyer@demo.example",
      emailProblem: { reason: "domain_not_found", at: "2026-10-27T10:15:00Z" },
    }),
    // PARTNER-GUARD: писал по почте, чтобы стать партнёром; у его компании уже заявка на подключение (supplier)
    lead(base, {
      id: 2095,
      name: "Лю Вэй Демо",
      status: "dialog",
      channel: "email",
      need: "Хотим стать вашим местным партнёром для тендера",
      minutes: 80,
      consent: true,
      email: "liu.wei@candidate.example",
      company: "Candidate Pump Demo Co",
      partnerHint: "application",
    }),
  ];
  const client = leads.find((l) => l.row.lead === "L-2033");
  if (client) {
    client.card.client = { id: 3, name: "ООО Ровно-Сервис Демо", inn: "300000003" };
    client.row.company = "ООО Ровно-Сервис Демо";
    client.card.invitation = invitation(base);
  }
  return {
    leads,
    clients: clientCards(base),
    keys: {},
    nextDeal: 400,
    nextClient: 10,
    nextNumber: 40,
  };
}

let memory: LeadsMock | null = null;

export function readLeads(): LeadsMock {
  try {
    const raw = window.localStorage.getItem(KEY);
    if (raw) return JSON.parse(raw) as LeadsMock;
  } catch {
    if (memory) return structuredClone(memory);
  }
  if (memory) return structuredClone(memory);
  const state = initial();
  writeLeads(state);
  return state;
}

export function writeLeads(state: LeadsMock): void {
  memory = state;
  try {
    window.localStorage.setItem(KEY, JSON.stringify(state));
  } catch {
    // Остаётся копия в памяти.
  }
}

export function resetLeads(): void {
  memory = null;
  try {
    window.localStorage.removeItem(KEY);
  } catch {
    // Нечего сбрасывать.
  }
}

/** Строка списка клиентов из карточки: открытые заявки — не проекты в «Выполнено» и не отказ. */
export function clientRow(card: ClientCard): ClientRow {
  const open = card.requests.filter((r) => r.step !== "DONE" && r.step !== "LOST").length;
  const times = card.leads.map((l) => l.last_message_at).filter((t): t is string => Boolean(t));
  times.sort();
  return {
    id: card.id,
    name: card.name,
    inn: card.inn,
    in_erp: card.in_erp,
    open_requests: open,
    last_activity_at: times.length ? (times[times.length - 1] ?? null) : null,
    handoff_status: card.handoff.status,
  };
}

/** Строки списка лидов: без заявок на подключение партнёров; отброшенные (спам, дубль) — только в «Закрытых» */
export function openLeadRows(): LeadRow[] {
  return readLeads()
    .leads.filter((l) => l.card.partner_application == null)
    .map((l) => l.row);
}

/** Виды списка, как в CRM (`lead_views`): «ждёт» — клиент написал последним или открыта передача от бота */
export function inLeadView(
  row: LeadRow,
  view: keyof LeadViewCounts,
  me: string | number | undefined,
) {
  const closed = row.status === "lost" || row.status === "handed_partner";
  if (view === "closed") return closed;
  if (closed) return false;
  const waiting = row.unread || row.handoff_open;
  if (view === "waiting") return waiting;
  if (view === "overdue") return waiting && row.overdue;
  if (view === "mine") return me !== undefined && row.assigned?.id === me;
  if (view === "unassigned") return !row.assigned;
  if (view === "team") return row.assigned !== null && (teamOf(me)?.has(row.assigned.id) ?? false);
  return true;
}
