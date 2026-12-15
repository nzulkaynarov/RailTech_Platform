import { RT_TAG_TEXT, RT_TOKENS } from "../../app/tokens.generated";

/**
 * Цвета тегов статусов (SPEC-v3 §5.2): blue, green, gold, red, purple, cyan, default. Цвет текста — всегда из колонки
 * «текст» (контраст ≥ 4.5:1 на фоне тега), фон и рамка — светлые значения antd. Статус не передаётся только цветом:
 * у тега всегда есть слово (SPEC-v3 §5.2).
 */
export const STATUS_TONES = ["blue", "green", "gold", "red", "purple", "cyan", "default"] as const;
export type StatusTone = (typeof STATUS_TONES)[number];

export interface ToneStyle {
  color: string;
  background: string;
  borderColor: string;
}

const T = RT_TOKENS;
/** Пастельная тройка «фон · текст · рамка» (стандарт интерфейса §2): значения — из токенов, сплошных заливок нет. */
export const TONE_STYLE: Record<StatusTone, ToneStyle> = {
  blue: { color: T.colorInfoText, background: T.colorInfoBg, borderColor: T.colorInfoBorder },
  green: {
    color: T.colorSuccessText,
    background: T.colorSuccessBg,
    borderColor: T.colorSuccessBorder,
  },
  gold: {
    color: T.colorWarningText,
    background: T.colorWarningBg,
    borderColor: T.colorWarningBorder,
  },
  red: { color: T.colorErrorText, background: T.colorErrorBg, borderColor: T.colorErrorBorder },
  purple: { color: RT_TAG_TEXT["purple"] ?? "", background: "#f5f3ff", borderColor: "#ddd6fe" },
  cyan: { color: RT_TAG_TEXT["cyan"] ?? "", background: "#ecfeff", borderColor: "#a5f3fc" },
  default: { color: "#334155", background: "#f1f5f9", borderColor: "#e2e8f0" },
};

/** Семь стадий заявки SPEC-v3 §2.3 (код для интеграции) и «Отказ». */
export const STAGES = [
  "REQUEST",
  "RESOLUTION",
  "CALCULATION",
  "QUOTE",
  "CONTRACT",
  "PAYMENT",
  "DONE",
] as const;
export type StageCode = (typeof STAGES)[number];
export type StageOrLost = StageCode | "LOST";

/**
 * Смысл статуса → цвет (SPEC-v3 §5.2; UX-2b). Один смысл — один цвет во всех модулях; модуль цвет не выбирает, а называет
 * вид и код (`<StatusTag kind status>`). Расхождение с ТЗ UX-2b: «Черновик» по SPEC-v3 §5.2 — `colorWarning` (золотой),
 * а не серый; черновик и «проект» документа — золотые.
 */
export const MEANING_TONE = {
  /** Ждёт решения или действия сотрудника: на согласовании, у директора, возвращено, платёжка получена, в очереди */
  waiting: "gold",
  /** Черновик, проект документа — серый, чтобы не путать с «ждёт решения» (владелец 2026-10-31, SPEC-v3 §5.2) */
  draft: "default",
  /** Одобрено, готово, подписано, оплачено, работает */
  done: "green",
  /** Отклонено, отказ, просрочено, срок истёк, сбой */
  failed: "red",
  /** Служебные записки, внутренние чаты */
  memo: "purple",
  /** В работе, новое, отправлено или выставлено клиенту — ждём его ответа */
  active: "blue",
  /** Telegram и внешние каналы */
  external: "cyan",
  /** Отменено, архив, выключено, пропущено */
  closed: "default",
  /** Нет данных или не применимо: «не начат», «нет визы», «без срока», «не проверено» */
  neutral: "default",
} as const satisfies Record<string, StatusTone>;
export type StatusMeaning = keyof typeof MEANING_TONE;

const W = MEANING_TONE.waiting;
const DR = MEANING_TONE.draft;
const OK = MEANING_TONE.done;
const NO = MEANING_TONE.failed;
const MEMO = MEANING_TONE.memo;
const GO = MEANING_TONE.active;
const EXT = MEANING_TONE.external;
const OFF = MEANING_TONE.closed;
const NONE = MEANING_TONE.neutral;

/**
 * Единственная карта «вид → код статуса → цвет» Платформы (UX-2b). Ключ — код из ответа BFF; слово статуса задаёт модуль
 * (`children`) или словарь `dictionary:status.<вид>.<код>` для документов SPEC-v3 §2.4 (`DICTIONARY_STATUS`). Один и тот же
 * код в разных видах — один цвет (тест `statuses.test.ts`). Новых локальных карт в модулях нет: линтер запрещает
 * `StatusTone`/`TONE_STYLE` и вычисляемый `tone` вне `shared` (platform-frontend.md §5).
 */
export const STATUS_TONE = {
  /** Импорт документов (ИМП-1г, ADR-0034): слово даёт модуль (`imports:state.*`) */
  import: {
    parsing: GO,
    awaiting_review: W,
    awaiting_decision: W,
    done: OK,
    unreadable: NO,
    cancelled: OFF,
  },
  /** Входящее письмо */
  incoming: {
    registered: GO,
    awaiting_resolution: W,
    resolved: OK,
    returned: W,
    rejected: NO,
    // P8b, SPEC-v3 §3.2a: путь делопроизводства — на исполнении, исполнено, принято к сведению
    in_execution: GO,
    executed: OK,
    noted: OK,
    // EDS-DUP: «Дубль» — закрыто, работа по оригиналу
    duplicate: OFF,
    // «Закрыто без ответа» с причиной (решение владельца 2026-11-11)
    closed: OFF,
  },
  /**
   * КП — одна карта для EDS («КП на одобрение», реестр, проект) и ERP (состояние КП в расчёте): «у директора» и «черновик ·
   * отправка заблокирована» — ждут решения, «одобрено» — зелёное везде.
   */
  quote: {
    draft: DR,
    not_started: NONE,
    in_progress: GO,
    open: W,
    at_director: W,
    revision: W,
    returned: W,
    approved: OK,
    sent: GO,
    accepted: OK,
    declined: NO,
    rejected: NO,
    expired: NO,
    /** Закрыто вместе с заявкой — как отменённое */
    closed: OFF,
    /** Отозвано нами (QUOTE-WITHDRAW-REVISE): не отказ клиента, версия в истории */
    withdrawn: OFF,
  },
  /** Договор (словарь SPEC-v3 §2.4 и коды проекта D2-5) */
  contract: {
    draft: DR,
    project: DR,
    agreed: GO,
    client_agreed: GO,
    issued: GO,
    issued_at_operator: GO,
    signed: OK,
    rejected: NO,
    cancelled: OFF,
  },
  /** Счёт («не выставлен» — `draft`, «к выставлению» — `to_issue`) */
  invoice: {
    draft: DR,
    to_issue: W,
    issued: GO,
    proof_received: W,
    partially_paid: W,
    partial: W,
    paid: OK,
    overdue: NO,
    cancelled: OFF,
  },
  /** Акт */
  act: { draft: DR, project: DR, issued: GO, signed: OK, returned: W, cancelled: OFF },
  /** Служебная записка и внутренние документы EDS (реестр, согласование, «к оплате») */
  memo: {
    draft: DR,
    /** Письмо передано на подпись (СЦ-8): ждёт действия подписанта */
    signing: W,
    pending: W,
    on_approval: W,
    open: W,
    approved: OK,
    rejected: NO,
    returned: W,
    passed_to_accountant: GO,
    to_accountant: GO,
    to_pay: GO,
    sent: GO,
    paid: OK,
  },
  /** Платёжка клиента к счёту */
  proof: { PENDING: W, CONFIRMED: OK, EXTRA: NONE },
  /** Лид (`platform_status`, CRM-02; «Отказ» — как отказ по заявке, красный) */
  lead: {
    new: GO,
    dialog: EXT,
    wants_quote: W,
    no_answer: NO,
    client: OK,
    lost: NO,
    handed_partner: NONE,
  },
  /** Стадия заявки/проекта */
  stage: {
    REQUEST: GO,
    RESOLUTION: GO,
    CALCULATION: GO,
    QUOTE: GO,
    CONTRACT: GO,
    PAYMENT: GO,
    DONE: OK,
    LOST: NO,
  },
  /** Виза группы в расчёте (склад, снабжение, гл. инженер) */
  visa: { done: OK, waiting: W, none: NONE },
  /** Запрос цены поставщику */
  priceRequest: { sent: GO, answered: OK, failed: NO },
  /** Заказ поставщику */
  supplierOrder: { draft: DR, sent: GO, confirmed: GO, received: OK, cancelled: OFF },
  /** Остаток на складе: свободно, нет свободного, в резерве */
  stock: { free: OK, none: NONE, reserved: GO },
  /** Движение товара: приход, расход */
  movement: { in: OK, out: NONE },
  /** Срок действия цены поставщика */
  validity: { ok: OK, expiring: W, expired: NO },
  /** Доступ партнёра в кабинет (PART-1): не открыт, приглашён, активен, приостановлен — слово даёт модуль */
  cabinetAccess: {
    none: NONE,
    opened: OK,
    invited: W,
    inviteUnsent: NONE,
    active: OK,
    suspended: NO,
  },
  /** Клиент партнёра в CRM (PART-CRM): ждём ответ CRM, заведён и сопоставлен, конфликт сопоставления */
  crmClient: {
    requested: W,
    pending_confirmation: W,
    held: W,
    unverified: W,
    linked: OK,
    conflict: NO,
  },
  /** Запрос на новую категорию каталога */
  categoryRequest: { pending: W, approved: OK, rejected: NO },
  /** Вид позиции каталога и строки расчёта — категория, не статус: товар, под заказ, услуга */
  itemKind: {
    goods: GO,
    stock: GO,
    goods_to_order: MEMO,
    on_order: MEMO,
    service: EXT,
    service_fixed: EXT,
    service_milestones: EXT,
    service_time: EXT,
  },
  /** Происхождение записи: курс ЦБ / вручную, образец / свой шаблон; строки справочника нет в источнике */
  origin: { auto: GO, CBU: GO, sample: GO, manual: W, MANUAL: W, own: NONE, missing: W },
  /** Запись справочника включена или выключена */
  activity: { active: OK, inactive: OFF },
  /** Доступ сотрудника к системе и привязка Telegram */
  /** `unreachable` — канал привязан, но сообщения не доходят: состояние канала, не просьба к человеку */
  access: { yes: OK, no: NONE, pending: W, unreachable: NONE, error: NO },
  /** Сотрудник */
  employee: { active: OK, invited: W, disabled: OFF },
  /** Обращение к администратору: новое и в работе — синие, решено — зелёное */
  ticket: { new: GO, in_progress: GO, resolved: OK },
  /** Шаг первого запуска */
  setupStep: { done: OK, todo: W, unknown: NONE },
  /** Полномочие подписи (SIGN-2): действует, скоро истекает, ещё не началось, срок вышел, отозвано */
  signingAuthority: { active: OK, expiring: W, scheduled: GO, expired: NO, revoked: OFF },
  /** Шаблон договора (ДОК-10): черновик, на утверждении у держателя «Право», утверждён */
  contractTemplate: { draft: DR, on_approval: W, approved: OK },
  /** Статья компании */
  article: { draft: DR, published: OK },
  /** Карточка каталога у строки документа (ADR-0027): черновик или опубликована */
  catalogItem: { draft: DR, published: OK },
  /** Редакция оферты или политики Кабинета (ДВ-5): черновик, действует, заменена новой */
  legalEdition: { draft: DR, current: OK, retired: OFF },
  /** Уровень здоровья интеграции и важность пункта «Требует внимания» */
  integration: { ok: OK, warn: W, fail: NO, unknown: NONE, off: OFF, info: NONE },
  /** Состояние сервиса (интеграции, «О системе») */
  service: {
    ok: OK,
    broken: NO,
    fail: NO,
    unstable: W,
    degraded: W,
    not_configured: OFF,
    disabled: OFF,
    expected: OFF,
    not_checked: NONE,
  },
  /** Модель ИИ */
  modelHealth: { ok: OK, problem: NO, unknown: NONE },
  /** Письмо общего ящика (W18A-P2-3): новое, в работе, регистрируется, разобрано, подозрительное (из «Спама», P2-2) */
  inboundMail: { new: GO, in_work: GO, registering: GO, done: OK, spam: NONE },
  /** Письмо в журнале почты */
  mail: { queued: NONE, sent: GO, failed: NO, skipped_no_smtp: OFF },
  /** Подписчик шины */
  busSubscriber: {
    ok: OK,
    failing: W,
    paused: NO,
    dead_letters: NO,
    disabled: OFF,
    removed: OFF,
  },
  /** Доставка события шины */
  busDelivery: { pending: W, retrying: W, in_flight: GO, delivered: OK, dead: NO },
  /** Входящее событие шины */
  busInbox: { received: OK, retrying: W, processed: OK, failed: NO, skipped: OFF },
  /** Документ базы знаний: разбор */
  kbIngest: { pending: W, processing: GO, done: OK, failed: NO },
  /** Пробел базы знаний */
  kbGap: { open: W, resolved: OK, ignored: OFF },
  /** Проблема проекта в списке и шапке: «договора ещё нет» — сведение, остальное — отклонение (ui-standard §17 п. 2, 6) */
  projectProblem: {
    no_contract: NONE,
    contract_rejected: NO,
    act_returned: NO,
    invoice_overdue: NO,
  },
  /** Срочность письма, поручения, заявки: простое свойство — нейтрально, красного и оранжевого нет (ui-standard §17) */
  urgency: { urgent: NONE },
  /** Важность передачи диалога менеджеру (только диалоги CRM): срочно ждёт действия менеджера (оранжевый), красного нет */
  handoffPriority: { hot: W, warm: NONE, info: NONE },
  /** Бейдж срока в «Моих задачах» (SPEC-v3 §7.1): сегодня и просрочено — красный, завтра — золотой, служебка — фиолетовый */
  due: { overdue: NO, today: NO, tomorrow: W, memo: MEMO, later: NONE },
  /** Значок вкладки уведомления: решения, клиенты (внешний канал), система */
  notification: { all: GO, decisions: W, clients: EXT, system: NO },
  /** Поручение по входящему (P8b): в работе, исполнено; просрочка — отдельный тег `due.overdue` */
  instruction: { in_work: GO, executed: OK, cancelled: OFF },
  /** Пункт чек-листа одобрения КП */
  /** `skipped` — канал не пробовали (нет контакта, не выбран, неизвестно): нейтрально */
  check: { ok: OK, fail: NO, pending: W, skipped: NONE },
  /** Группа Telegram с клиентом (ТГ-1б): подключена, ждёт кода, нужны права, код истёк, отключена, бота убрали */
  tgGroup: {
    connected: OK,
    waiting_code: W,
    needs_admin: W,
    code_expired: NO,
    disconnected: OFF,
    removed: OFF,
  },
  /** Заявка на партнёрство (PART-ONBOARD-2) */
  partnerApplication: {
    submitted: W,
    contract_sent: GO,
    candidate_agreed: GO,
    approved: OK,
    rejected: NO,
  },
} as const satisfies Record<string, Record<string, StatusTone>>;

export type StatusKind = keyof typeof STATUS_TONE;
export type StatusCode<K extends StatusKind> = keyof (typeof STATUS_TONE)[K] & string;

export const STATUS_KINDS = Object.keys(STATUS_TONE) as StatusKind[];

/**
 * Коды со словом в словаре `dictionary:status.<вид>.<код>` (SPEC-v3 §2.4) и стадии `dictionary:stage.<код>`; у остальных
 * кодов слово даёт модуль (`children` у `StatusTag`).
 */
export const DICTIONARY_STATUS = {
  incoming: [
    "registered",
    "awaiting_resolution",
    "resolved",
    "returned",
    "rejected",
    "in_execution",
    "executed",
    "noted",
    "duplicate",
    "closed",
  ],
  quote: [
    "draft",
    "revision",
    "approved",
    "sent",
    "accepted",
    "declined",
    "expired",
    "closed",
    "withdrawn",
  ],
  contract: ["draft", "agreed", "issued", "signed", "rejected"],
  invoice: ["issued", "proof_received", "partially_paid", "paid", "overdue"],
  act: ["draft", "issued", "signed", "returned"],
  memo: ["pending", "approved", "rejected", "returned", "passed_to_accountant", "paid"],
  lead: ["new", "dialog", "wants_quote", "no_answer", "client", "lost", "handed_partner"],
  stage: [...STAGES, "LOST"],
} as const satisfies Partial<Record<StatusKind, readonly string[]>>;

/** Цвет статуса; неизвестный код (бэкенд опередил фронт) — нейтральный, слово покажет сам код. */
export function statusTone(kind: StatusKind, status: string): StatusTone {
  const map: Record<string, StatusTone> = STATUS_TONE[kind];
  return map[status] ?? "default";
}

/**
 * Из нескольких кодов одного вида — тот, что показывает шапка одним тегом: первый с цветом (не нейтральный), иначе первый.
 * Правило «что важнее» живёт в карте, а не на экране: «договора ещё нет» не красит шапку проекта, где есть настоящая проблема.
 */
export function leadingStatus(kind: StatusKind, statuses: readonly string[]): string | undefined {
  return statuses.find((status) => statusTone(kind, status) !== "default") ?? statuses[0];
}

/** Цвет и фон значка (не тега) по статусу: чип уведомления, значок чек-листа. */
export function statusStyle(kind: StatusKind, status: string): ToneStyle {
  return TONE_STYLE[statusTone(kind, status)];
}

/** У кода есть слово в словаре (`DICTIONARY_STATUS`). */
export function isKnownStatus(kind: StatusKind, status: string): boolean {
  const words: Partial<Record<StatusKind, readonly string[]>> = DICTIONARY_STATUS;
  return words[kind]?.includes(status) ?? false;
}

/** Цвет аватара по имени — один человек всегда одного цвета (декоративный, имя рядом словами). */
const AVATAR_TONES: readonly StatusTone[] = ["blue", "gold", "cyan", "purple"];
export function avatarStyle(name: string): ToneStyle {
  let hash = 0;
  for (const char of name) hash = (hash * 31 + (char.codePointAt(0) ?? 0)) % 997;
  return TONE_STYLE[AVATAR_TONES[hash % AVATAR_TONES.length] ?? "blue"];
}

/** Ключ слова статуса в i18n: `dictionary:status.invoice.paid`, для стадий — `dictionary:stage.QUOTE`. */
export function statusLabelKey(kind: StatusKind, status: string): string {
  return kind === "stage" ? `dictionary:stage.${status}` : `dictionary:status.${kind}.${status}`;
}
