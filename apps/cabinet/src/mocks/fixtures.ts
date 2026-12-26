import type { Schemas } from "@/api/portal";

/**
 * Фикстуры мока портального API — единственный модуль с данными (M2-CAB-01, расширен в M2-CAB-02).
 * Каждая запись типизирована схемой `erp-portal.yaml`: поле, которого нет в контракте, не скомпилируется.
 *
 * Одна компания-клиент и её сделки на «сегодня» 2026-10-14 (Asia/Tashkent):
 * - 42 — товары: запрос → КП v1 отклонено, КП v2 ждёт решения (код акцепта запрашивается, мок выдаёт `MOCK_ACCEPT_CODE`);
 * - 57 — услуга по этапам: КП просмотрено, ждёт решения;
 * - 48 — КП принято, договор ждёт подписи клиента, счёт в долларах, позиция комплектуется;
 * - 29 — договор подписан исполнителем (ждёт клиента), счёт просрочен, поставка в пути, акт возвращён;
 * - 35 — закрытая сделка: договор подписан, счёт частично оплачен, акт ждёт приёмки, одна поставка доставлена
 *   (её можно принять или оспорить), одна принята, одна оспорена;
 * - 33 — КП истекло.
 * Сценарии ошибок: неверный или не запрошенный код акцепта → 409, документ 905 сначала отвечает 202 (PDF готовится),
 * документ 909 всегда 202; сессия `empty` — компания без единого объекта (пустые состояния).
 */

/** Код акцепта КП в моке: его выдаёт мок `POST /quotes/{id}/request-code` (в ERP код уходит контакту в Telegram или на e-mail). */
export const MOCK_ACCEPT_CODE = "246810";
/** Документ, PDF которого «готовится» на первом запросе (202 + Retry-After), потом отдаётся. */
export const DOC_PREPARING_ONCE = 905;
/** Документ, PDF которого «готовится» всегда — исчерпание попыток. */
export const DOC_ALWAYS_PREPARING = 909;

/** Сделки глазами клиента: номер и название вместо внутреннего id (Q-16). */
export const deals: Record<number, Schemas["DealRef"]> = {
  29: {
    id: 29,
    number: "ПР-2026-029",
    stage: "project",
    title: "Насос, задвижки и манометры",
  },
  33: {
    id: 33,
    number: "ПР-2026-033",
    stage: "project",
    title: "Кабель ВВГнг для цеха",
  },
  35: {
    id: 35,
    number: "ПР-2026-035",
    stage: "project",
    title: "Редукторы и муфты",
  },
  36: {
    id: 36,
    number: "ПР-2026-036",
    stage: "project",
    title: "Фильтры гидравлические",
  },
  42: {
    id: 42,
    number: "ЗВ-2026-042",
    stage: "request",
    title: "Подшипники и ремни",
  },
  48: {
    id: 48,
    number: "ПР-2026-048",
    stage: "project",
    title: "Электродвигатели и преобразователь",
  },
  57: {
    id: 57,
    number: "ПР-2026-057",
    stage: "project",
    title: "Насосная станция в Чирчике (вторая очередь, условия из настроек): насосы центробежные 4 шт, задвижки клиновые DN100 8 шт, затворы поворотные 6 шт, манометры 12 шт, доставка до площадки заказчика и шефмонтаж", // длинная тема проекта: сумма и срок строки на главной не обрезаются (CAB-HOME-2)
  },
  58: {
    id: 58,
    number: "ЗВ-2026-058",
    stage: "request",
    title: "Фильтры воздушные",
  },
};

/** Сделка записи по контракту 0.3.0: только `deal {id, number, title}`, отдельного внутреннего id сделки в записи нет. */
export function dealOf(id: number): { deal: Schemas["DealRef"] } {
  return { deal: deals[id] };
}

/** Деньги суммой в копейках → строка контракта (`"123.45"`). */
function fromCents(cents: bigint, currency: string): Schemas["Money"] {
  const abs = cents < 0n ? -cents : cents;
  const amount = `${cents < 0n ? "-" : ""}${abs / 100n}.${String(abs % 100n).padStart(2, "0")}`;
  return { amount, currency };
}

/** Ставка НДС моков — 12 % (Узбекистан). */
const VAT_PERCENT = 12n;

/**
 * Итоги КП по 0.3.0: строки без НДС, `subtotal` — их сумма, `vat` — 12 % с округлением до копейки,
 * `total = subtotal + vat` (как в PDF КП).
 */
export function quoteTotals(
  subtotal: string,
  currency: string,
): Pick<Schemas["Quote"], "subtotal" | "vat" | "total"> {
  const [whole, frac = ""] = subtotal.split(".");
  const cents = BigInt(whole) * 100n + BigInt(frac.padEnd(2, "0").slice(0, 2));
  const vat = (cents * VAT_PERCENT + 50n) / 100n;
  return {
    subtotal: fromCents(cents, currency),
    vat: fromCents(vat, currency),
    total: fromCents(cents + vat, currency),
  };
}

export const company: Schemas["Company"] = {
  id: 7,
  name: "ООО «Тошкент Логистик»",
  inn: "305123456",
  registration_number: null,
  country: { code: "UZ", name: "Узбекистан" },
  legal_address: "г. Ташкент, Мирзо-Улугбекский р-н, ул. Буюк Ипак Йули, 12",
  bank_details: 'Расчётный счёт: 2020 8000 9001 2345 6001, Банк: АКБ «Узпромстройбанк», МФО: 00440',
  bank_accounts: [
    {
      id: 1,
      bank_country: 'UZ',
      currency: 'UZS',
      holder_name: '',
      holder_name_latin: '',
      account: '20208000900123456001',
      mfo: '00440',
      swift: '',
      bank_name: 'АКБ «Узпромстройбанк»',
      bank_address: '',
      intermediary_swift: '',
      intermediary_account: '',
      is_default: true,
    },
  ],
  language: "ru",
  relationship_status: "active",
  relationships: [
    {
      role: "client",
      kind: null,
      status: "active",
      contract_number: null,
      contract_date: null,
      activated_at: null,
      suspended_at: null,
    },
  ],
};

/** Основной контакт с правом действовать (`can_act=true`). */
export const contactActor: Schemas["TeamMember"] = {
  id: 101,
  name: "Алишер Каримов",
  email: "a.karimov@toshlog.example",
  phone: "+998901234567",
  has_telegram: true,
  language: "ru",
  preferred_channel: "both",
  can_act: true,
  is_admin: true,
  is_primary: true,
  invited_at: "2026-09-01T09:00:00+05:00",
  last_login_at: "2026-10-13T18:20:00+05:00",
};

/** Коллега только с просмотром (`can_act=false`): действия скрыты, API всё равно ответит 403. */
export const contactViewer: Schemas["TeamMember"] = {
  id: 102,
  name: "Dilnoza Yusupova",
  email: "d.yusupova@toshlog.example",
  phone: null,
  has_telegram: false,
  language: "uz",
  preferred_channel: "email",
  can_act: false,
  is_admin: false,
  is_primary: false,
  invited_at: "2026-10-02T11:30:00+05:00",
  last_login_at: null,
};

const contactAccountant: Schemas["TeamMember"] = {
  id: 103,
  name: "Нигора Рахимова",
  email: "buh@toshlog.example",
  phone: "+998935550011",
  has_telegram: true,
  language: "ru",
  preferred_channel: "telegram",
  can_act: true,
  is_admin: false,
  is_primary: false,
  invited_at: "2026-09-03T10:00:00+05:00",
  last_login_at: "2026-10-10T09:12:00+05:00",
};

export const team: Schemas["TeamMember"][] = [
  contactActor,
  contactViewer,
  contactAccountant,
];

export const sessions: Schemas["PortalSessionItem"][] = [
  {
    id: 1,
    auth_method: "magic_link",
    ip_address: "198.51.100.1",
    user_agent: "Chrome 128 / macOS",
    is_current: true,
    created_at: "2026-10-14T10:00:00+05:00",
    last_used_at: "2026-10-14T15:30:00+05:00",
  },
  {
    id: 2,
    auth_method: "magic_link",
    ip_address: "203.0.113.42",
    user_agent: "Safari / iPhone",
    is_current: false,
    created_at: "2026-10-12T08:00:00+05:00",
    last_used_at: "2026-10-13T19:00:00+05:00",
  },
];

export const requests: Schemas["ClientRequest"][] = [
  {
    id: 503,
    number: "ЗВ-2026-061",
    status: "new",
    summary: "Перчатки нитриловые, размер L — 50 упаковок",
    source: "cabinet",
    deal: null,
    created_at: "2026-10-13T12:05:00+05:00",
  },
  {
    id: 502,
    number: "ЗВ-2026-057",
    status: "quoted",
    summary: "Монтаж и пусконаладка насосной станции на складе в Чирчике",
    source: "cabinet",
    ...dealOf(57),
    created_at: "2026-10-10T16:40:00+05:00",
  },
  {
    id: 501,
    number: "ЗВ-2026-042",
    status: "quoted",
    summary: "Подшипники 6205-2RS — 200 шт., ремни приводные SPZ 1250 — 40 шт.",
    source: "crm",
    manager_name: "Дилноза Каримова",
    ...dealOf(42),
    created_at: "2026-09-28T10:15:00+05:00",
  },
  {
    id: 505,
    number: "ЗВ-2026-048",
    status: "quoted",
    summary:
      "Электродвигатель АИР 100L4 — 2 шт., частотный преобразователь 4 кВт",
    source: "erp",
    ...dealOf(48),
    created_at: "2026-09-15T09:30:00+05:00",
  },
  {
    id: 504,
    number: "ЗВ-2026-035",
    status: "in_progress",
    outcome: null,
    summary: "Редукторы червячные NMRV 063 — 6 шт., муфты упругие — 12 шт.",
    source: "crm",
    ...dealOf(35),
    created_at: "2026-08-05T14:00:00+05:00",
  },
  // Выполненный проект (СЦ-8): акт принят, все счета оплачены — ERP отдаёт closed/won только по этому факту.
  {
    id: 506,
    number: "ЗВ-2026-036",
    status: "closed",
    outcome: "won",
    summary: "Фильтры гидравлические HF-40 — 8 шт.",
    source: "crm",
    ...dealOf(36),
    created_at: "2026-07-20T10:00:00+05:00",
  },
  // КП ушло директору на утверждение, клиенту ещё нет: списка «Предложения» нет, слово — «В работе» (КАБ-1). Правило то же,
  // что у ERP: «Есть предложение» — только когда у заявки есть КП, которое клиент может открыть (оно у заявок 501 и 502).
  {
    id: 508,
    number: "ЗВ-2026-058",
    status: "in_progress",
    summary: "Фильтры воздушные для вентиляции цеха — 24 шт.",
    source: "crm",
    manager_name: "Дилноза Каримова",
    ...dealOf(58),
    created_at: "2026-10-12T09:20:00+05:00",
  },
];

/** Plan 0.5: payment and delivery terms the client sees on the quote. */
const NO_TERMS: Pick<
  Schemas["Quote"],
  "payment_terms" | "delivery_days" | "delivery_note"
> = {
  payment_terms: null,
  delivery_days: null,
  delivery_note: null,
};

const quote42: Schemas["Quote"] = {
  id: 301,
  ...dealOf(42),
  number: "KP-2026-0042",
  version: 2,
  status: "sent",
  ...quoteTotals("48600000.00", "UZS"),
  valid_until: "2026-10-25",
  sent_at: "2026-10-08T14:00:00+05:00",
  public_url: "https://cabinet.example.com/q/kp-2026-0042-v2",
  pdf_document_id: 901,
  rejected_reason: null,
  ...{
    payment_terms: "50% предоплата, 50% по поставке",
    delivery_days: 45,
    delivery_note: "после предоплаты",
  },
  comments: [],
  lines: [
    { line_no: 1, kind: "section", title: "Товары" },
    {
      line_no: 2,
      kind: "item",
      title: "Подшипник 6205-2RS",
      description: "Шариковый радиальный, закрытый с двух сторон",
      // ЕД-4: позиция каталога строки — миниатюра по `photo`, наш артикул
      item: { id: 1001, name: "Подшипник 6205-2RS", sku: "RT-01001", kind: "goods", photo: 1 },
      quantity: "200",
      unit: "шт",
      unit_price: { amount: "165000.00", currency: "UZS" },
      total: { amount: "33000000.00", currency: "UZS" },
      promised_date: "2026-11-05",
    },
    {
      line_no: 3,
      kind: "item",
      title: "Ремень приводной SPZ 1250",
      item: { id: 1002, name: "Ремень приводной SPZ 1250", sku: "RT-01002", kind: "goods", photo: 1 },
      quantity: "40",
      unit: "шт",
      unit_price: { amount: "390000.00", currency: "UZS" },
      total: { amount: "15600000.00", currency: "UZS" },
      promised_date: "2026-11-12",
    },
    {
      line_no: 4,
      kind: "note",
      title: "Доставка до склада клиента в Ташкенте включена",
    },
  ],
};

const quote42v1: Schemas["Quote"] = {
  ...quote42,
  id: 300,
  version: 1,
  status: "rejected",
  ...quoteTotals("45714285.71", "UZS"),
  valid_until: "2026-10-08",
  sent_at: "2026-10-01T11:00:00+05:00",
  public_url: "https://cabinet.example.com/q/kp-2026-0042-v1",
  pdf_document_id: null,
  rejected_reason: "Срок поставки ремней не устраивает",
  ...NO_TERMS,
  comments: [
    {
      id: 1,
      author: "client",
      author_name: "Азиз Каримов",
      text: "Можно ли поставить ремни за 30 дней, а не за 45?",
      created_at: "2026-10-02T10:15:00+05:00",
    },
    {
      id: 2,
      author: "manager",
      author_name: "Дилноза Юсупова",
      text: "Быстрее 45 дней поставщик не отгружает — подготовим версию с другим производителем.",
      created_at: "2026-10-02T15:40:00+05:00",
    },
  ],
};

const quote57: Schemas["Quote"] = {
  id: 310,
  ...dealOf(57),
  number: "KP-2026-0057",
  version: 1,
  status: "viewed",
  ...quoteTotals("18750000.50", "UZS"),
  valid_until: "2026-10-31",
  sent_at: "2026-10-12T10:30:00+05:00",
  public_url: "https://cabinet.example.com/q/kp-2026-0057-v1",
  pdf_document_id: null,
  rejected_reason: null,
  ...{
    payment_terms: "100% предоплата",
    delivery_days: 30,
    delivery_note: null,
  },
  comments: [],
  lines: [
    { line_no: 1, kind: "section", title: "Работы" },
    {
      line_no: 2,
      kind: "stage",
      title: "Этап 1. Обследование площадки и проект",
      description: "Выезд инженера, схема подключения",
      unit_price: null,
      total: { amount: "4250000.50", currency: "UZS" },
      promised_date: "2026-10-24",
    },
    {
      line_no: 3,
      kind: "stage",
      title: "Этап 2. Монтаж оборудования",
      total: { amount: "9500000.00", currency: "UZS" },
      promised_date: "2026-11-14",
    },
    {
      line_no: 4,
      kind: "stage",
      title: "Этап 3. Пусконаладка и обучение персонала",
      quantity: "16",
      unit: "ч",
      unit_price: { amount: "312500.00", currency: "UZS" },
      total: { amount: "5000000.00", currency: "UZS" },
      promised_date: "2026-11-21",
    },
    {
      line_no: 5,
      kind: "note",
      title: "Оплата по этапам: 30 % аванс, остаток — по актам этапов",
    },
  ],
};

const quote48: Schemas["Quote"] = {
  id: 320,
  ...dealOf(48),
  number: "KP-2026-0048",
  version: 1,
  status: "accepted",
  ...quoteTotals("12500.00", "USD"),
  valid_until: "2026-10-01",
  sent_at: "2026-09-20T15:00:00+05:00",
  public_url: "https://cabinet.example.com/q/kp-2026-0048-v1",
  pdf_document_id: null,
  rejected_reason: null,
  ...NO_TERMS,
  comments: [],
  lines: [
    {
      line_no: 1,
      kind: "item",
      title: "Электродвигатель АИР 100L4",
      quantity: "2",
      unit: "шт",
      unit_price: { amount: "4100.00", currency: "USD" },
      total: { amount: "8200.00", currency: "USD" },
      promised_date: "2026-11-01",
    },
    {
      line_no: 2,
      kind: "item",
      title: "Преобразователь частоты 4 кВт",
      quantity: "1",
      unit: "шт",
      unit_price: { amount: "4300.00", currency: "USD" },
      total: { amount: "4300.00", currency: "USD" },
      promised_date: "2026-11-01",
    },
  ],
};

const quote33: Schemas["Quote"] = {
  id: 330,
  ...dealOf(33),
  number: "KP-2026-0033",
  version: 1,
  status: "expired",
  ...quoteTotals("7300000.00", "UZS"),
  valid_until: "2026-09-10",
  sent_at: "2026-08-27T12:00:00+05:00",
  public_url: "https://cabinet.example.com/q/kp-2026-0033-v1",
  pdf_document_id: null,
  rejected_reason: null,
  ...NO_TERMS,
  comments: [],
  lines: [
    {
      line_no: 1,
      kind: "item",
      title: "Кабель ВВГнг 3×2,5",
      quantity: "500",
      unit: "м",
      unit_price: { amount: "14600.00", currency: "UZS" },
      total: { amount: "7300000.00", currency: "UZS" },
      promised_date: null,
    },
  ],
};

/**
 * Версии КП после «Отозвать и исправить» (набор `versions`): проект 48 — версия 1 отозвана и заменена версией 2; проект 57 —
 * версия 1 отозвана, новой ещё нет. У строк новой версии срок — `lead_time_days` (как в PDF), обозначение — в описании.
 */
const quote60v1: Schemas["Quote"] = {
  ...quote42v1,
  id: 340,
  number: "KP-2026-0060",
  status: "superseded",
  replaced_by: { id: 341, version: 2 },
  previous_version: null,
  rejected_reason: null,
  sent_at: "2026-12-10T11:00:00+05:00",
  valid_until: "2026-12-24",
  public_url: "https://cabinet.example.com/q/kp-2026-0060-v1",
  comments: [],
};

const quote60v2: Schemas["Quote"] = {
  ...quote42,
  id: 341,
  number: "KP-2026-0060",
  version: 2,
  status: "sent",
  replaced_by: null,
  previous_version: { id: 340, version: 1 },
  sent_at: "2026-12-16T12:00:00+05:00",
  valid_until: "2027-01-15",
  public_url: "https://cabinet.example.com/q/kp-2026-0060-v2",
  delivery_days: 12,
  delivery_note: null,
  comments: [],
  lines: quote42.lines.map((line) =>
    line.kind === "item"
      ? {
          ...line,
          description: line.line_no === 2 ? "6205-2RS" : "SPZ-1250",
          promised_date: null,
          lead_time_days: 12,
        }
      : line,
  ),
};

const quote61v1: Schemas["Quote"] = {
  ...quote42v1,
  id: 342,
  number: "KP-2026-0061",
  status: "withdrawn",
  replaced_by: null,
  previous_version: null,
  rejected_reason: null,
  sent_at: "2026-12-15T10:00:00+05:00",
  valid_until: "2026-12-29",
  public_url: "https://cabinet.example.com/q/kp-2026-0061-v1",
  comments: [],
};

export const quoteVersions: Schemas["Quote"][] = [quote60v2, quote60v1, quote61v1];

export const quotes: Schemas["Quote"][] = [
  quote42,
  quote57,
  quote42v1,
  quote48,
  quote33,
];

export const contracts: Schemas["Contract"][] = [
  {
    id: 402,
    ...dealOf(48),
    number: "D-2026-0048",
    status: "sent",
    signed_by_client_at: null,
    signed_by_company_at: null,
    document_id: 905,
    can_download_docx: true,
    awaits_client_acceptance: true,
  },
  {
    id: 403,
    ...dealOf(29),
    number: "D-2026-0029",
    status: "signed_by_company",
    signed_by_client_at: null,
    signed_by_company_at: "2026-10-09T17:10:00+05:00",
    document_id: null,
    awaits_client_acceptance: true,
  },
  {
    id: 401,
    ...dealOf(35),
    number: "D-2026-0035",
    status: "signed",
    signed_by_client_at: "2026-08-20T10:00:00+05:00",
    signed_by_company_at: "2026-08-20T15:30:00+05:00",
    document_id: 902,
    term: {
      state: "renews",
      valid_from: "2026-08-20",
      valid_until: "2026-12-31",
      last_notice_date: "2026-12-01",
      declined_by: null,
      can_decline: true,
      can_restore: false,
    },
  },
];

export const invoices: Schemas["Invoice"][] = [
  {
    id: 603,
    ...dealOf(29),
    number: "S-2026-0124",
    status: "issued",
    total: { amount: "9800000.00", currency: "UZS" },
    paid: { amount: "0.00", currency: "UZS" },
    due_date: "2026-10-07",
    document_id: null,
    proofs: [],
  },
  {
    id: 604,
    ...dealOf(48),
    number: "S-2026-0130",
    status: "issued",
    total: { amount: "12500.00", currency: "USD" },
    paid: { amount: "0.00", currency: "USD" },
    due_date: "2026-10-28",
    document_id: null,
    proofs: [
      {
        id: 51,
        status: "pending",
        source: "cabinet",
        file_name: "platezhka-0130.pdf",
        submitted_at: "2026-10-13T17:20:00+05:00",
        paid_on: "2026-10-13",
        amount: { amount: "12500.00", currency: "USD" },
        comment: null,
        confirmed_at: null,
        reject_reason: null,
      },
    ],
  },
  {
    id: 601,
    ...dealOf(35),
    number: "S-2026-0118",
    status: "partially_paid",
    total: { amount: "27500000.00", currency: "UZS" },
    paid: { amount: "13750000.00", currency: "UZS" },
    due_date: "2026-10-30",
    document_id: 903,
    proofs: [
      {
        id: 50,
        status: "confirmed",
        source: "cabinet",
        file_name: "platezhka-0118-1.pdf",
        submitted_at: "2026-10-05T11:00:00+05:00",
        paid_on: "2026-10-05",
        amount: { amount: "13750000.00", currency: "UZS" },
        comment: "Первая половина по договору",
        confirmed_at: "2026-10-06T10:30:00+05:00",
        reject_reason: null,
      },
    ],
  },
  {
    id: 602,
    ...dealOf(35),
    number: "S-2026-0101",
    status: "paid",
    total: { amount: "5400000.00", currency: "UZS" },
    paid: { amount: "5400000.00", currency: "UZS" },
    due_date: "2026-09-15",
    document_id: null,
    proofs: [],
  },
  {
    id: 605,
    ...dealOf(36),
    number: "S-2026-0094",
    status: "paid",
    total: { amount: "9600000.00", currency: "UZS" },
    paid: { amount: "9600000.00", currency: "UZS" },
    due_date: "2026-08-25",
    document_id: null,
    proofs: [],
  },
  {
    id: 606,
    ...dealOf(36),
    number: "S-2026-0088",
    status: "cancelled",
    total: { amount: "6700000.00", currency: "UZS" },
    paid: { amount: "0.00", currency: "UZS" },
    due_date: "2026-12-15",
    document_id: null,
    proofs: [],
  },
];

export const acts: Schemas["Act"][] = [
  {
    id: 701,
    ...dealOf(35),
    number: "A-2026-0090",
    status: "issued",
    issued_at: "2026-10-11T09:00:00+05:00",
    returned_reason: null,
    document_id: 904,
  },
  {
    id: 703,
    ...dealOf(29),
    number: "A-2026-0084",
    status: "returned",
    issued_at: "2026-10-03T16:00:00+05:00",
    returned_reason: "В акте не указан серийный номер редуктора",
    document_id: null,
  },
  {
    id: 702,
    ...dealOf(29),
    number: "A-2026-0071",
    status: "accepted",
    issued_at: "2026-09-18T12:00:00+05:00",
    returned_reason: null,
    document_id: null,
  },
  {
    id: 704,
    ...dealOf(36),
    number: "A-2026-0066",
    status: "accepted",
    issued_at: "2026-09-02T12:00:00+05:00",
    returned_reason: null,
    document_id: null,
  },
];

export const deliveries: Schemas["DeliveryLine"][] = [
  {
    id: 101,
    ...dealOf(29),
    line_no: 1,
    title: "Насос центробежный CM 50-200",
    item: { id: 1004, name: "Насос центробежный CM 50-200", sku: "RT-01004", kind: "goods", photo: null },
    quantity: "2",
    unit: "шт",
    status: "assembling",
    eta: "2026-10-24",
    tracking: null,
    shipped_at: null,
  },
  {
    id: 102,
    ...dealOf(29),
    line_no: 2,
    title: "Задвижка 30с41нж Ду100",
    quantity: "4",
    unit: "шт",
    status: "ready_to_ship",
    eta: "2026-10-16",
    tracking: "UZP-77816001, UZP-77816002",
    shipped_at: null,
    shipped_quantity: "3",
    shipments: [
      { shipped_at: "2026-10-09T10:30:00+05:00", quantity: "1", tracking: "UZP-77816001", carrier: "Демо Карго" },
      { shipped_at: "2026-10-11T16:00:00+05:00", quantity: "2", tracking: "UZP-77816002", carrier: "Демо Экспресс" },
    ],
  },
  {
    id: 103,
    ...dealOf(29),
    line_no: 3,
    title: "Манометр ДМ 02-100",
    quantity: "10",
    unit: "шт",
    status: "shipped",
    eta: "2026-10-15",
    tracking: "UZP-77815230",
    shipped_at: "2026-10-12T11:00:00+05:00",
  },
  {
    id: 104,
    ...dealOf(48),
    line_no: 1,
    title: "Электродвигатель АИР 100L4",
    quantity: "2",
    unit: "шт",
    status: "assembling",
    eta: null,
    tracking: null,
    shipped_at: null,
  },
  {
    id: 105,
    ...dealOf(35),
    line_no: 1,
    title: "Редуктор червячный NMRV 063",
    item: { id: 1005, name: "Редуктор червячный NMRV 063", sku: "RT-01005", kind: "goods", photo: 1 },
    quantity: "6",
    unit: "шт",
    status: "delivered",
    eta: "2026-09-25",
    tracking: "UZP-77812044",
    shipped_at: "2026-09-21T08:00:00+05:00",
  },
  {
    id: 106,
    ...dealOf(35),
    line_no: 2,
    title: "Муфта упругая МУВП-3",
    quantity: "12",
    unit: "шт",
    status: "in_transit",
    eta: "2026-10-20",
    tracking: null,
    shipped_at: null,
  },
  {
    id: 107,
    ...dealOf(35),
    line_no: 3,
    title: "Втулка резиновая для МУВП-3",
    quantity: "24",
    unit: "шт",
    status: "accepted",
    eta: "2026-09-25",
    tracking: "UZP-77812044",
    shipped_at: "2026-09-21T08:00:00+05:00",
    accepted_at: "2026-09-27T10:15:00+05:00",
    remark: null,
  },
  {
    id: 108,
    ...dealOf(35),
    line_no: 4,
    title: "Масло редукторное ТАД-17и, 20 л",
    quantity: "3",
    unit: "шт",
    status: "disputed",
    eta: "2026-09-25",
    tracking: "UZP-77812044",
    shipped_at: "2026-09-21T08:00:00+05:00",
    accepted_at: "2026-09-27T10:20:00+05:00",
    remark: "У двух канистр нарушена пломба",
  },
  {
    id: 109,
    ...dealOf(36),
    line_no: 1,
    title: "Фильтр гидравлический HF-40",
    quantity: "8",
    unit: "шт",
    status: "delivered",
    eta: "2026-08-30",
    tracking: "UZP-66120931",
    shipped_at: "2026-08-27T08:00:00+05:00",
  },
];

/** Письма компании (ADR-0026): наше исходящее с ответом, входящее с ответом, входящее без ответа. */
export const letters: Schemas["Letter"][] = [
  {
    id: 3,
    direction: "out",
    state: "sent",
    number: "OUT-031/26",
    subject: "Ответ на письмо о графике поставки",
    date: "2026-11-12",
    ...dealOf(48),
    reply_number: "IN-104/26",
    has_file: true,
  },
  {
    id: 2,
    direction: "in",
    state: "answered",
    number: "IN-104/26",
    subject: "О переносе графика поставки",
    date: "2026-11-10",
    ...dealOf(48),
    reply_number: "OUT-031/26",
    has_file: false,
  },
  {
    id: 1,
    direction: "in",
    state: "registered",
    number: "IN-117/26",
    subject: "Запрос акта сверки за III квартал",
    date: "2026-11-14",
    deal: null,
    reply_number: null,
    has_file: false,
  },
];

export const documents: Schemas["Document"][] = [
  {
    id: 905,
    ...dealOf(48),
    kind: "contract",
    number: "D-2026-0048",
    date: "2026-10-02",
    title: "Договор поставки № D-2026-0048",
    file_name: "D-2026-0048.pdf",
    size_bytes: 398336,
  },
  {
    id: 904,
    ...dealOf(35),
    kind: "act",
    number: "A-2026-0090",
    date: "2026-10-11",
    title: "Акт № A-2026-0090",
    file_name: "A-2026-0090.pdf",
    size_bytes: 88064,
  },
  {
    id: 901,
    ...dealOf(42),
    kind: "quote",
    number: "KP-2026-0042",
    date: "2026-10-08",
    title: "КП № KP-2026-0042, версия 2",
    file_name: "KP-2026-0042-v2.pdf",
    size_bytes: 184320,
  },
  {
    id: 903,
    ...dealOf(35),
    kind: "invoice",
    number: "S-2026-0118",
    date: "2026-10-01",
    title: "Счёт № S-2026-0118",
    file_name: "S-2026-0118.pdf",
    size_bytes: 96256,
  },
  {
    id: 906,
    ...dealOf(35),
    kind: "waybill",
    number: "TN-2026-0412",
    date: "2026-09-21",
    title: "Товарная накладная № TN-2026-0412",
    file_name: "TN-2026-0412.pdf",
    size_bytes: 120832,
  },
  {
    id: 907,
    ...dealOf(35),
    kind: "receipt",
    number: "PP-2026-1187",
    date: "2026-09-12",
    title: "Платёжное поручение № PP-2026-1187",
    file_name: "PP-2026-1187.pdf",
    size_bytes: 51200,
  },
  {
    id: 902,
    ...dealOf(35),
    kind: "contract",
    number: "D-2026-0035",
    date: "2026-08-20",
    title: "Договор поставки № D-2026-0035",
    file_name: "D-2026-0035.pdf",
    size_bytes: 412672,
  },
  {
    id: 909,
    deal: null,
    kind: "other",
    number: "AS-2026-09",
    date: "2026-10-01",
    title: "Акт сверки за сентябрь 2026",
    file_name: "AS-2026-09.pdf",
    size_bytes: 64512,
  },
  {
    id: 908,
    deal: null,
    kind: "other",
    number: "SR-2026-031",
    date: "2026-07-14",
    title: "Сертификат соответствия на подшипники",
    file_name: "SR-2026-031.pdf",
    size_bytes: 1572864,
  },
];

const goods = (
  id: number,
  name: string,
  category: string,
  unit: string,
  price: string | null,
  availability: Schemas["Availability"],
  leadTimeDays: number | null,
): Schemas["CatalogItem"] => ({
  id,
  kind: "goods",
  name,
  unit,
  category,
  price: price === null ? null : { amount: price, currency: "UZS" },
  availability,
  lead_time_days: leadTimeDays,
  images: [],
  attributes: [],
});

/** Фото-заглушка карточки: SVG в data-URI (без сети; в проде — ссылки на `/media/…`). Кольца — «подшипник». */
const photo = (title: string, hue: number): string => {
  const svg =
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 600"><rect width="800" height="600" fill="hsl(${hue} 25% 94%)"/>` +
    `<circle cx="400" cy="300" r="210" fill="hsl(${hue} 10% 70%)"/><circle cx="400" cy="300" r="170" fill="hsl(${hue} 12% 84%)"/>` +
    `<circle cx="400" cy="300" r="110" fill="hsl(${hue} 10% 62%)"/><circle cx="400" cy="300" r="70" fill="hsl(${hue} 25% 94%)"/>` +
    `<text x="400" y="560" font-family="sans-serif" font-size="28" text-anchor="middle" fill="hsl(${hue} 10% 35%)">${title}</text></svg>`;
  return `data:image/svg+xml;utf8,${encodeURIComponent(svg)}`;
};

export const catalog: Schemas["CatalogItem"][] = [
  {
    id: 1001,
    kind: "goods",
    name: "Подшипник 6205-2RS",
    description:
      "Шариковый радиальный, закрытый с двух сторон. Подходит для электродвигателей и насосов.",
    unit: "шт",
    category: "Подшипники",
    price: { amount: "165000.00", currency: "UZS" },
    availability: "in_stock",
    lead_time_days: 2,
    images: [
      photo("Вид спереди", 210),
      photo("Вид сбоку", 30),
      photo("В упаковке", 140),
    ],
    attributes: [
      { name: "Внутренний диаметр", value: "25 мм" },
      { name: "Наружный диаметр", value: "52 мм" },
      { name: "Ширина", value: "15 мм" },
    ],
    manufacturer: { name: "Beispiel Wälzlager GmbH", country: "Германия" },
    manufacturer_part_number: "6205-2RS-C3",
    country_of_origin: "Китай",
    warranty: {
      months: 18,
      terms:
        "Гарантия на заводской брак при соблюдении условий хранения и монтажа.",
    },
    documents: [
      {
        id: 7001,
        kind_name: "Сертификат соответствия",
        title: "Сертификат соответствия на подшипники серии 6205",
        number: "ТС RU C-DE.АБ12.В.00345",
        issued_by: "Орган по сертификации «Эталон»",
        issued_at: "2025-03-12",
        valid_until: "2028-03-11",
      },
      {
        id: 7002,
        kind_name: "Паспорт изделия",
        title: "Паспорт подшипника 6205-2RS",
        number: "",
        issued_by: "",
        issued_at: null,
        valid_until: null,
      },
    ],
  },
  {
    id: 1002,
    kind: "goods",
    name: "Ремень приводной SPZ 1250",
    description: "Клиновой узкого профиля",
    unit: "шт",
    category: "Ремни",
    price: { amount: "390000.00", currency: "UZS" },
    availability: "on_order",
    lead_time_days: 14,
    images: [photo("Ремень SPZ", 20)],
    attributes: [{ name: "Расчётная длина", value: "1250 мм" }],
    manufacturer: { name: "Gürtel Antriebstechnik", country: "Германия" },
    manufacturer_part_number: null,
    country_of_origin: "Германия",
    warranty: { months: 6, terms: "" },
    documents: [],
  },
  {
    id: 1003,
    kind: "service",
    name: "Пусконаладка насосного оборудования",
    description:
      "Выезд инженера, проверка подключения, пробный пуск, обучение персонала",
    unit: "усл.",
    category: "Услуги",
    price: null,
    availability: "expected",
    lead_time_days: null,
    images: [],
    attributes: [],
  },
  {
    id: 1004,
    kind: "service",
    name: "Монтаж электродвигателя до 15 кВт",
    unit: "усл.",
    category: "Услуги",
    price: { amount: "1200000.00", currency: "UZS" },
    availability: "in_stock",
    lead_time_days: 3,
    images: [],
    attributes: [],
  },
  goods(
    1005,
    "Подшипник 6305-2Z",
    "Подшипники",
    "шт",
    "210000.00",
    "in_stock",
    2,
  ),
  goods(
    1006,
    "Подшипник 6206-2RS",
    "Подшипники",
    "шт",
    "189000.00",
    "in_stock",
    2,
  ),
  goods(
    1007,
    "Подшипник роликовый 32210",
    "Подшипники",
    "шт",
    null,
    "on_order",
    21,
  ),
  goods(
    1008,
    "Подшипник 6008-ZZ",
    "Подшипники",
    "шт",
    "98000.00",
    "expected",
    10,
  ),
  goods(
    1009,
    "Ремень приводной SPA 1500",
    "Ремни",
    "шт",
    "420000.00",
    "in_stock",
    2,
  ),
  goods(
    1010,
    "Ремень зубчатый HTD 8M-1200",
    "Ремни",
    "шт",
    "615000.00",
    "on_order",
    14,
  ),
  goods(
    1011,
    "Болт М12×60 оцинкованный",
    "Крепёж",
    "шт",
    "3200.00",
    "in_stock",
    1,
  ),
  goods(
    1012,
    "Гайка М12 оцинкованная",
    "Крепёж",
    "шт",
    "900.00",
    "in_stock",
    1,
  ),
  goods(
    1013,
    "Анкер клиновой 10×100",
    "Крепёж",
    "шт",
    "5400.00",
    "in_stock",
    1,
  ),
  goods(1014, "Шайба пружинная 12", "Крепёж", "шт", "350.00", "expected", 7),
  goods(
    1015,
    "Кабель ВВГнг 3×2,5",
    "Электрика",
    "м",
    "14600.00",
    "in_stock",
    2,
  ),
  goods(
    1016,
    "Автоматический выключатель 3P 25A",
    "Электрика",
    "шт",
    "185000.00",
    "in_stock",
    2,
  ),
  goods(
    1017,
    "Контактор 32A 220V",
    "Электрика",
    "шт",
    "348000.00",
    "on_order",
    10,
  ),
  goods(
    1018,
    "Преобразователь частоты 4 кВт",
    "Электрика",
    "шт",
    null,
    "on_order",
    30,
  ),
  goods(
    1019,
    "Перчатки нитриловые, размер L",
    "Средства защиты",
    "уп.",
    "78000.00",
    "in_stock",
    0,
  ),
  goods(
    1020,
    "Очки защитные открытые",
    "Средства защиты",
    "шт",
    "42000.00",
    "in_stock",
    1,
  ),
  goods(
    1021,
    "Каска защитная",
    "Средства защиты",
    "шт",
    "96000.00",
    "expected",
    5,
  ),
  goods(
    1022,
    "Манометр ДМ 02-100",
    "Приборы",
    "шт",
    "265000.00",
    "in_stock",
    3,
  ),
  goods(
    1023,
    "Термометр биметаллический ТБ-63",
    "Приборы",
    "шт",
    "134000.00",
    "on_order",
    12,
  ),
  goods(1024, "Задвижка 30с41нж Ду100", "Арматура", "шт", null, "on_order", 25),
];

/** Роли и модули клиента — шаблон роли из контракта (`Me.x-role-modules`); сверяет `modules-menu.test`. */
export const CLIENT_ACCESS: {
  roles: Schemas["Me"]["roles"];
  modules: string[];
} = {
  roles: ["client"],
  modules: [
    "catalog_requests",
    "quotes",
    "documents",
    "letters",
    "contracts",
    "invoices",
    "acts",
    "deliveries",
    "messages",
    "company",
    "team",
    "profile",
  ],
};

/**
 * Лента чата кабинета (CHAT-1): вопрос контакта о КП, ответ менеджера, вопрос коллеги и свежий ответ менеджера —
 * последний не прочитан (`MOCK_READ_MARK`), бейдж «Сообщения» в меню — 1. Имена вымышленные.
 */
export const messages: Schemas["PortalMessage"][] = [
  {
    id: 501,
    direction: "client",
    author_name: "Алишер Каримов",
    mine: true,
    text: "Добрый день! Можно ли сдвинуть поставку по КП на неделю раньше?",
    context: { kind: "quote", id: 301, number: "KP-2026-0042" },
    created_at: "2026-10-14T10:05:00+05:00",
    client_message_id: "cm_demo_000501",
    erased: false,
  },
  {
    id: 502,
    direction: "manager",
    author_name: "Илья Смирнов",
    mine: false,
    text: "Здравствуйте! Уточню у склада и отвечу сегодня до 17:00.",
    context: null,
    created_at: "2026-10-14T10:20:00+05:00",
    client_message_id: null,
    erased: false,
  },
  {
    id: 503,
    direction: "client",
    author_name: "Dilnoza Yusupova",
    mine: false,
    text: "Счёт S-2026-0124 оплатили вчера,\nплатёжку приложили к счёту.",
    context: { kind: "invoice", id: 603, number: "S-2026-0124" },
    created_at: "2026-10-14T11:02:00+05:00",
    client_message_id: "cm_demo_000503",
    erased: false,
  },
  {
    id: 504,
    direction: "manager",
    author_name: "Илья Смирнов",
    mine: false,
    text: "Склад подтвердил: отгрузим 21 октября. Оплату видим, спасибо!",
    context: null,
    created_at: "2026-10-14T15:40:00+05:00",
    client_message_id: null,
    erased: false,
  },
];
/** До какого сообщения контакт прочитал ленту в моке: после него — один ответ менеджера. */
export const MOCK_READ_MARK = 503;

/** Менеджер компании у нас: имя и рабочий телефон — вымышленные. */
export const managerForNobody: Schemas["WhoCanManager"] = { name: "Илья Смирнов", phone: "+998 71 200-00-00" };

/**
 * Как ERP (`portal/services/who_can.py`): коллеги с правом действовать без самого контакта (только имена) — те, кто входил, и
 * те, кто ещё не входил; назвать некого — менеджер у нас. В моке «может войти» у всех есть почта.
 */
export function whoCanFor(contact: Schemas["TeamMember"], members: Schemas["TeamMember"][] = team): Schemas["WhoCan"] {
  const others = members.filter((member) => member.id !== contact.id && member.can_act);
  const holders = others.filter((member) => member.last_login_at).map(({ name }) => ({ name }));
  const pending = others.filter((member) => !member.last_login_at).map(({ name }) => ({ name }));
  return { holders, pending, manager: holders.length || pending.length ? null : managerForNobody };
}

export function meFor(
  contact: Schemas["TeamMember"],
  authMethod: Schemas["Me"]["auth_method"],
  access: { roles: Schemas["Me"]["roles"]; modules: string[] } = CLIENT_ACCESS,
  unread = 0,
): Schemas["Me"] {
  return {
    contact,
    company,
    can_act: contact.can_act,
    is_admin: contact.is_admin ?? false,
    auth_method: authMethod,
    notifications_unread: 0,
    roles: access.roles,
    modules: access.modules as Schemas["Me"]["modules"],
    unread,
    who_can: whoCanFor(contact),
  };
}

// --- Оферта и политика Кабинета (ДВ-5) ------------------------------------------------------------

const legalText = (ru: string, uz: string, en: string): Schemas["LegalLangText"] => ({ ru, uz, en });

/** Раздел-образец: два абзаца и список — как в настоящих текстах (простой текст, пункты «— »). */
function legalSection(n: number, ru: string, uz: string, en: string): Schemas["LegalSection"] {
  return {
    title: legalText(`${n}. ${ru}`, `${n}. ${uz}`, `${n}. ${en}`),
    body: legalText(
      `Настоящий раздел описывает порядок: «${ru.toLowerCase()}». Оператор действует в пределах закона и обязательств перед клиентом.\nУсловия применяются к каждому контакту организации, получившему приглашение в Кабинет.\n— запись о действии хранится в журнале;\n— контакт может обратиться к менеджеру в любой момент;\n— изменения вступают в силу с новой редакции.`,
      `Ushbu bölim «${uz.toLowerCase()}» tartibini bayon qiladi. Operator qonun va mijoz oldidagi majburiyatlar doirasida harakat qiladi.\nŞartlar Kabinetga taklif olgan taşkilotning har bir kontaktiga tatbiq etiladi.\n— harakat haqidagi yozuv jurnalda saqlanadi;\n— kontakt istalgan vaqtda menejerga murojaat qila oladi;\n— özgartişlar yangi tahrir bilan kuçga kiradi.`,
      `This section describes the procedure: “${en.toLowerCase()}”. The operator acts within the law and its obligations to the client.\nThe terms apply to every contact of the organisation that received an invitation to the Cabinet.\n— a record of the action is kept in the log;\n— the contact can reach the manager at any time;\n— changes take effect with a new edition.`,
    ),
  };
}

function legalEdition(id: number, kind: "privacy" | "terms"): Schemas["LegalEdition"] {
  const privacy = kind === "privacy";
  return {
    id,
    kind,
    label: "2026-11-23",
    published_at: "2026-11-23T09:00:00Z",
    title: privacy
      ? legalText(
          "Политика обработки персональных данных в Кабинете",
          "Kabinetda şaxsga doir maʼlumotlarga işlov beriş siyosati",
          "Personal data processing policy for the Cabinet",
        )
      : legalText("Условия использования Кабинета (оферта)", "Kabinetdan foydalaniş şartlari (oferta)", "Cabinet terms of use (offer)"),
    lead: legalText(
      "Как RailTech собирает, использует, хранит и защищает данные представителей клиентов и партнёров в Кабинете.",
      "RailTech Kabinetda mijozlar va hamkorlar vakillarining maʼlumotlarini qanday yiğişi, ulardan foydalanişi va himoya qilişi.",
      "How RailTech collects, uses, stores and protects data of client and partner representatives in the Cabinet.",
    ),
    sections: privacy
      ? [
          legalSection(1, "Общие положения", "Umumiy qoidalar", "General provisions"),
          legalSection(2, "Какие данные мы обрабатываем", "Qanday maʼlumotlarga işlov beramiz", "What data we process"),
          legalSection(3, "Цели и основания", "Maqsad va asoslar", "Purposes and grounds"),
          legalSection(4, "Согласие и его отзыв", "Rozilik va uni chaqirib olish", "Consent and its withdrawal"),
          legalSection(5, "Передача данных", "Maʼlumotlarni uzatiş", "Data transfers"),
          legalSection(6, "Права субъекта данных", "Maʼlumotlar subyektining huquqlari", "Data subject rights"),
        ]
      : [
          legalSection(1, "Предмет и акцепт", "Predmet va aksept", "Subject and acceptance"),
          legalSection(2, "Доступ по приглашению", "Taklif orqali kiriş", "Access by invitation"),
          legalSection(3, "Действия в Кабинете", "Kabinetdagi harakatlar", "Actions in the Cabinet"),
          legalSection(4, "Код как подпись", "Kod imzo sifatida", "The code as a signature"),
          legalSection(5, "Ответственность", "Javobgarlik", "Liability"),
          legalSection(6, "Новая редакция", "Yangi tahrir", "New edition"),
        ],
  };
}

export const LEGAL_PRIVACY_ID = 21;
export const LEGAL_TERMS_ID = 22;
export const legalEditions = (): Schemas["LegalEdition"][] => [
  legalEdition(LEGAL_TERMS_ID, "terms"),
  legalEdition(LEGAL_PRIVACY_ID, "privacy"),
];

// --- Telegram контакта (NOTIFY-1, ADR-0023 п. 3) -------------------------------------------------

export interface TelegramMock {
  linked: boolean;
  available: boolean;
  /** Какой аккаунт привязан (`@username` или имя профиля); `null` — CRM не прислала имени. */
  account: string | null;
  /** Сколько опросов `GET /me/telegram` после выпуска ссылки до «бот привязал»; `null` — сам не привяжет. */
  autoLinkAfterPolls: number | null;
  pollsUntilLinked: number | null;
  unlinkPending: boolean;
  /** Ошибка выпуска ссылки: 422 `CONTACT_NOT_IN_CRM` или 503 `TELEGRAM_LINK_UNAVAILABLE`. */
  linkError: "CONTACT_NOT_IN_CRM" | "TELEGRAM_LINK_UNAVAILABLE" | null;
  /** Когда последний раз просили проверочное сообщение (мс): чаще раза в минуту — 429 с `Retry-After`. */
  lastTestAt: number | null;
  /** Сколько проверочных сообщений «отправлено» (для тестов). */
  testsSent: number;
}

export function telegramMock(): TelegramMock {
  return {
    linked: false,
    available: true,
    account: "@azamat_example",
    autoLinkAfterPolls: import.meta.env.MODE === "test" ? null : 3,
    pollsUntilLinked: null,
    unlinkPending: false,
    linkError: null,
    lastTestAt: null,
    testsSent: 0,
  };
}

/** Токен — формат контракта (`tg_` + 48 символов base64url), но не настоящий: бот `example_bot` вымышленный. */
export const TELEGRAM_LINK_TTL_MS = 15 * 60 * 1000;
/** Прореживание проверочного сообщения, как в ERP: не чаще раза в минуту на контакт. */
export const TELEGRAM_TEST_INTERVAL_S = 60;
export const MOCK_TELEGRAM_START = `tg_${"example-not-a-real-token".padEnd(48, "_")}`;
/** Ответ `TelegramStatus` из состояния мока: имя аккаунта — только у привязанного. */
export function telegramStatus(tg: TelegramMock): Schemas["TelegramStatus"] {
  return {
    linked: tg.linked,
    available: tg.available,
    account: tg.linked ? tg.account : null,
  };
}

export function telegramLink(now: Date): Schemas["TelegramLink"] {
  return {
    url: `https://t.me/example_bot?start=${MOCK_TELEGRAM_START}`,
    expires_at: new Date(now.getTime() + TELEGRAM_LINK_TTL_MS).toISOString(),
  };
}

/** Колокольчик (NOTIFY-2): лента контакта по убыванию `id` — три непрочитанных, два прочитанных; ссылки — на объекты фикстур. */
function notice(
  id: number,
  kind: Schemas["NotificationKind"],
  group: Schemas["NotificationGroup"],
  object: Schemas["NotificationObject"],
  action: Schemas["NotificationAction"],
  params: Record<string, string>,
  link: string,
  createdAt: string,
  readAt: string | null = null,
): Schemas["PortalNotification"] {
  return {
    id,
    kind,
    group,
    object,
    action,
    text_key: kind,
    params,
    link,
    created_at: createdAt,
    read_at: readAt,
  };
}

export const notifications: Schemas["PortalNotification"][] = [
  notice(
    9005,
    "quote_sent",
    "documents",
    { type: "quote", id: 301, number: "KP-2026-0042" },
    "awaiting_decision",
    { number: "KP-2026-0042", deal: "ЗВ-2026-042" },
    "/quotes/301",
    "2026-10-14T10:20:00+05:00",
  ),
  notice(
    9004,
    "invoice_issued",
    "money",
    { type: "invoice", id: 603, number: "S-2026-0124" },
    "issued",
    {
      number: "S-2026-0124",
      amount: "9800000.00",
      currency: "UZS",
      due_date: "2026-10-07",
    },
    "/invoices?focus=603",
    "2026-10-13T16:05:00+05:00",
  ),
  notice(
    9003,
    "delivery_eta_changed",
    "deliveries",
    { type: "delivery", id: 35, number: "ПР-2026-035" },
    "eta_changed",
    { deal: "ПР-2026-035", eta: "2026-10-24", previous_eta: "2026-10-20" },
    "/deals/35",
    "2026-10-12T09:40:00+05:00",
  ),
  notice(
    9002,
    "act_issued",
    "documents",
    { type: "act", id: 701, number: "A-2026-0090" },
    "awaiting_acceptance",
    { number: "A-2026-0090", reminder: "" },
    "/acts?focus=701",
    "2026-10-11T12:00:00+05:00",
    "2026-10-11T12:30:00+05:00",
  ),
  notice(
    9001,
    "delivery_status_changed",
    "deliveries",
    { type: "delivery", id: 35, number: "ПР-2026-035" },
    "status_changed",
    { deal: "ПР-2026-035", status: "shipped" },
    "/deals/35",
    "2026-10-09T08:15:00+05:00",
    "2026-10-09T09:00:00+05:00",
  ),
];

export const mockDocumentVerification: Schemas["DocumentVerification"] = {
  code: "doc-verify-12345",
  kind: "letter_out",
  number: "ИСХ-042/26",
  date: "2026-11-05",
  company_name: "OOO «RailTech»",
  signatory_name: "Иванов Иван Иванович",
  signatory_position: "Генеральный директор",
  signatory_basis: "на основании Устава",
  status: "valid",
  sha256_hash:
    "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  signed_at: "2026-11-05T12:00:00Z",
  revoked_at: null,
  revocation_reason: null,
  validity: null,
  valid_until: null,
  superseded_at: null,
  superseded_by_version: null,
  version: null,
  recipient: null,
  total: null,
  currency: null,
};
