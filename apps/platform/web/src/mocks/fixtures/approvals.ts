import type {
  EdsPerson,
  EdsRouteStep,
  MemoApprovalCard,
  QuoteApprovalCard,
  QuoteChannels,
  QuoteChecklistLine,
  QuoteDelivery,
  QuoteDeliveryLine,
  QuoteSendChannel,
} from "../../shared/api/generated/model";

import { companyDayIn } from "./dates";
import { itemRefOf } from "./itemRef";

/**
 * Вымышленные КП на одобрение и документы на согласовании для MSW (D1-4, BFF 0.24.0): те же формы, что вернёт BFF по
 * `platform-bff.yaml`. Названия компаний и имена выдуманы (репозиторий публичный). Состояние живёт в памяти страницы: решение
 * меняет маршрут, и следующий запрос списка и карточки его видит; `resetApprovals()` возвращает исходное (тесты).
 */
const person = (id: number, name: string): EdsPerson => ({ crm_user_id: id, full_name: name });
export const SUPPLY_PERSON = person(31, "Демо Снабженцев");
export const ENGINEER_PERSON = person(41, "Демо Инженеров");
export const MANAGER_PERSON = person(2, "Демо Менеджеров");
export const DIRECTOR_PERSON = person(1, "Демо Директоров");
export const OFFICE_PERSON = person(61, "Демо Офисовая");
export const ACCOUNTANT_PERSON = person(51, "Демо Бухгалтеров");
/** Сотрудник сессии мока -> `crm_user_id` автора (менеджер мока пишет служебки от своего имени). */
export const MOCK_USER_CRM_ID: Record<string, number> = {
  "u-demo-manager": 2,
  "u-demo-director": 1,
  "u-demo-supply": 31,
  "u-demo-accountant": 51,
};

const step = (
  label: string,
  status: EdsRouteStep["status"],
  extra: Partial<EdsRouteStep> = {},
): EdsRouteStep => ({
  label,
  status,
  decided_by: null,
  decided_at: null,
  comment: null,
  ...extra,
});

function line(
  code: QuoteChecklistLine["code"],
  ok: boolean,
  extra: Partial<QuoteChecklistLine> = {},
): QuoteChecklistLine {
  return {
    code,
    ok,
    blocking: code !== "due",
    by_name: null,
    at: null,
    ...extra,
  };
}

interface QuoteSeed {
  n: number;
  version?: number;
  client: string;
  request: number;
  title: string;
  total: string;
  subtotal: string;
  vat: string;
  cost: string;
  marginPct: string;
  /** Снимок, выпущенный до РАСЧ-3 (3): маржа и себестоимость только по строкам, `margin_basis` в нём нет */
  linesBasis?: boolean;
  marginAmount: string;
  /** Красные строки чек-листа */
  red?: ("visa_services" | "due")[];
  /** ERP не ответил: строк и итогов нет, остаётся снимок EDS */
  erpDown?: boolean;
  channels: { telegram: boolean; cabinet: boolean; email: boolean };
  lines: [string, number, string, string, number][];
  /** СОПОСТ-1: слова клиента и расхождение чисел по номеру строки (с 0) */
  asked?: Record<
    number,
    { name: string; mismatch: { unit: string; asked: string; card: string }[] }
  >;
}

const QUOTE_SEEDS: readonly QuoteSeed[] = [
  {
    n: 115,
    version: 2,
    client: "ООО «Демо-Трейд»",
    request: 104,
    title: "Приводы задвижек",
    total: "125000000.00",
    subtotal: "111607142.86",
    vat: "13392857.14",
    cost: "103000000.00",
    marginPct: "17.6",
    marginAmount: "22000000.00",
    channels: { telegram: true, cabinet: true, email: true },
    lines: [
      ["Привод задвижки ЭП-6", 12, "шт", "8500000.00", 45],
      ["Шефмонтаж и наладка", 1, "усл", "9607142.86", 0],
    ],
  },
  {
    n: 116,
    client: "АО «Демо-Пром»",
    request: 105,
    title: "Профильные скрепления",
    total: "56000000.00",
    subtotal: "50000000.00",
    vat: "6000000.00",
    // РАСЧ-3 (3): маржа сделки после всех расходов чуть ниже порога — 14,96 %, а не «15»
    cost: "42520000.00",
    marginPct: "14.96",
    marginAmount: "7480000.00",
    red: ["visa_services"],
    channels: { telegram: true, cabinet: false, email: true },
    lines: [["Кронштейн монтажный 350 мм", 4000, "шт", "12500.00", 30]],
    asked: {
      0: {
        name: "Кронштейн монтажный, длина 400 мм",
        mismatch: [{ unit: "мм", asked: "400", card: "350" }],
      },
    },
  },
  {
    n: 117,
    client: "ООО «Демо-Сигнал»",
    request: 106,
    title: "Насосные агрегаты",
    total: "89600000.00",
    subtotal: "80000000.00",
    vat: "9600000.00",
    cost: "68000000.00",
    linesBasis: true,
    marginPct: "15.0",
    marginAmount: "12000000.00",
    red: ["due"],
    channels: { telegram: true, cabinet: true, email: false },
    lines: [
      ["Задвижка клиновая DN200", 8, "шт", "6000000.00", 60],
      ["Монтаж насосных агрегатов", 1, "усл", "32000000.00", 20],
    ],
  },
  {
    n: 118,
    client: "ООО «Демо-Кабель»",
    request: 107,
    title: "Кабель СБ",
    total: "42000000.00",
    subtotal: "37500000.00",
    vat: "4500000.00",
    cost: "33000000.00",
    marginPct: "21.4",
    marginAmount: "9000000.00",
    erpDown: true,
    channels: { telegram: true, cabinet: true, email: true },
    lines: [["Кабель сигнально-блокировочный", 6000, "м", "6250.00", 25]],
  },
];

/** Каналы по контакту клиента, как их отдаёт BFF (ERP `channel_availability`, D17G-2): у недоступного — причина. */
/**
 * У сделки нет контакта: получателя нет (`contact_name: null`), окно отправки говорит об этом. Включается сценарием
 * (e2e кладёт номера КП через запятую в `sessionStorage["rt.mock.no-recipient"]` до загрузки страницы).
 */
/** Документы позиций КП-115, видимые клиенту (QUOTE-ITEM-DOCS); у остальных КП документов у позиций нет — блока в окне нет. */
const MAIL_DOCUMENTS: QuoteApprovalCard["mail_documents"] = [
  {
    id: 501,
    title: "Сертификат соответствия",
    kind_name: "Сертификат",
    number: "DEMO-001",
    file_name: "Сертификат_соответствия.pdf",
    size_bytes: 1_258_291,
  },
  {
    id: 502,
    title: "Паспорт изделия",
    kind_name: "Паспорт",
    number: "",
    file_name: "Паспорт_изделия.pdf",
    size_bytes: 524_288,
  },
];

function withoutRecipient(n: number): boolean {
  if (typeof sessionStorage === "undefined") return false;
  return (sessionStorage.getItem("rt.mock.no-recipient") ?? "").split(",").includes(String(n));
}

/** Контакт заявки удалён (архив): получателя нет, главный контакт его не заменяет (`rt.mock.recipient-archived`). */
function recipientArchived(n: number): boolean {
  if (typeof sessionStorage === "undefined") return false;
  return (sessionStorage.getItem("rt.mock.recipient-archived") ?? "")
    .split(",")
    .includes(String(n));
}

function channelsOf(
  flags: QuoteSeed["channels"],
  noRecipient = false,
  archived = false,
): QuoteChannels {
  return {
    contact_name: noRecipient || archived ? null : "Алия Демо",
    from_name: "Демо Менеджеров",
    signature_executor_id: 41,
    language: "ru",
    contact_email: noRecipient || archived ? null : "aliya@demo-trade.example",
    reply_to: ["manager@demo.example"],
    reply_to_company_mailbox: true,
    ...(archived ? { contact_archived: true } : {}),
    // КОНТ-1: компания и контакт, у которого нет e-mail (клиент «Ровно-Сервис» в демо-мире)
    company_id: 1003,
    contact_id: noRecipient || archived ? null : 31,
    ...flags,
    reasons: {
      telegram: flags.telegram ? null : "no_telegram",
      cabinet: flags.cabinet ? null : "no_cabinet",
      email: flags.email ? null : "no_email",
    },
  };
}

const ORDER: readonly QuoteSendChannel[] = ["telegram", "cabinet", "email"];

/**
 * Отчёт об отправке после одобрения (как ERP-11 + BFF): выбранные доступные каналы уходят (почта — «передано почтовому
 * сервису»), кабинет у отправленного КП — «опубликовано», невыбранные — «не выбрано» с «Отправить», если канал доступен, иначе «не отправлено» с причиной.
 */
/** Решение клиента по отправленному КП, пока клиент не ответил (A1 волны 18a). */
export const AWAITING_CLIENT = {
  state: "awaiting",
  decided_at: null,
  reason: null,
  recorded_by_staff: null,
  can_record: true,
  can_withdraw: true,
  erp_quote_id: 501,
} as const satisfies NonNullable<QuoteApprovalCard["client_decision"]>;

export function deliveryAfterApproval(
  channels: QuoteChannels | null,
  chosen: readonly QuoteSendChannel[],
): QuoteDelivery {
  const ok = (c: QuoteSendChannel) => channels === null || channels[c];
  const sent = chosen.some((c) => ok(c));
  const lines = ORDER.map((channel): QuoteDeliveryLine => {
    const reason = channels?.reasons[channel] ?? null;
    if (chosen.includes(channel)) {
      if (!ok(channel)) return { channel, status: "skipped", reason, can_send: false };
      const status = channel === "cabinet" ? "published" : channel === "email" ? "pending" : "sent";
      return { channel, status, reason: null, can_send: false };
    }
    if (channel === "cabinet") {
      if (!sent) {
        return ok(channel)
          ? { channel, status: "not_selected", reason: null, can_send: false }
          : { channel, status: "skipped", reason, can_send: false };
      }
      return ok(channel)
        ? { channel, status: "published", reason: null, can_send: false }
        : { channel, status: "skipped", reason, can_send: false };
    }
    // Not chosen and unavailable: the real reason, not «not chosen» (BFF `_line_status`).
    if (!ok(channel)) return { channel, status: "skipped", reason, can_send: false };
    return { channel, status: "not_selected", reason: null, can_send: true };
  });
  return {
    state: sent ? "sent" : "ready",
    lines,
    error: null,
    can_hand_over: !sent,
    handed_over: null,
  };
}

/** «Отправить» по каналу (ERP `deliver`): Telegram — отправлено, почта — у почтового сервиса; КП — «Отправлено». */
export function deliveryAfterSend(
  delivery: QuoteDelivery,
  channel: QuoteSendChannel,
): QuoteDelivery {
  return {
    state: "sent",
    error: null,
    can_hand_over: false,
    handed_over: null,
    lines: delivery.lines.map((line) => {
      if (line.channel === channel) {
        return {
          channel,
          status: channel === "email" ? "pending" : "sent",
          reason: null,
          can_send: false,
        };
      }
      if (line.channel === "cabinet" && line.status === "not_selected") {
        return { ...line, status: "published" };
      }
      return line;
    }),
  };
}

function quote(seed: QuoteSeed): QuoteApprovalCard {
  const version = seed.version ?? 1;
  const number = `КП-2026/${String(seed.n)}`;
  const requestNumber = `ЗВ-2026-${String(seed.request)}`;
  const red = seed.red ?? [];
  const checklist: QuoteChecklistLine[] = [
    line("visa_goods", true, { by_name: SUPPLY_PERSON.full_name, at: "2026-10-28T07:40:00Z" }),
    red.includes("visa_services")
      ? line("visa_services", false)
      : line("visa_services", true, {
          by_name: ENGINEER_PERSON.full_name,
          at: "2026-10-28T08:10:00Z",
        }),
    line("margin", true, {
      at: "2026-10-28T08:55:00Z",
      value: `${seed.marginPct} % ≥ 15 %`.replace("12.0 % ≥", "12.0 % ≥"),
    }),
    line("due", !red.includes("due"), {
      value: red.includes("due")
        ? "готово 28.10.2026, срок 26.10.2026"
        : "готово 28.10.2026, срок 28.10.2026",
    }),
  ];
  if (red.includes("visa_services")) {
    // Маржа ниже порога у КП без визы — вторая красная строка (визы и маржа блокируют)
    checklist[2] = line("margin", false, { at: "2026-10-28T08:55:00Z", value: "14.96 % < 15 %" });
  }
  const blocked = checklist.some((c) => c.blocking && !c.ok);
  return {
    id: `40000000-0000-4000-8000-${String(seed.n).padStart(12, "0")}`,
    number,
    version,
    superseded_by: null,
    round: version,
    status: "open",
    stage: "QUOTE",
    can_decide: true,
    allowed_decisions: blocked ? ["return", "reject"] : ["approve", "return", "reject"],
    approved_late: false,
    outgoing_number: null,
    created_at: "2026-10-28T08:56:00Z",
    ready_at: "2026-10-28T08:55:00Z",
    due: red.includes("due") ? "2026-10-26" : "2026-10-28",
    client_name: seed.client,
    request: {
      number: requestNumber,
      title: seed.title,
      path: `/erp/requests?request=${encodeURIComponent(requestNumber)}&panel=open&tab=task`,
    },
    letter: {
      number: `ВХ-${String(seed.request)}/26`,
      path: `/eds/inbox/${encodeURIComponent(`ВХ-${String(seed.request)}/26`)}`,
    },
    calculated_by: [
      { name: SUPPLY_PERSON.full_name, zone: "goods" },
      ...(red.includes("visa_services")
        ? []
        : [{ name: ENGINEER_PERSON.full_name, zone: "services" as const }]),
    ],
    snapshot_total: { amount: seed.total, currency: "UZS" },
    totals_mismatch: false,
    lines: seed.erpDown
      ? null
      : seed.lines.map(([name, quantity, unit, price, lead], index) => ({
          position: index + 1,
          name,
          asked_name: seed.asked?.[index]?.name ?? null,
          mismatch: seed.asked?.[index]?.mismatch ?? [],
          // ЕД-4: строка КП мока — позиция каталога мока по порядку строки (у первой — фото)
          item: itemRefOf(String(index + 1), name),
          quantity,
          unit,
          unit_price: price,
          amount: (Math.round(Number(price) * quantity * 100) / 100).toFixed(2),
          lead_time_days: lead,
          optional: false,
        })),
    totals: seed.erpDown
      ? null
      : {
          currency: "UZS",
          subtotal: seed.subtotal,
          vat_rate: "12",
          vat_amount: seed.vat,
          total: seed.total,
        },
    internal: {
      cost: seed.cost,
      margin_amount: seed.marginAmount,
      margin_pct: seed.marginPct,
      margin_basis: seed.linesBasis ? null : "deal",
      min_margin_pct: "15",
      payment_terms: "100% предоплата",
      valid_until: "2026-11-27",
      supplier_price_until: "2026-12-15",
    },
    checklist,
    steps: [step("Директор", "current")],
    channels: channelsOf(seed.channels, withoutRecipient(seed.n), recipientArchived(seed.n)),
    mail_documents: seed.n === 115 ? MAIL_DOCUMENTS : [],
    delivery: null,
    client_comments: [],
    client_decision: null,
    sources: { crm: "ok", erp: seed.erpDown ? "unavailable" : "ok" },
  };
}

function approvedQuote(): QuoteApprovalCard {
  const base = quote({
    n: 113,
    client: "ООО «Демо-Путь»",
    request: 101,
    title: "Насосы",
    total: "33600000.00",
    subtotal: "30000000.00",
    vat: "3600000.00",
    cost: "25500000.00",
    marginPct: "15.0",
    marginAmount: "4500000.00",
    channels: { telegram: true, cabinet: true, email: true },
    lines: [["Насос Н65", 2000, "шт", "15000.00", 14]],
  });
  return {
    ...base,
    status: "approved",
    quote_state: "sent",
    can_decide: false,
    allowed_decisions: [],
    outgoing_number: "ИСХ-027/26",
    // D17G-2: директор выбрал кабинет и почту; письмо не ушло, Telegram не выбирали — менеджер отправит сам
    delivery: {
      state: "sent",
      error: null,
      can_hand_over: false,
      handed_over: null,
      lines: [
        { channel: "telegram", status: "not_selected", reason: null, can_send: true },
        { channel: "cabinet", status: "published", reason: null, can_send: false },
        { channel: "email", status: "failed", reason: "mail_failed", can_send: true },
      ],
    },
    // A1: КП у клиента — ждёт решения; ответил письмом — менеджер записывает «Клиент принял / отклонил»
    client_decision: AWAITING_CLIENT,
    // ДК-1: ссылка клиента в Кабинете — действует, клиент открывал; «Отозвать ссылку» — у того, кто отправляет КП
    client_link: {
      state: "active",
      recipient_hint: "a***@demo-put.example",
      expires_at: "2026-12-27T18:59:59Z",
      first_opened_at: "2026-10-28T06:10:00Z",
      last_opened_at: "2026-10-28T06:15:00Z",
      can_revoke: true,
      new_link_possible: true,
    },
    // КП отправлено клиенту, клиент спросил в кабинете (B-CABFIX-1)
    client_comments: [
      {
        author: "client",
        author_name: "Алия Демо",
        text: "Можно разбить поставку насосов на две партии по 1000 т?",
        created_at: "2026-10-28T06:15:00Z",
      },
    ],
    steps: [
      step("Директор", "approved", {
        decided_by: DIRECTOR_PERSON,
        decided_at: "2026-10-27T10:00:00Z",
      }),
    ],
  };
}

interface MemoSeed {
  n: number;
  kind: "memo" | "application" | "report";
  prefix: string;
  subject: string;
  text: string;
  author: EdsPerson;
  amount?: string;
  due?: string;
  file?: boolean;
  /** Директор уже согласовал, документ ждёт бухгалтера */
  atAccountant?: boolean;
}

const MEMO_SEEDS: readonly MemoSeed[] = [
  {
    n: 14,
    kind: "memo",
    prefix: "СЗ",
    subject: "Оплата аренды склада за ноябрь",
    text: "Прошу согласовать оплату аренды склада за ноябрь.\nСчёт арендодателя приложен, реквизиты не менялись.",
    author: MANAGER_PERSON,
    amount: "8500000.00",
    due: companyDayIn(7),
    file: true,
  },
  {
    n: 3,
    kind: "application",
    prefix: "ЗЯ",
    subject: "Заявление на ежегодный отпуск",
    text: "Прошу предоставить ежегодный отпуск с 10 по 24 ноября.",
    author: SUPPLY_PERSON,
  },
  {
    n: 9,
    kind: "report",
    prefix: "ОТ",
    subject: "Отчёт по остаткам склада за октябрь",
    text: "Остатки на 28 октября сверены с учётом. Расхождений нет, неликвид — 3 позиции.",
    author: SUPPLY_PERSON,
  },
  {
    n: 31,
    kind: "memo",
    prefix: "СЗ",
    subject: "Закупка кофе для офиса",
    text: "Прошу согласовать закупку кофе и расходников для офиса на квартал.",
    author: OFFICE_PERSON,
    amount: "1800000.00",
    due: "2026-11-05",
  },
  {
    n: 15,
    kind: "memo",
    prefix: "СЗ",
    subject: "Оплата командировочных расходов",
    text: "Прошу оплатить командировочные расходы по приложенному авансовому отчёту.",
    author: SUPPLY_PERSON,
    amount: "4200000.00",
    due: "2026-11-03",
    file: true,
    atAccountant: true,
  },
];

function memo(seed: MemoSeed): MemoApprovalCard {
  const number = `${seed.prefix}-2026/${String(seed.n).padStart(3, "0")}`;
  const idTail = String(seed.n).padStart(12, "0");
  return {
    id: `60000000-0000-4000-8000-${idTail}`,
    approval_id: `50000000-0000-4000-8000-${idTail}`,
    number,
    kind: seed.kind,
    subject: seed.subject,
    text: seed.text,
    document_status: seed.atAccountant ? "to_accountant" : "on_approval",
    status: "open",
    round: 1,
    author: seed.author,
    addressee: null,
    amount: seed.amount ? { amount: seed.amount, currency: "UZS" } : null,
    due_date: seed.due ?? null,
    files: seed.file
      ? [
          {
            id: "70000000-0000-4000-8000-000000000001",
            name: "счёт-аренда.pdf",
            content_type: "application/pdf",
            size: 40_960,
          },
        ]
      : [],
    deal: null,
    accountant_step: seed.atAccountant ?? false,
    steps: seed.atAccountant
      ? [
          step("Директор", "approved", {
            decided_by: DIRECTOR_PERSON,
            decided_at: "2026-10-27T12:00:00Z",
          }),
          step("Бухгалтер", "current"),
        ]
      : seed.amount
        ? [step("Директор", "current"), step("Бухгалтер", "pending")]
        : [step("Директор", "current")],
    decisions: [],
    can_decide: true,
    allowed_decisions: ["approve", "return", "reject"],
    created_at: "2026-10-27T10:00:00Z",
    updated_at: "2026-10-27T10:00:00Z",
  };
}

/**
 * Версия 1 КП-2026/115, которую директор вернул на доработку: после повторного «Расчёт готов» её заменила версия 2
 * (D26G-2). В истории — «Заменена версией 2»; состав ERP уже другой версии — строк нет, остаётся снимок.
 */
function supersededQuote(): QuoteApprovalCard {
  const seed = QUOTE_SEEDS[0];
  if (!seed) throw new Error("нет КП-2026/115");
  const base = quote({ ...seed, version: 1 });
  return {
    ...base,
    id: "40000000-0000-4000-8000-000000001150",
    superseded_by: 2,
    status: "returned",
    can_decide: false,
    allowed_decisions: [],
    created_at: "2026-10-27T15:00:00Z",
    ready_at: "2026-10-27T14:55:00Z",
    lines: null,
    totals: null,
    steps: [
      step("Директор", "returned", {
        decided_by: DIRECTOR_PERSON,
        decided_at: "2026-10-28T06:30:00Z",
        comment: "Пересчитать цену привода: у партнёра новая цена",
      }),
    ],
  };
}

/** КЛИЕНТ-ЗА-1: одобренное КП клиента без почты, Telegram и кабинета — «Передано клиенту» первым способом. */
function noChannelQuote(): QuoteApprovalCard {
  const base = quote({
    n: 119,
    client: "ООО «Демо-Склад»",
    request: 108,
    title: "Задвижки стальные",
    total: "28000000.00",
    subtotal: "25000000.00",
    vat: "3000000.00",
    cost: "21000000.00",
    marginPct: "16.0",
    marginAmount: "4000000.00",
    channels: { telegram: false, cabinet: false, email: false },
    lines: [["Задвижка стальная Ш1", 5000, "шт", "5000.00", 30]],
  });
  return {
    ...base,
    status: "approved",
    can_decide: false,
    allowed_decisions: [],
    outgoing_number: "ИСХ-028/26",
    delivery: deliveryAfterApproval(base.channels, []),
    steps: [
      step("Директор", "approved", {
        decided_by: DIRECTOR_PERSON,
        decided_at: "2026-10-27T10:00:00Z",
      }),
    ],
  };
}

/** REVISE-BEFORE-SEND: одобрено директором, клиенту не уходило — менеджер может «Исправить» (версия +1 без отзыва). */
function readyUnsentQuote(): QuoteApprovalCard {
  const base = quote({
    n: 122,
    client: "ГУП «Вымышленная дорога»",
    request: 103,
    title: "Обследование насосного хозяйства",
    total: "28000000.00",
    subtotal: "25000000.00",
    vat: "3000000.00",
    cost: "21000000.00",
    marginPct: "16.0",
    marginAmount: "4000000.00",
    channels: { telegram: true, cabinet: true, email: true },
    lines: [["Обследование насосов", 10, "шт", "2500000.00", 30]],
  });
  return {
    ...base,
    status: "approved",
    can_decide: false,
    allowed_decisions: [],
    outgoing_number: "ИСХ-029/26",
    delivery: deliveryAfterApproval(base.channels, []),
    can_revise_before_send: true,
    erp_quote_id: 502,
    steps: [
      step("Директор", "approved", {
        decided_by: DIRECTOR_PERSON,
        decided_at: "2026-10-27T10:00:00Z",
      }),
    ],
  };
}

function seedQuotes(): QuoteApprovalCard[] {
  return [
    ...QUOTE_SEEDS.map(quote),
    approvedQuote(),
    noChannelQuote(),
    supersededQuote(),
    readyUnsentQuote(),
  ];
}
function seedMemos(): MemoApprovalCard[] {
  return MEMO_SEEDS.map(memo);
}

let quotes = seedQuotes();
let memos = seedMemos();

export const readQuotes = (): QuoteApprovalCard[] => quotes;
export const writeQuotes = (next: QuoteApprovalCard[]): void => {
  quotes = next;
};
export const readMemos = (): MemoApprovalCard[] => memos;
export const writeMemos = (next: MemoApprovalCard[]): void => {
  memos = next;
};
export function resetApprovals(): void {
  quotes = seedQuotes();
  memos = seedMemos();
}

export function findQuote(ref: string): QuoteApprovalCard | undefined {
  return quotes.find((q) => q.id === ref || q.number === ref);
}
/**
 * REQ-CONTACT: контакт заявки сменён — КП этой заявки получают получателя заново (как `channels` из ERP после смены):
 * признак «удалён» снимается, контакт — выбранный человек.
 */
export function setRequestContact(requestNumber: string, name: string, contactId: number): void {
  for (const card of quotes) {
    if (card.request?.number !== requestNumber || !card.channels) continue;
    card.channels = {
      ...card.channels,
      contact_archived: false,
      contact_name: name,
      contact_id: contactId,
    };
  }
}
export function findMemo(ref: string): MemoApprovalCard | undefined {
  return memos.find((m) => m.id === ref || m.number === ref);
}
