import { HttpResponse, http } from "msw";

import type {
  CalcCatalogPage,
  ImportLink,
  CalcMismatch,
  CalcLine,
  CalcLinePatch,
  CalcCopyIn,
  CalcCopyResult,
  CalcLinesIn,
  CalcPreviousPage,
  CalcParseResult,
  CalcRequestList,
  CalcRequestRow,
  CalcSheet,
  CalcWaiting,
  CalcTerms,
  CalcTermsPatch,
  CalcVisaState,
  Me,
} from "../shared/api/generated/model";
import { CATALOG, type MockCalc, type MockLine, PARSE_PROPOSAL, seedCalcs } from "./fixtures/calc";
import { stockOfLine } from "./erpStock";
import { applyLegacyImport, registerLegacyImport } from "./edsImports";
import { setRequestContact } from "./fixtures/approvals";
import { UNITS } from "./fixtures/erpCatalog";
import { mockFlag } from "./fixtures/messages";
import { buildMe, readSession } from "./mockSession";
import { readProfile } from "./profileStore";
import { itemRefOf } from "./fixtures/itemRef";

/**
 * Моки «Расчёта по заявке» (D2-1, BFF 0.24.0) — поведение BFF и ERP вместе: доступ по разделам каталога (`erp.calc` —
 * чтение и полный, зоны строк — `erp.calc.goods` и `erp.calc.services`), виза строки по зоне, любая правка снимает визу,
 * «Расчёт готов» только со всеми визами (409 `visas_missing`), себестоимость и наценка — только группе `cost_margin`,
 * себестоимость строки — `cost_margin` или держателю её зоны, итоги — только `cost_margin`. Состояние — в `localStorage` страницы (как сессия
 * мока): сценарий «снабженец → гл. инженер» переживает выход и вход другого сотрудника.
 */
const KEY = "rt-pf-mock-calc-v1";
/** Справочник единиц мока — тот же, что у каталога: код → русское название. */
const UNIT_NAMES: Record<string, string> = Object.fromEntries(UNITS.map((u) => [u.code, u.name]));
let memory: MockCalc[] | null = null;

function read(): MockCalc[] {
  const calcs = readStored();
  return mockFlag(BARE_CALC) ? calcs.map((c) => ({ ...c, lines: [], assignees: [] })) : calcs;
}

function readStored(): MockCalc[] {
  try {
    const raw = window.localStorage.getItem(KEY);
    if (raw) return JSON.parse(raw) as MockCalc[];
  } catch {
    // Хранилище недоступно — состояние в памяти.
  }
  memory ??= seeded();
  return memory;
}

function seeded(): MockCalc[] {
  const calcs = seedCalcs();
  if (!mockFlag(FREE_SERVICES)) return calcs;
  return calcs.map((c) => ({ ...c, assignees: c.assignees.filter((a) => a.zone !== "services") }));
}

function write(calcs: MockCalc[]): void {
  memory = calcs;
  try {
    window.localStorage.setItem(KEY, JSON.stringify(calcs));
  } catch {
    // Только в памяти.
  }
}

/** REQ-EXECUTOR: сотрудники, которым можно передать заявку (ERP отдаёт активных с правом вести заявки). */
const COLLEAGUES = [
  { id: 21, name: "Алексей Менеджеров", position: "Менеджер" },
  { id: 22, name: "Мария Продавцова", position: null },
  { id: 23, name: "Олег Заявкин", position: "Старший менеджер" },
];
const executors = new Map<string, { id: number; name: string }>();

/** Исполнитель заявки: передали — он, иначе ответственный из данных расчёта. */
function executorOf(number: string, fallback: string | null) {
  const set = executors.get(decodeURIComponent(number));
  if (set) return set;
  if (!fallback) return null;
  const known = COLLEAGUES.find((row) => row.name === fallback);
  return { id: known?.id ?? 1, name: fallback };
}

/** Для тестов: исходные данные расчётов. */
export const NO_RESOLUTION = "rt-pf-mock-no-resolution";
/** Расчёт без строк и исполнителей зон (снимки «пустое состояние» и «Показать ещё N», WAY-1a) */
export const BARE_CALC = "rt-pf-mock-calc-bare";
/** Ни у одной заявки нет исполнителя услуг: свободная зона в расчёте со строками (ZONE-EXEC-1) */
export const FREE_SERVICES = "rt-pf-mock-free-services";
/** Право назначать отозвали, пока расчёт открыт: список исполнителей отвечает отказом (ZONE-EXEC-2) */
export const CANDIDATES_REFUSED = "rt-pf-mock-candidates-refused";

export function resetCalcMock(): void {
  memory = null;
  executors.clear();
  draftCrmWait = null;
  try {
    window.localStorage.removeItem(KEY);
  } catch {
    // нечего удалять
  }
}

/** Для тестов (IMP-2E): заявка без расчёта ждёт клиента CRM на этом шаге; `null` — резолюции директора. */
export function setDraftCrmWait(value: CalcRequestRow["crm_wait"]): void {
  draftCrmWait = value;
}

/** Для тестов: перевести расчёт в нужное состояние (одобрен, отклонён директором и т. п.). */
/** Кто может вести зону (имя и должность): моки RESP-CALC, как `who_can` ERP. */
const ZONE_HOLDERS = {
  goods: [
    { name: "Демо Снабженцев", position: "Снабжение" },
    { name: "Пётр Закупкин", position: "Снабжение" },
    { name: "Ольга Складова", position: "Склад" },
    { name: "Игорь Поставкин", position: "Снабжение" },
    { name: "Нина Тендерова", position: "Снабжение" },
  ],
  services: [{ name: "Демо Инженеров", position: "Главный инженер" }],
} as const satisfies Record<"goods" | "services", { name: string; position: string }[]>;

export function patchCalcMock(number: string, patch: Partial<MockCalc>): void {
  const calcs = read();
  const found = calcs.find((c) => c.number === number);
  if (found) Object.assign(found, patch);
  write(calcs);
}

/** Похожая позиция каталога (как `catalog.candidates.suggest_card` в ERP, упрощённо): то же первое слово и общий код с
 * цифрами, но не то же название. */
const KEY_UNITS = /(\d+(?:[.,]\d+)?)\s*(кВт|кА|кВ|мм|см|кг|Вт|А|В|м|т|л)(?![\p{L}])/gu;

/** Числа с единицами в тексте: единица → числа (как `catalog.match_check` в ERP). */
function keyNumbers(text: string): Map<string, Set<number>> {
  const found = new Map<string, Set<number>>();
  for (const [, raw = "", unit = ""] of text.matchAll(KEY_UNITS)) {
    found.set(unit, (found.get(unit) ?? new Set<number>()).add(Number(raw.replace(",", "."))));
  }
  return found;
}

function mismatches(asked: string, card: string): CalcMismatch[] {
  const offered = keyNumbers(card);
  return [...keyNumbers(asked)].flatMap(([unit, values]) => {
    const other = offered.get(unit);
    return other && ![...values].some((v) => other.has(v))
      ? [{ unit, asked: [...values].join("/"), card: [...other].join("/") }]
      : [];
  });
}

function similarCard(name: string): (typeof CATALOG)[number] | null {
  const words = (text: string) =>
    text.toLowerCase().replace(/[.,]/g, " ").split(/\s+/).filter(Boolean);
  const mine = words(name);
  const codes = mine.filter((w) => /\d/.test(w));
  if (mine.length === 0 || codes.length === 0) return null;
  return (
    CATALOG.find((product) => {
      const theirs = words(product.name);
      return (
        theirs[0] === mine[0] &&
        theirs.join(" ") !== mine.join(" ") &&
        codes.some((code) => theirs.includes(code))
      );
    }) ?? null
  );
}

export function failure(
  status: number,
  code: string,
  message: string,
  details?: Record<string, unknown>,
) {
  const source = details?.["source"] === "erp" ? "erp" : "bff";
  const rest = details
    ? Object.fromEntries(Object.entries(details).filter(([k]) => k !== "source"))
    : {};
  return HttpResponse.json(
    { code, message, source, ...(Object.keys(rest).length ? { details: rest } : {}) },
    { status },
  );
}

export const forbidden = (resource: string, need: "read" | "full") =>
  failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.", { resource, need });

export function me(): Me | null {
  const session = readSession();
  if (!session) return null;
  // Права операций — по объединению ролей, как в BFF.
  return buildMe(session) ?? null;
}

export function level(user: Me, resource: string): "read" | "full" | undefined {
  return (user.resources as Record<string, "read" | "full" | undefined>)[resource];
}

export function fields(user: Me): Set<string> {
  return new Set(user.restricted_fields ?? []);
}

export type Guard = { user: Me } | { error: Response };

export function guard(resource: string, need: "read" | "full"): Guard {
  const user = me();
  if (!user) return { error: failure(401, "SESSION_EXPIRED", "Сессия истекла") };
  const held = level(user, resource);
  if (!(held === "full" || (need === "read" && held === "read"))) {
    return { error: forbidden(resource, need) };
  }
  return { user };
}

const zoneOf = (line: MockLine): "goods" | "services" =>
  line.kind === "service" ? "services" : "goods";

export function canZone(user: Me, zone: "goods" | "services"): boolean {
  return level(user, zone === "goods" ? "erp.calc.goods" : "erp.calc.services") === "full";
}

/** Склад строки-товара: из мока склада (D2-2), иначе исходное наличие строки. */
function stockInfo(line: MockLine) {
  const fromStock = stockOfLine(line.productId, line.id);
  if (fromStock) return fromStock;
  const onHand = line.onHand ?? 0;
  return { onHand, free: onHand, reserved: 0, cell: null, available: onHand };
}

function lineKind(line: MockLine): CalcLine["kind"] {
  if (line.kind === "service") return "service";
  const { available } = stockInfo(line);
  return line.onHand !== null && available >= line.quantity && available > 0
    ? "goods"
    : "goods_to_order";
}

const GROUP = { goods: "stock", goods_to_order: "supply", service: "engineer" } as const;
const money = (value: number) => value.toFixed(2);
const markup = (cost: number, price: number) =>
  cost > 0 ? (((price - cost) / cost) * 100).toFixed(1) : null;
const marginOn = (cost: number, price: number) =>
  cost > 0 && price > 0 ? (((price - cost) / price) * 100).toFixed(1) : null;
const MOCK_THRESHOLD = 12;
/** Маржа сделки после всех расходов, % (как ERP): один знак; ниже порога, но округляется до него — два знака вниз. */
function dealMargin(purchase: number, client: number, charges?: { revenue: number; cost: number }) {
  const revenue = client + (charges?.revenue ?? 0);
  if (revenue <= 0) return { text: null, below: false };
  const exact = ((revenue - purchase - (charges?.cost ?? 0)) / revenue) * 100;
  const rounded = Number(exact.toFixed(1));
  const text =
    exact < MOCK_THRESHOLD && rounded >= MOCK_THRESHOLD
      ? (Math.floor(exact * 100) / 100).toFixed(2)
      : exact.toFixed(1);
  return { text, below: exact < MOCK_THRESHOLD };
}
const below = (cost: number, price: number) => {
  const value = marginOn(cost, price);
  return value !== null && Number(value) < MOCK_THRESHOLD;
};
const signed = (line: MockLine) => line.visa !== null && line.visa.zone === zoneOf(line);

/** Курсы мока к суму (РАСЧ-3: себестоимость строки в сумах). */
const MOCK_RATES: Record<string, number> = { USD: 12_100 };
/** РАСЧ-3: целевая маржа и шаг округления компании в моке — как в «Продажи». */
export const MOCK_TARGET_MARGIN = 20;
export const MOCK_ROUNDING_STEP = 1000;

function costOf(line: MockLine): number {
  if (line.kind === "service") return (line.crewRate ?? 0) * (line.crewDays ?? 0);
  return line.purchase * (MOCK_RATES[line.currency ?? "UZS"] ?? 1);
}

/** Цена клиенту за единицу: «от маржи» считается сама — себестоимость / (1 − маржа) вверх до шага (как ERP). */
function priceOf(line: MockLine): number {
  if (line.priceMode !== "margin") return line.client;
  const cost = costOf(line);
  if (cost <= 0) return 0;
  const margin = (line.marginPct ?? MOCK_TARGET_MARGIN) / 100;
  return Math.ceil(cost / (1 - margin) / MOCK_ROUNDING_STEP) * MOCK_ROUNDING_STEP;
}

function presentLine(line: MockLine, user: Me, editable: boolean): CalcLine {
  const held = fields(user);
  const cost = held.has("cost_margin");
  const kind = lineKind(line);
  const zone = zoneOf(line);
  const unit = costOf(line);
  // Себестоимость строки — `cost_margin` или держателю зоны строки; наценка — только `cost_margin`; цены партнёра —
  // `supplier_prices` или держателю зоны товаров (решения по Q-D2-1-2 и Q-D2-1-4).
  const zoneCost = cost || canZone(user, zone);
  const offers = held.has("supplier_prices") || canZone(user, "goods");
  return {
    id: String(line.id),
    name: line.name,
    article: line.article,
    product_id: line.productId === null ? null : String(line.productId),
    product_name: line.productId === null ? null : (line.cardName ?? line.name),
    match_mismatch: line.cardName ? mismatches(line.name, line.cardName) : [],
    // ERP заводит строке без позиции каталога карточку-черновик (ADR-0027); мок показывает такую строку черновиком.
    // Строка с подсказкой похожей позиции (СЦ-10) черновика не получает, пока человек не решит.
    product_draft: line.productId === null && !line.catalogHint,
    catalog_hint:
      line.productId === null && line.catalogHint
        ? {
            id: String(line.catalogHint.id),
            name: line.catalogHint.name,
            mismatch: mismatches(line.name, line.catalogHint.name),
          }
        : null,
    item:
      line.productId === null
        ? null
        : itemRefOf(
            line.productId,
            line.cardName ?? line.name,
            kind === "service" ? "service" : "goods",
          ),
    kind,
    zone,
    group: GROUP[kind],
    quantity: line.quantity,
    unit: line.unit,
    unit_code: line.unitCode ?? null,
    stock:
      line.kind === "service"
        ? { on_hand: null, free: null, cell: null, reserved: null }
        : line.productId === null
          ? // Черновик карточки (ADR-0027): на складе его нет, остаток — ноль.
            { on_hand: line.onHand ?? 0, free: null, cell: null, reserved: null }
          : (() => {
              const info = stockInfo(line);
              return {
                on_hand: info.onHand,
                free: info.free,
                cell: info.cell,
                reserved: info.reserved,
              };
            })(),
    supplier: line.supplier
      ? {
          name: line.supplier.name,
          lead_days: line.supplier.leadDays,
          min_order_qty: line.supplier.minOrderQty,
          price_valid_until: line.supplier.validUntil,
          ...(offers
            ? {
                offer_price: line.supplier.offerPrice,
                offer_currency: line.partner?.options[0]?.currency ?? "UZS",
              }
            : {}),
        }
      : null,
    partner_price:
      offers && line.partner && zone === "goods"
        ? (() => {
            const options = line.partner.options.map((o) => ({
              offer_id: String(o.id),
              supplier: o.supplier,
              price: money(o.price),
              currency: o.currency,
              price_date: o.priceDate,
              valid_until: o.validUntil,
              freshness: o.freshness,
              chosen: o.id === line.partner?.offerId,
              fit_reason: o.fitReason ?? null,
            }));
            return {
              source: options.find((o) => o.chosen) ?? null,
              options,
              expired: line.partner.expired
                ? {
                    supplier: line.partner.expired.supplier,
                    valid_until: line.partner.expired.validUntil,
                  }
                : null,
              can_request: options.every((o) => o.fit_reason !== null),
            };
          })()
        : null,
    lead_days: line.leadDays,
    crew_rate: zoneCost && line.crewRate !== null ? money(line.crewRate) : null,
    crew_days: zoneCost && line.crewDays !== null ? line.crewDays.toFixed(1) : null,
    client_price: money(priceOf(line)),
    price_mode: line.priceMode ?? "legacy",
    ...(zoneCost
      ? {
          purchase_price: zone === "goods" ? money(line.purchase) : null,
          purchase_currency: line.currency ?? "UZS",
          cost: money(unit),
        }
      : {}),
    ...(cost
      ? {
          margin_target_pct: line.priceMode
            ? (line.marginPct ?? MOCK_TARGET_MARGIN).toFixed(1)
            : null,
          markup_pct: markup(unit, priceOf(line)),
          margin_pct: marginOn(unit, priceOf(line)),
          margin_below: below(unit, priceOf(line)),
        }
      : {}),
    visa: signed(line) && line.visa ? { by: line.visa.by, at: line.visa.at } : null,
    can_edit: editable && canZone(user, zone),
  };
}

function groups(calc: MockCalc) {
  const out = {
    stock: { state: "none" as CalcVisaState, total: 0, signed: 0, by: [] as string[] },
    supply: { state: "none" as CalcVisaState, total: 0, signed: 0, by: [] as string[] },
    engineer: { state: "none" as CalcVisaState, total: 0, signed: 0, by: [] as string[] },
  };
  for (const line of calc.lines) {
    const group = out[GROUP[lineKind(line)]];
    group.total += 1;
    if (signed(line) && line.visa) {
      group.signed += 1;
      if (!group.by.includes(line.visa.by)) group.by.push(line.visa.by);
    }
  }
  for (const group of Object.values(out)) {
    if (group.total) group.state = group.signed === group.total ? "done" : "waiting";
  }
  return out;
}

/** Клиент отклонил КП, заявка в расчёте — «Новая версия КП» или «Отказ по заявке» (D26G-3, как ERP `_can_revise`). */
const canRevise = (calc: MockCalc) =>
  calc.state === "rejected" && calc.rejectedBy === "client" && calc.stage === "CALCULATION";

/** Справочник причин «Закрыть заявку» (ERP `request-close-reasons`, ЛХ-2). */
const CLOSE_REASONS = [
  {
    code: "ERROR",
    ru: "Оформлена по ошибке",
    uz: "Xato rasmiylaştirilgan",
    en: "Created by mistake",
    comment: false,
    afterQuote: false,
    preselect: false,
  },
  {
    code: "DUPLICATE",
    ru: "Дубль",
    uz: "Dublikat",
    en: "Duplicate",
    comment: false,
    afterQuote: false,
    preselect: false,
  },
  {
    code: "TEST",
    ru: "Тест",
    uz: "Test",
    en: "Test",
    comment: false,
    afterQuote: false,
    preselect: false,
  },
  {
    code: "CHANGED_MIND",
    ru: "Клиент передумал",
    uz: "Mijoz fikrini özgartirdi",
    en: "Client changed their mind",
    comment: false,
    afterQuote: true,
    preselect: true,
  },
  {
    code: "NO_REPLY",
    ru: "Клиент не отвечает",
    uz: "Mijoz javob bermayapti",
    en: "Client does not reply",
    comment: false,
    afterQuote: true,
    preselect: false,
  },
  {
    code: "OTHER",
    ru: "Другое — комментарий",
    uz: "Boşqa — izoh",
    en: "Other — comment",
    comment: true,
    afterQuote: true,
    preselect: false,
  },
] as const;

/** Черновик заявки без задания расчёта — как после передачи лида (ЛХ-2): карточка и «Закрыть заявку». */
const DRAFT = {
  number: "ЗВ-2026-120",
  title: "Передача из CRM: насосы для ремонта цеха",
  client: "ООО «Демо-Трейд»",
  text: "Клиент просит цену на 40 т насосов и срок поставки на склад.",
  items: [
    { text: "Насос центробежный Н65", quantity: "30.000", unit: "шт." },
    { text: "Муфта соединительная", quantity: "10.000", unit: "шт." },
  ],
};
let draftClosed: { reason: string; comment: string } | null = null;
/** IMP-2E: заявка без расчёта ждёт клиента CRM, а не резолюции (ставит e2e через `__mock/calc-crm-wait`); по умолчанию — резолюции. */
let draftCrmWait: CalcRequestRow["crm_wait"] = null;

type MockCard = ReturnType<typeof cardOfCalc> & { waiting?: CalcWaiting | null };

function cardOfCalc(calc: MockCalc, user: Me) {
  const sheet = present(calc, user);
  return {
    number: sheet.number,
    request_number: sheet.request_number ?? null,
    title: sheet.title,
    client: sheet.client,
    step: sheet.step,
    path: sheet.path,
    has_task: true,
    crm_wait: null as CalcRequestRow["crm_wait"],
    request: sheet.request,
    close: sheet.close,
    contact: contactOf(sheet.close?.allowed === true),
    executor: executorOf(sheet.number, calc.manager),
    can_hand_over: sheet.close?.allowed === true,
  };
}

/** Контакт заявки демо-мира (REQ-CONTACT): клиент 1003; удалён, пока стоит `rt.mock.recipient-archived`. */
const CONTACT_NAMES: Record<string, string> = {
  "31": "Алия Демо",
  "32": "Игорь Демо",
  "33": "Мария Тестова",
};

function contactOf(canChange: boolean) {
  const store = typeof sessionStorage === "undefined" ? null : sessionStorage;
  const archived = (store?.getItem("rt.mock.recipient-archived") ?? "") !== "";
  const id = archived ? "31" : (store?.getItem("rt.mock.request-contact") ?? "31");
  return {
    id,
    name: CONTACT_NAMES[id] ?? "",
    is_archived: archived,
    company_id: "1003",
    can_change: canChange,
  };
}

function cardOfDraft(user: Me): MockCard {
  return {
    number: DRAFT.number,
    request_number: null,
    title: DRAFT.title,
    client: DRAFT.client,
    step: draftClosed ? "LOST" : "REQUEST",
    path: `/erp/calc/${encodeURIComponent(DRAFT.number)}`,
    has_task: false,
    crm_wait: draftCrmWait,
    request: { text: DRAFT.text, lines: DRAFT.items.length, items: DRAFT.items, files: [] },
    close: {
      allowed: !draftClosed && level(user, "erp.calc") === "full",
      quote_sent: false,
      reason: draftClosed?.reason ?? null,
      comment: draftClosed?.comment ?? null,
    },
    // Резолюция директора: человека в ERP нет, сервер называет тех, кто её накладывает (WAY-OUT)
    waiting:
      draftClosed || draftCrmWait
        ? null
        : {
            step: "resolution",
            holders: [],
            missing_zones: [],
            since: "2026-10-20T09:00:00+05:00",
            last_reminded_at: null,
            remind_available_at: null,
            remindable: false,
            who_can: [{ name: "Дарья Директорова", position: "Директор" }],
          },
    contact: contactOf(!draftClosed && level(user, "erp.calc") === "full"),
    executor: executorOf(DRAFT.number, "Мария Продавцова"),
    can_hand_over: !draftClosed && level(user, "erp.calc") === "full",
  };
}

const isDraft = (number: string) => decodeURIComponent(number) === DRAFT.number;

/** КП уже было у клиента (как ERP `quote_sent_to_client`): шаг «КП» или отклонено клиентом. */
const quoteSent = (calc: MockCalc) =>
  calc.stage === "QUOTE" || (calc.state === "rejected" && calc.rejectedBy === "client");

const editableOf = (calc: MockCalc) =>
  calc.started && (calc.state === "in_progress" || calc.state === "returned");

/** Умолчания компании мока для нового КП (как ERP `apply_company_quote_defaults`). */
/** Текст вида «КП» компании на трёх языках (образец платформы) — пока в этом КП текст не правили. */
const COVER_TEXT_TEMPLATE = {
  ru: "ООО «Демо Трейд» благодарит Вас за проявленный интерес к нашей продукции и услугам.\nВ ответ на Ваш запрос предлагаем следующие позиции:",
  uz: "ООО «Демо Трейд» mahsulot va xizmatlarimizga bildirgan qiziqişingiz uçun Sizga minnatdorçilik bildiradi.\nSizning sörovingiz böyiça quyidagi pozitsiyalarni taklif etamiz:",
  en: "ООО «Демо Трейд» thanks you for your interest in our products and services.\nIn response to your inquiry, we offer the following items:",
};

const DEFAULT_TERMS = {
  cover_text: COVER_TEXT_TEMPLATE,
  cover_text_edited: [] as ("ru" | "uz" | "en")[],
  payment_terms: "100% предоплата",
  // Сервер не принимает условия с прошедшей датой: срок всегда впереди.
  valid_until: "2036-12-31",
  delivery_days: null,
  delivery_note: null,
};

/** Правка текста этого КП по языкам: непустой текст — только в этом КП, пустой возвращает текст вида «КП». */
function coverAfterEdit(
  current: { cover_text?: Record<string, string>; cover_text_edited?: ("ru" | "uz" | "en")[] },
  edit: CalcTermsPatch["cover_text"],
) {
  const texts: Record<string, string> = { ...COVER_TEXT_TEMPLATE, ...current.cover_text };
  const edited = new Set(current.cover_text_edited ?? []);
  for (const [lang, value] of Object.entries(edit ?? {}) as ["ru" | "uz" | "en", string][]) {
    if (value.trim()) {
      texts[lang] = value.trim();
      edited.add(lang);
    } else {
      texts[lang] = COVER_TEXT_TEMPLATE[lang];
      edited.delete(lang);
    }
  }
  return { cover_text: texts, cover_text_edited: [...edited] };
}

function termsOf(calc: MockCalc): CalcTerms {
  const lines = calc.lines.filter((line) => zoneOf(line) === "goods").map((l) => l.leadDays ?? 0);
  return { ...(calc.terms ?? DEFAULT_TERMS), delivery_days_lines: Math.max(0, ...lines) };
}

const REMIND_MS = 3_600_000;

/** «Сейчас ждём» (REQ-WAITING), как ERP `calc_waiting.current`: визы строк у исполнителей зон, кроме самого ответственного. */
function waitingOf(calc: MockCalc, user: Me, now = Date.now()): CalcWaiting | null {
  if (!calc.started || calc.stage !== "CALCULATION" || calc.state !== "in_progress") return null;
  const zones = new Set(calc.lines.filter((line) => !signed(line)).map(zoneOf));
  if (zones.size === 0) return null;
  const named = calc.assignees.filter((a) => a.zone !== "payment_terms" && zones.has(a.zone));
  const holders = named
    .filter((a) => a.name !== null && a.name !== calc.manager)
    .map((a, index) => ({
      crm_user_id: 100 + index,
      name: a.name,
      zone: a.zone as "goods" | "services",
    }));
  const covered = new Set(named.filter((a) => a.name !== null).map((a) => a.zone));
  const missing = [...zones].filter((zone) => !covered.has(zone));
  if (holders.length === 0 && missing.length === 0) return null;
  const until = calc.remindedAt ? Date.parse(calc.remindedAt) + REMIND_MS : null;
  const open = until === null || until <= now;
  return {
    step: "calc",
    holders,
    missing_zones: missing,
    since: calc.decidedAt,
    last_reminded_at: calc.remindedAt ?? null,
    remind_available_at: until === null || open ? null : new Date(until).toISOString(),
    remindable: user.name === calc.manager && holders.length > 0,
  };
}

/** Кто в демо-мире называет исполнителя зоны (`deal.assign` ERP). */
const ASSIGNERS = ["director@demo.example", "supply@demo.example", "all@demo.example"];

/** ZONE-EXEC-1, как ERP `calc_zone_executor`: зона ждёт исполнителя и что с этим может сделать сотрудник. */
function executorFlags(
  calc: MockCalc,
  user: Me,
  zone: "goods" | "services",
  assignee: string | null,
) {
  const needed = calc.lines.length === 0 || calc.lines.some((line) => zoneOf(line) === zone);
  const rows = calc.lines.filter((line) => zoneOf(line) === zone);
  const done = rows.length > 0 && rows.every(signed);
  const awaits = calc.stage === "CALCULATION" && assignee === null && needed && !done;
  return {
    awaits_executor: awaits,
    can_take: awaits && canZone(user, zone),
    can_assign: awaits && ASSIGNERS.includes(user.email),
  };
}

function present(calc: MockCalc, user: Me): CalcSheet {
  const held = fields(user);
  const cost = held.has("cost_margin");
  const editable = editableOf(calc);
  const lines = calc.lines.map((line) => presentLine(line, user, editable));
  const purchase = calc.lines.reduce((sum, line) => sum + costOf(line) * line.quantity, 0);
  const client = calc.lines.reduce((sum, line) => sum + priceOf(line) * line.quantity, 0);
  const deal = dealMargin(purchase, client, calc.charges);
  const missing = lines.filter((line) => line.visa === null).length;
  const blocker = !calc.started
    ? "not_started"
    : calc.stage !== "CALCULATION" && calc.state !== "approved" && calc.state !== "rejected"
      ? "not_in_calculation"
      : !editable
        ? "not_draft"
        : lines.length === 0
          ? "no_lines"
          : missing
            ? "visas_missing"
            : null;
  const path = `/erp/calc/${encodeURIComponent(calc.number)}`;
  return {
    number: calc.number,
    request_number: calc.requestNumber ?? null,
    title: calc.title,
    client: calc.client,
    step: calc.stage,
    path,
    task: {
      // РЕЗ-1: расчёт без резолюции — письма нет (флаг мока `rt-pf-mock-no-resolution`)
      letter_number: mockFlag(NO_RESOLUTION) ? "" : calc.letterNumber,
      letter_subject: calc.letterSubject,
      resolution_text: mockFlag(NO_RESOLUTION) ? "" : calc.resolution,
      decided_at: calc.decidedAt,
      decided_by: mockFlag(NO_RESOLUTION) ? null : calc.decidedBy,
      due: calc.due,
      ...(cost ? { min_margin_pct: calc.minMargin } : {}),
      assignees: calc.assignees,
      zones: (["goods", "services"] as const).map((zone) => {
        const assignee = calc.assignees.find((a) => a.zone === zone)?.name ?? null;
        return {
          zone,
          assignee,
          free: assignee === null,
          can_act: canZone(user, zone),
          who_can: ZONE_HOLDERS[zone],
          ...executorFlags(calc, user, zone, assignee),
        };
      }),
    },
    request: {
      text: calc.requestText,
      lines: calc.requestLines,
      // РЕЗ-1: без резолюции файл письма клиента ещё загружается (флаг `rt-pf-mock-no-resolution`)
      files: mockFlag(NO_RESOLUTION) ? [] : (calc.requestFiles ?? []),
      files_pending: mockFlag(NO_RESOLUTION),
      crm_client_id: CRM_CLIENT_ID,
    },
    quote: calc.started
      ? {
          number: calc.quoteNumber,
          version: calc.version ?? 1,
          state: calc.state,
          quote_state: calc.state === "approved" ? (calc.quoteState ?? null) : null,
          director_comment: calc.directorComment,
          rejected_by: calc.state === "rejected" ? (calc.rejectedBy ?? "director") : null,
          reject_reason: calc.state === "rejected" ? (calc.rejectReason ?? null) : null,
          can_revise: canRevise(calc) && level(user, "erp.calc") === "full",
          vat_rate: "12.00",
          terms: termsOf(calc),
        }
      : null,
    lines,
    totals: {
      client: money(client),
      ...(cost
        ? {
            purchase: money(purchase),
            markup_pct: markup(purchase, client),
            margin_pct: marginOn(purchase, client),
            deal_margin_pct: deal.text,
            threshold_pct: MOCK_THRESHOLD.toFixed(1),
            target_pct: MOCK_TARGET_MARGIN.toFixed(1),
            rounding_step: String(MOCK_ROUNDING_STEP),
            margin_below: deal.below,
          }
        : {}),
      vat_included: false,
    },
    visas: groups(calc),
    waiting: waitingOf(calc, user),
    ready: { allowed: blocker === null, blocker, missing },
    close: {
      allowed: calc.stage !== "LOST" && level(user, "erp.calc") === "full",
      quote_sent: quoteSent(calc),
      reason: calc.closeReason ?? null,
      comment: calc.closeComment ?? null,
    },
    rights: {
      goods: canZone(user, "goods"),
      services: canZone(user, "services"),
      build: level(user, "erp.calc") === "full",
      cost,
      stock: level(user, "erp.stock") === "full",
    },
  };
}

/** Строка «Моих задач» мока: строка BFF и то, что BFF берёт из ERP (кто отклонил КП и почему). */
export type MockCalcRow = Omit<CalcRequestRow, "due"> & {
  /** у «Моих задач» срок есть всегда: заявка без задания расчёта в них не попадает */
  due: string;
  rejectedBy: "client" | "director" | null;
  rejectReason: string | null;
  /** Зоны сотрудника, как `my_zones` ERP: исполнитель зоны или держатель права свободной нужной зоны (RESP-CALC-HOME) */
  myZones: { zone: "goods" | "services"; kind: "assigned" | "free"; can_take?: boolean }[];
};

/** Клиент CRM компании заявки: «Создать по образцу» открывает форму на нём (ЗАЯВ-1) */
const CRM_CLIENT_ID = 3;

function row(calc: MockCalc): CalcRequestRow {
  const g = groups(calc);
  return {
    number: calc.number,
    request_number: calc.requestNumber ?? null,
    title: calc.title,
    client: calc.client,
    step: calc.stage,
    state: calc.started ? calc.state : "not_started",
    due: calc.due,
    letter_number: calc.letterNumber,
    lines: calc.lines.length,
    visas: { stock: g.stock.state, supply: g.supply.state, engineer: g.engineer.state },
    responsible: calc.manager,
    assignees: calc.assignees,
    path: `/erp/calc/${encodeURIComponent(calc.number)}`,
    crm_client_id: CRM_CLIENT_ID,
    ...(calc.testCompany ? { is_test: true } : {}),
  };
}

function find(calcs: MockCalc[], number: string): MockCalc | undefined {
  return calcs.find((c) => c.number === decodeURIComponent(number));
}

/** Строка расчёта по номеру заявки и id: для запроса цены и склада (D2-2). */
export function lookupCalcLine(
  number: string,
  lineId: number,
): {
  name: string;
  article: string;
  quantity: number;
  unit: string;
  productId: number | null;
  client: string;
  kind: string;
  /** Закупка за единицу в сумах (из расчёта); 0 — цены нет */
  unitCost: number;
  /** Строка взята по цене партнёра (предложение выбрано) */
  offered: boolean;
  offerValidUntil: string | null;
} | null {
  const calc = find(read(), number);
  const line = calc?.lines.find((l) => l.id === lineId);
  return calc && line
    ? {
        name: line.name,
        article: line.article,
        quantity: line.quantity,
        unit: line.unit,
        productId: line.productId,
        client: calc.client,
        kind: line.kind,
        unitCost: costOf(line),
        offered: line.partner?.offerId != null,
        offerValidUntil: line.supplier?.validUntil ?? null,
      }
    : null;
}

/**
 * Черновик версии +1, как ERP `_open_new_version`: старая версия остаётся в истории (её карточка в мокe КП), расчёт открыт
 * заново — визы сняты, состояние «в работе», у новой версии нет ни отправки, ни решения клиента. Версии одного КП несут один
 * номер (SPEC-v3 §2.2): «КП-2026/119, версия 2». Общее для «Новой версии КП», «Отозвать и исправить» и «Исправить» до отправки.
 */
function openDraftVersion(calc: MockCalc, from?: { number: string | null; version: number }): void {
  // КП, которое правят, уже есть в расчёте: расчёт начат, версия +1 от версии карточки
  calc.started = true;
  calc.quoteNumber ??= from?.number ?? null;
  calc.version = (from?.version ?? calc.version ?? 1) + 1;
  calc.state = "in_progress";
  calc.stage = "CALCULATION";
  calc.quoteState = null;
  calc.rejectedBy = null;
  calc.rejectReason = null;
  calc.lines = calc.lines.map((line) => ({ ...line, visa: null }));
}

/** Для моков КП: открыть черновик версии +1 в расчёте заявки; `false`, если расчёта по номеру нет. */
export function reopenCalcAsDraft(
  number: string,
  from: { number: string | null; version: number },
): boolean {
  const calcs = read();
  const calc = find(calcs, number);
  if (!calc) return false;
  openDraftVersion(calc, from);
  write(calcs);
  return true;
}

/** Расчёт по номеру заявки для сотрудника — ответ `PUT|DELETE …/lines/{id}/reserve` (мок склада). */
export function calcSheetByNumber(number: string, user: Me): CalcSheet | null {
  const calc = find(read(), number);
  return calc ? present(calc, user) : null;
}

/** Номера строк-товаров расчёта: резерв и склад привязываются к ним. */
export function calcLineIds(number: string): number[] {
  return find(read(), number)?.lines.map((l) => l.id) ?? [];
}

const notFound = () =>
  failure(404, "NOT_FOUND", "Заявки нет среди заявок с заданием расчёта.", {
    source: "erp",
    reason: "calc_task_not_found",
  });

export const conflict = (reason: string, message: string, extra: Record<string, unknown> = {}) =>
  failure(409, "CONFLICT", message, { source: "erp", reason, ...extra });

let nextId = 900;
const jobs = new Map<string, number>();

/** Сотрудник «вида» для «Мои расчёты»: исполнитель зоны по имени из демо-сотрудников. */
function mine(calc: MockCalc, user: Me): boolean {
  return calc.assignees.some((a) => a.name !== null && a.name === user.name);
}

/**
 * «Мои задачи» (D2-8): мои задания на расчёт в стадии расчёта — как ERP `GET /calc/tasks/?mine=1` для BFF. Строки очереди из
 * них строит `erpWork.ts` по тем же правилам, что BFF (`feeds/erp_work.py`).
 */
export function myCalcRows(
  userName: string,
  held: readonly ("goods" | "services")[] = [],
): MockCalcRow[] {
  return read()
    .filter((calc) => calc.stage === "CALCULATION" && !calc.testCompany)
    .flatMap((calc): MockCalcRow[] => {
      const named = calc.assignees.filter((a) => a.zone !== "payment_terms" && a.name !== null);
      const zones: MockCalcRow["myZones"] = named
        .filter((a) => a.name === userName)
        .map((a) => ({ zone: a.zone as "goods" | "services", kind: "assigned" as const }));
      // зона нужна, если в ней есть строки (без строк — обе); свободна, если её никто не ведёт
      const needed = new Set(calc.lines.length ? calc.lines.map(zoneOf) : ["goods", "services"]);
      for (const zone of held) {
        if (needed.has(zone) && !named.some((a) => a.zone === zone)) {
          const rows = calc.lines.filter((line) => zoneOf(line) === zone);
          zones.push({ zone, kind: "free", can_take: !(rows.length && rows.every(signed)) });
        }
      }
      if (zones.length === 0) return [];
      return [
        {
          ...row(calc),
          due: calc.due,
          rejectedBy: calc.state === "rejected" ? (calc.rejectedBy ?? "director") : null,
          rejectReason: calc.state === "rejected" ? (calc.rejectReason ?? null) : null,
          myZones: zones,
        },
      ];
    });
}

/** Заявка без задания расчёта (ждёт резолюции директора): в реестре — без срока, закрытая уходит во вкладку «Закрытые». */
function waitingRow(): CalcRequestRow {
  return {
    number: DRAFT.number,
    title: DRAFT.title,
    client: DRAFT.client,
    step: draftClosed ? "LOST" : "REQUEST",
    state: "not_started",
    crm_wait: draftCrmWait,
    due: null,
    letter_number: "",
    lines: DRAFT.items.length,
    visas: { stock: "none", supply: "none", engineer: "none" },
    responsible: null,
    assignees: [],
    path: `/erp/calc/${encodeURIComponent(DRAFT.number)}`,
  };
}

/** Число «В работе · Мои» реестра заявок — то, что считает пункт меню «Заявки» (`my_requests` BFF). */
export function myRequestsCount(): number {
  const user = me();
  if (!user) return 0;
  return read()
    .filter((calc) => calc.stage === "CALCULATION")
    .filter((calc) => !calc.testCompany || readProfile(user.id).showTest === true)
    .filter((calc) => mine(calc, user)).length;
}

export const erpCalcHandlers = [
  http.get("*/api/v1/erp/calc/requests", ({ request }) => {
    const held = guard("erp.calc", "read");
    if ("error" in held) return held.error;
    const query = new URL(request.url).searchParams;
    const onlyMine = query.get("mine") === "true";
    const state = query.get("state") ?? "open";
    const needle = (query.get("q") ?? "").trim().toLowerCase();
    const limit = Number(query.get("limit") ?? 50);
    const offset = Number(query.get("offset") ?? 0);
    const all = read()
      .filter((calc) =>
        state === "open"
          ? calc.stage === "CALCULATION"
          : state === "closed"
            ? calc.stage !== "CALCULATION"
            : true,
      )
      .filter((calc) => !calc.testCompany || readProfile(held.user.id).showTest === true)
      .filter((calc) => !onlyMine || mine(calc, held.user))
      .filter(
        (calc) =>
          !needle ||
          [calc.number, calc.client, calc.title, calc.letterNumber, calc.requestText]
            .join(" ")
            .toLowerCase()
            .includes(needle),
      )
      .sort((a, b) =>
        state === "open" ? a.due.localeCompare(b.due) : b.number.localeCompare(a.number),
      );
    const waiting =
      onlyMine || (draftClosed ? state === "open" : state === "closed") ? [] : [waitingRow()];
    const found = waiting.filter(
      (item) =>
        !needle || [item.number, item.client, item.title].join(" ").toLowerCase().includes(needle),
    );
    const rows = [...found, ...all.map(row)];
    return HttpResponse.json<CalcRequestList>({
      items: rows.slice(offset, offset + limit),
      total: rows.length,
    });
  }),

  http.get("*/api/v1/erp/calc/catalog", ({ request }) => {
    const held = guard("erp.calc", "read");
    if ("error" in held) return held.error;
    const asked = new URL(request.url).searchParams.get("asked") ?? "";
    const words = (new URL(request.url).searchParams.get("q") ?? "")
      .toLowerCase()
      .split(/\s+/)
      .filter(Boolean);
    const items = CATALOG.filter((item) =>
      words.every((w) => `${item.name} ${item.article}`.toLowerCase().includes(w)),
    ).map((item) => ({
      id: String(item.id),
      name: item.name,
      article: item.article,
      kind: item.kind,
      on_hand: item.onHand,
      supplier_name: item.supplierName,
      lead_days: item.leadDays,
      mismatch: asked ? mismatches(asked, item.name) : [],
    }));
    return HttpResponse.json<CalcCatalogPage>({ items: words.length ? items : [] });
  }),

  http.get("*/api/v1/erp/calc-jobs/:job", ({ params }) => {
    const held = guard("erp.calc", "full");
    if ("error" in held) return held.error;
    const job = String(params["job"]);
    const polls = jobs.get(job);
    if (polls === undefined) return failure(404, "NOT_FOUND", "Разбор не найден.");
    jobs.set(job, polls + 1);
    if (polls < 1) return HttpResponse.json<CalcParseResult>({ status: "pending", lines: [] });
    return HttpResponse.json<CalcParseResult>({
      status: "done",
      lines: PARSE_PROPOSAL,
      recognized: PARSE_PROPOSAL.length,
      truncated: false,
    });
  }),

  http.get("*/api/v1/erp/calc/:number", ({ params }) => {
    const held = guard("erp.calc", "read");
    if ("error" in held) return held.error;
    const calc = find(read(), String(params["number"]));
    return calc ? HttpResponse.json<CalcSheet>(present(calc, held.user)) : notFound();
  }),

  http.get("*/api/v1/erp/calc/:number/request-files/:fileId", ({ params }) => {
    const held = guard("erp.calc", "read");
    if ("error" in held) return held.error;
    const calc = find(read(), String(params["number"]));
    const file = calc?.requestFiles?.find((f) => String(f.id) === String(params["fileId"]));
    if (!file) return notFound();
    return new HttpResponse("демо-файл заявки", {
      headers: {
        "content-type": "application/octet-stream",
        "content-disposition": `attachment; filename*=UTF-8''${encodeURIComponent(file.name)}`,
      },
    });
  }),

  http.post("*/api/v1/erp/calc/:number/start", ({ params }) => {
    const held = guard("erp.calc", "full");
    if ("error" in held) return held.error;
    const calcs = read();
    const calc = find(calcs, String(params["number"]));
    if (!calc) return notFound();
    calc.started = true;
    write(calcs);
    return HttpResponse.json<CalcSheet>(present(calc, held.user));
  }),

  // План 1.5: «Как в прошлой заявке». В демо у клиентов по одной заявке — прошлыми считаются другие расчёты со строками.
  http.get("*/api/v1/erp/calc/:number/previous", ({ params }) => {
    const held = guard("erp.calc", "full");
    if ("error" in held) return held.error;
    const calcs = read();
    const calc = find(calcs, String(params["number"]));
    if (!calc) return notFound();
    return HttpResponse.json<CalcPreviousPage>({
      items: calcs
        .filter((other) => other.number !== calc.number && other.lines.length > 0)
        .map((other) => ({
          number: other.number,
          title: other.title,
          created_at: other.decidedAt,
          lines: other.lines.length,
          names: other.lines.slice(0, 3).map((line) => line.name),
        })),
    });
  }),

  http.post("*/api/v1/erp/calc/:number/copy", async ({ params, request }) => {
    const held = guard("erp.calc", "full");
    if ("error" in held) return held.error;
    const body = (await request.json()) as CalcCopyIn;
    const calcs = read();
    const calc = find(calcs, String(params["number"]));
    const source = calcs.find(
      (other) => other.number === body.source && other.number !== calc?.number,
    );
    if (!calc || !source) return notFound();
    const mine = source.lines.filter((line) =>
      canZone(held.user, line.kind === "service" ? "services" : "goods"),
    );
    calc.started = true;
    for (const line of mine) {
      const product = CATALOG.find((p) => p.id === line.productId);
      nextId += 1;
      calc.lines.push({
        ...line,
        id: nextId,
        purchase: product?.purchase ?? line.purchase,
        client: 0,
        priceMode: "margin",
        visa: null,
      });
    }
    write(calcs);
    return HttpResponse.json<CalcCopyResult>(
      { sheet: present(calc, held.user), skipped: source.lines.length - mine.length },
      { status: 201 },
    );
  }),

  http.post("*/api/v1/erp/calc/:number/lines", async ({ params, request }) => {
    const held = guard("erp.calc", "full");
    if ("error" in held) return held.error;
    const body = (await request.json()) as CalcLinesIn;
    const calcs = read();
    const calc = find(calcs, String(params["number"]));
    if (!calc) return notFound();
    for (const item of body.lines) {
      const product = CATALOG.find((p) => String(p.id) === item.product_id);
      const kind = product ? product.kind : item.kind === "service" ? "service" : "goods";
      if (!canZone(held.user, kind === "service" ? "services" : "goods")) {
        return forbidden(kind === "service" ? "erp.calc.services" : "erp.calc.goods", "full");
      }
    }
    calc.started = true;
    const added: ImportLink[] = [];
    for (const item of body.lines) {
      const product = CATALOG.find((p) => String(p.id) === item.product_id);
      const kind = product ? product.kind : item.kind === "service" ? "service" : "goods";
      nextId += 1;
      const name = item.name || product?.name || "Позиция";
      added.push({
        domain: "erp",
        record_type: "request_line",
        record_id: String(nextId),
        count: 1,
        label: name,
        parent_ref: calc.number,
      });
      const similar = product ? null : similarCard(name);
      calc.lines.push({
        id: nextId,
        name,
        article: item.article ?? product?.article ?? "",
        productId: product ? product.id : null,
        catalogHint: similar ? { id: similar.id, name: similar.name } : null,
        kind,
        quantity: item.quantity ?? 1,
        unit: item.unit_code ? (UNIT_NAMES[item.unit_code] ?? item.unit ?? "") : (item.unit ?? ""),
        ...(item.unit_code ? { unitCode: item.unit_code } : {}),
        onHand: product ? product.onHand : null,
        supplier: null,
        leadDays: product?.leadDays ?? null,
        purchase: product?.purchase ?? 0,
        crewRate: null,
        crewDays: null,
        client: 0,
        priceMode: "margin",
        visa: null,
      });
    }
    write(calcs);
    applyLegacyImport(body.import_id, "request", added);
    return HttpResponse.json<CalcSheet>(present(calc, held.user));
  }),

  http.patch("*/api/v1/erp/calc/:number/lines/:line", async ({ params, request }) => {
    const user = me();
    if (!user) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
    if (!canZone(user, "goods") && !canZone(user, "services")) {
      return forbidden("erp.calc.goods", "full");
    }
    const patch = (await request.json()) as CalcLinePatch;
    if (
      (patch.purchase_price !== undefined || patch.purchase_currency !== undefined) &&
      !fields(user).has("cost_margin")
    ) {
      return failure(
        422,
        "VALIDATION_FAILED",
        "Закупку правит сотрудник с доступом к себестоимости.",
        {
          reason: "cost_forbidden",
          fields: ["purchase_price"],
        },
      );
    }
    const calcs = read();
    const calc = find(calcs, String(params["number"]));
    if (!calc) return notFound();
    if (!editableOf(calc)) {
      return conflict("quote_not_draft", "Расчёт уже у директора: строки не правятся.");
    }
    const line = calc.lines.find((l) => String(l.id) === String(params["line"]));
    if (!line) return failure(404, "NOT_FOUND", "Строки нет.", { source: "erp" });
    if (!canZone(user, zoneOf(line))) {
      return failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.", {
        source: "erp",
        reason: "zone_not_permitted",
      });
    }
    if (patch.quantity !== undefined) line.quantity = patch.quantity;
    if (patch.unit_code) {
      // Единица из справочника (ADR-0027 п. 10): код и русское название, как у ERP
      const unit = UNIT_NAMES[patch.unit_code];
      if (!unit) return failure(400, "VALIDATION_FAILED", "Нет такой единицы.", { source: "erp" });
      line.unitCode = patch.unit_code;
      line.unit = unit;
    }
    if (patch.offer_id !== undefined) {
      const option = line.partner?.options.find((o) => String(o.id) === patch.offer_id);
      if (!option || !line.partner) {
        return conflict("offer_not_available", "Цена партнёра уже не действует.");
      }
      line.partner.offerId = option.id;
      line.purchase = option.price;
      line.currency = option.currency;
    }
    if (patch.purchase_price !== undefined) {
      line.purchase = Number(patch.purchase_price);
      if (line.partner) line.partner.offerId = null;
    }
    if (patch.purchase_currency) line.currency = patch.purchase_currency;
    if (patch.crew_rate !== undefined)
      line.crewRate = patch.crew_rate === null ? null : Number(patch.crew_rate);
    if (patch.crew_days !== undefined)
      line.crewDays = patch.crew_days === null ? null : Number(patch.crew_days);
    // «Выбрать» или «Новая позиция» (СЦ-10): решение принято, подсказка снимается.
    if (patch.product_id !== undefined) line.catalogHint = null;
    if (patch.product_id === null && line.cardName) {
      // «Вернуть слова клиента»: карточка снимается, слова остаются
      delete line.cardName;
      line.productId = null;
    }
    if (patch.product_id !== undefined && patch.product_id !== null) {
      const product = CATALOG.find((p) => String(p.id) === patch.product_id);
      if (product) {
        line.productId = product.id;
        line.cardName = product.name;
        line.article = product.article;
        line.onHand = product.onHand;
        line.leadDays = product.leadDays;
        if (!line.purchase) line.purchase = product.purchase;
      }
    }
    if (
      (patch.margin_pct !== undefined || patch.price_mode !== undefined) &&
      !fields(user).has("cost_margin")
    ) {
      return failure(
        422,
        "VALIDATION_FAILED",
        "Наценку и маржу правит сотрудник с доступом к себестоимости.",
        {
          reason: "cost_forbidden",
          fields: [patch.margin_pct !== undefined ? "margin_pct" : "price_mode"],
        },
      );
    }
    if (patch.margin_pct !== undefined) {
      const margin = Number(patch.margin_pct);
      if (margin < 0 || margin > 95) {
        return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", {
          source: "erp",
          reason: "margin_out_of_range",
          fields: ["margin_pct"],
        });
      }
      line.marginPct = margin;
      line.priceMode = "margin";
    }
    if (patch.price_mode === "margin") line.priceMode = "margin";
    if (patch.markup_pct !== undefined) {
      if (!fields(user).has("cost_margin")) {
        return failure(
          422,
          "VALIDATION_FAILED",
          "Наценку правит сотрудник с доступом к себестоимости.",
          {
            reason: "cost_forbidden",
            fields: ["markup_pct"],
          },
        );
      }
      const cost = costOf(line);
      if (cost <= 0) return conflict("purchase_required", "Сначала укажите закупку.");
      const markupPct = Number(patch.markup_pct);
      if (markupPct < 0 || markupPct > 500) {
        return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", {
          source: "erp",
          reason: "markup_out_of_range",
          fields: ["client_price"],
        });
      }
      // D26G-5: цена из наценки — до сума, как ERP
      line.client = Math.round(cost * (1 + markupPct / 100));
      delete line.priceMode;
    }
    if (patch.client_price !== undefined) {
      const price = Number(patch.client_price);
      const cost = costOf(line);
      if (cost <= 0) return conflict("purchase_required", "Сначала укажите закупку.");
      if (price < cost) {
        return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", {
          source: "erp",
          reason: "client_price_below_cost",
          fields: ["client_price"],
        });
      }
      line.client = price;
      line.priceMode = "manual";
    }
    line.visa = null;
    write(calcs);
    return HttpResponse.json<CalcSheet>(present(calc, user));
  }),

  http.delete("*/api/v1/erp/calc/:number/lines/:line", ({ params }) => {
    const user = me();
    if (!user) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
    const calcs = read();
    const calc = find(calcs, String(params["number"]));
    if (!calc) return notFound();
    const line = calc.lines.find((l) => String(l.id) === String(params["line"]));
    if (!line) return failure(404, "NOT_FOUND", "Строки нет.", { source: "erp" });
    if (!canZone(user, zoneOf(line))) return forbidden("erp.calc.goods", "full");
    calc.lines = calc.lines.filter((l) => l !== line);
    write(calcs);
    return HttpResponse.json<CalcSheet>(present(calc, user));
  }),

  http.post("*/api/v1/erp/calc/:number/lines/:line/visa", ({ params }) => {
    const user = me();
    if (!user) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
    if (!canZone(user, "goods") && !canZone(user, "services")) {
      return forbidden("erp.calc.goods", "full");
    }
    const calcs = read();
    const calc = find(calcs, String(params["number"]));
    if (!calc) return notFound();
    if (!editableOf(calc)) return conflict("quote_not_draft", "Расчёт уже у директора.");
    const line = calc.lines.find((l) => String(l.id) === String(params["line"]));
    if (!line) return failure(404, "NOT_FOUND", "Строки нет.", { source: "erp" });
    if (!canZone(user, zoneOf(line))) {
      return failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.", {
        source: "erp",
        reason: "zone_not_permitted",
      });
    }
    if (line.productId === null && line.catalogHint) {
      return conflict(
        "catalog_match_pending",
        "Сначала выберите позицию каталога или «Новая позиция».",
      );
    }
    if (costOf(line) <= 0 || priceOf(line) <= 0) {
      return conflict("line_incomplete", "Сначала заполните закупку и цену клиенту.");
    }
    line.visa = { by: user.name, at: new Date().toISOString(), zone: zoneOf(line) };
    write(calcs);
    return HttpResponse.json<CalcSheet>(present(calc, user));
  }),

  http.patch("*/api/v1/erp/calc/:number/terms", async ({ params, request }) => {
    const held = guard("erp.calc", "full");
    if ("error" in held) return held.error;
    const calcs = read();
    const calc = find(calcs, String(params["number"]));
    if (!calc) return notFound();
    if (!editableOf(calc)) return conflict("quote_not_draft", "Расчёт уже у директора.");
    const body = (await request.json()) as CalcTermsPatch;
    const today = new Date().toISOString().slice(0, 10);
    if (body.valid_until && body.valid_until < today) {
      return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", {
        source: "erp",
        reason: "valid_until_in_past",
        fields: ["valid_until"],
      });
    }
    const text = (value: string | null | undefined) => (value ? value.trim() || null : null);
    const current = calc.terms ?? DEFAULT_TERMS;
    calc.terms = {
      payment_terms: "payment_terms" in body ? text(body.payment_terms) : current.payment_terms,
      valid_until: "valid_until" in body ? (body.valid_until ?? null) : current.valid_until,
      delivery_days: "delivery_days" in body ? (body.delivery_days ?? null) : current.delivery_days,
      delivery_note: "delivery_note" in body ? text(body.delivery_note) : current.delivery_note,
      ...coverAfterEdit(current, body.cover_text),
    };
    write(calcs);
    return HttpResponse.json<CalcSheet>(present(calc, held.user));
  }),

  http.post("*/api/v1/erp/calc/:number/ready", ({ params }) => {
    const held = guard("erp.calc", "full");
    if ("error" in held) return held.error;
    const calcs = read();
    const calc = find(calcs, String(params["number"]));
    if (!calc) return notFound();
    if (!editableOf(calc)) return conflict("quote_not_draft", "Расчёт уже у директора.");
    const missing = calc.lines.filter((line) => !signed(line)).length;
    if (calc.lines.length === 0) return conflict("no_lines", "Добавьте строки.");
    if (missing) {
      return conflict(
        "visas_missing",
        "Не все строки подтверждены: «Расчёт готов» станет доступна после виз всех строк.",
        { missing },
      );
    }
    // D26G-2: повторная отправка после возврата — новая версия КП (как ERP `request_director_approval`)
    if (calc.state === "returned") calc.version = (calc.version ?? 1) + 1;
    calc.state = "at_director";
    calc.quoteNumber ??= "КП-2026/115";
    write(calcs);
    return HttpResponse.json<CalcSheet>(present(calc, held.user));
  }),

  // «Взять расчёт» и «Назначить исполнителя» свободной зоны (ZONE-EXEC-1)
  http.get("*/api/v1/erp/calc/:number/zones/:zone/candidates", ({ params }) => {
    const held = guard("erp.calc", "read");
    if ("error" in held) return held.error;
    const revoked = window.localStorage.getItem(CANDIDATES_REFUSED) === "1";
    if (revoked || !ASSIGNERS.includes(held.user.email)) return forbidden("erp.calc", "full");
    const zone = params["zone"] as "goods" | "services";
    return HttpResponse.json({
      items: ZONE_HOLDERS[zone].map((person, index) => ({ id: index + 1, name: person.name })),
    });
  }),

  http.post("*/api/v1/erp/calc/:number/zones/:zone/executor", async ({ params, request }) => {
    const held = guard("erp.calc", "read");
    if ("error" in held) return held.error;
    const calcs = read();
    const calc = find(calcs, String(params["number"]));
    if (!calc) return notFound();
    const zone = params["zone"] as "goods" | "services";
    const { executor } = (await request.json()) as { executor?: number };
    const name = executor ? ZONE_HOLDERS[zone][executor - 1]?.name : held.user.name;
    if (!name) return notFound();
    const current = calc.assignees.find((a) => a.zone === zone)?.name ?? null;
    if (current !== null && current !== name) {
      return conflict("zone_taken", "Исполнитель уже назначен.", {
        executor: current,
      });
    }
    if (current === null) calc.assignees = [...calc.assignees, { zone, name }];
    write(calcs);
    return HttpResponse.json(present(calc, held.user));
  }),

  // «Напомнить» в «Сейчас ждём»: только ответственному заявки, не чаще раза в час на шаг (как ERP)
  http.post("*/api/v1/erp/calc/:number/remind", ({ params }) => {
    const held = guard("erp.calc", "read");
    if ("error" in held) return held.error;
    const calcs = read();
    const calc = find(calcs, String(params["number"]));
    if (!calc) return notFound();
    const waiting = waitingOf(calc, held.user);
    if (held.user.name !== calc.manager) return forbidden("erp.calc", "full");
    if (!waiting || waiting.holders.length === 0) {
      return conflict("no_one_to_remind", "Напоминать некому.");
    }
    if (waiting.remind_available_at) {
      return failure(
        429,
        "TOO_MANY_REQUESTS",
        "Напоминание уже отправлено. Повторить можно позже.",
        {
          source: "erp",
          reason: "remind_rate_limited",
          retry_after_seconds: 3600,
        },
      );
    }
    calc.remindedAt = new Date().toISOString();
    write(calcs);
    return HttpResponse.json({ reminded_at: calc.remindedAt });
  }),

  http.post("*/api/v1/erp/calc/:number/new-version", ({ params }) => {
    const held = guard("erp.calc", "full");
    if ("error" in held) return held.error;
    const calcs = read();
    const calc = find(calcs, String(params["number"]));
    if (!calc) return notFound();
    if (!canRevise(calc)) {
      return conflict(
        "quote_not_rejected_by_client",
        "Новая версия КП и отказ по заявке доступны, когда клиент отклонил КП и заявка в расчёте.",
      );
    }
    openDraftVersion(calc);
    write(calcs);
    return HttpResponse.json<CalcSheet>(present(calc, held.user));
  }),

  http.post("*/api/v1/erp/calc/:number/lost", async ({ params, request }) => {
    const held = guard("erp.calc", "full");
    if ("error" in held) return held.error;
    const body = (await request.json()) as { reason?: string };
    if (!body.reason?.trim()) {
      return failure(422, "VALIDATION_FAILED", "Укажите причину отказа.", {
        reason: "reason_required",
        fields: ["reason"],
      });
    }
    const calcs = read();
    const calc = find(calcs, String(params["number"]));
    if (!calc) return notFound();
    if (!canRevise(calc)) {
      return conflict(
        "quote_not_rejected_by_client",
        "Новая версия КП и отказ по заявке доступны, когда клиент отклонил КП и заявка в расчёте.",
      );
    }
    calc.stage = "LOST";
    write(calcs);
    return HttpResponse.json<CalcSheet>(present(calc, held.user));
  }),

  http.get("*/api/v1/erp/calc-close-reasons", () => {
    const held = guard("erp.calc", "read");
    if ("error" in held) return held.error;
    return HttpResponse.json({
      items: CLOSE_REASONS.map((row) => ({
        code: row.code,
        name: { ru: row.ru, uz: row.uz, en: row.en },
        requires_comment: row.comment,
        allowed_after_quote_sent: row.afterQuote,
        preselect_after_client_rejection: row.preselect,
      })),
    });
  }),

  // Только для e2e (IMP-2E): ответ CRM подставляется без цепочки событий ERP и CRM — `null` значит «клиент заведён»
  http.put("*/__mock/calc-crm-wait", async ({ request }) => {
    draftCrmWait = ((await request.json()) as { crm_wait: CalcRequestRow["crm_wait"] }).crm_wait;
    return HttpResponse.json({ ok: true });
  }),

  // ЛХ-2: карточка заявки — с заданием расчёта и без него (черновик из передачи лида)
  http.get("*/api/v1/erp/calc-request/:number", ({ params }) => {
    const held = guard("erp.calc", "read");
    if ("error" in held) return held.error;
    if (isDraft(String(params["number"]))) return HttpResponse.json(cardOfDraft(held.user));
    const calc = find(read(), String(params["number"]));
    return calc ? HttpResponse.json(cardOfCalc(calc, held.user)) : notFound();
  }),

  // REQ-CONTACT: «Сменить контакт заявки» — активный человек компании заявки; удалённый и чужой — отказ
  http.post("*/api/v1/erp/calc/:number/contact", async ({ params, request }) => {
    const held = guard("erp.calc", "full");
    if ("error" in held) return held.error;
    const body = (await request.json()) as { contact_id?: string };
    if (body.contact_id === "31" && contactOf(true).is_archived) {
      return conflict("contact_archived", "Этот человек удалён: выберите другого.");
    }
    if (!["31", "32", "33"].includes(String(body.contact_id))) {
      return conflict("contact_not_of_company", "Контакт должен быть человеком компании заявки.");
    }
    sessionStorage.removeItem("rt.mock.recipient-archived");
    sessionStorage.setItem("rt.mock.request-contact", String(body.contact_id));
    const number = String(params["number"]);
    const calc = isDraft(number) ? null : find(read(), number);
    const card = calc ? cardOfCalc(calc, held.user) : cardOfDraft(held.user);
    const name = CONTACT_NAMES[String(body.contact_id)] ?? "";
    setRequestContact(decodeURIComponent(number), name, Number(body.contact_id));
    return HttpResponse.json({
      ...card,
      contact: { ...card.contact, id: String(body.contact_id), name },
    });
  }),

  // REQ-EXECUTOR: кому можно передать заявку и «Передать коллеге»
  http.get("*/api/v1/erp/calc-request/:number/executors", ({ params }) => {
    const held = guard("erp.calc", "read");
    if ("error" in held) return held.error;
    const number = decodeURIComponent(String(params["number"]));
    const current = executorOf(number, isDraft(number) ? "Мария Продавцова" : null)?.id;
    return HttpResponse.json({
      items: COLLEAGUES.map((row) => ({ ...row, current: row.id === current })),
    });
  }),

  http.post("*/api/v1/erp/calc-request/:number/executor", async ({ params, request }) => {
    const held = guard("erp.calc", "full");
    if ("error" in held) return held.error;
    const body = (await request.json()) as { executor?: number };
    const person = COLLEAGUES.find((row) => row.id === body.executor);
    if (!person) {
      return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", {
        reason: "executor_not_eligible",
        fields: ["executor"],
      });
    }
    const number = decodeURIComponent(String(params["number"]));
    executors.set(number, { id: person.id, name: person.name });
    if (isDraft(number)) return HttpResponse.json(cardOfDraft(held.user));
    const calc = find(read(), number);
    return calc ? HttpResponse.json(cardOfCalc(calc, held.user)) : notFound();
  }),

  // ЛХ-2: «Закрыть заявку» на любом шаге до проекта, причина из справочника
  http.post("*/api/v1/erp/calc/:number/close", async ({ params, request }) => {
    const held = guard("erp.calc", "full");
    if ("error" in held) return held.error;
    const body = (await request.json()) as { reason?: string; comment?: string };
    const reason = CLOSE_REASONS.find((row) => row.code === body.reason);
    if (!reason) {
      return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", {
        reason: "reason_unknown",
        fields: ["reason"],
      });
    }
    const comment = (body.comment ?? "").trim();
    if (reason.comment && !comment) {
      return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", {
        reason: "comment_required",
        fields: ["comment"],
      });
    }
    if (isDraft(String(params["number"]))) {
      if (draftClosed) return conflict("request_not_closable", "Заявку уже нельзя закрыть.");
      draftClosed = { reason: reason.code, comment };
      return HttpResponse.json(cardOfDraft(held.user));
    }
    const calcs = read();
    const calc = find(calcs, String(params["number"]));
    if (!calc) return notFound();
    if (calc.stage === "LOST") {
      return conflict("request_not_closable", "Заявку уже нельзя закрыть.");
    }
    if (quoteSent(calc) && !reason.afterQuote) {
      return conflict(
        "reason_not_allowed_after_quote",
        "КП уже у клиента: выберите другую причину.",
      );
    }
    calc.stage = "LOST";
    calc.closeReason = reason.code;
    calc.closeComment = comment;
    write(calcs);
    return HttpResponse.json(cardOfCalc(calc, held.user));
  }),

  // План 1.1: файл заявки — тот же разбор, предложение строк из PARSE_PROPOSAL
  http.post("*/api/v1/erp/calc/:number/parse-file", async ({ params, request }) => {
    const held = guard("erp.calc", "full");
    if ("error" in held) return held.error;
    if (!find(read(), String(params["number"]))) return notFound();
    nextId += 1;
    const job = `job-${String(nextId)}`;
    jobs.set(job, 0);
    const registered = await registerLegacyImport(request.clone(), "legacy:request");
    return HttpResponse.json(
      { job_id: job, ...(registered ? { registered_import: registered } : {}) },
      { status: 202 },
    );
  }),

  // Файл, уже приложенный к заявке: разбор по его номеру, без загрузки; импорт в архиве — как у загруженного
  http.post("*/api/v1/erp/calc/:number/parse-request-file/:fileId", async ({ params }) => {
    const held = guard("erp.calc", "full");
    if ("error" in held) return held.error;
    const calc = find(read(), String(params["number"]));
    if (!calc?.requestFiles?.some((f) => String(f.id) === String(params["fileId"]))) {
      return notFound();
    }
    const stored = calc.requestFiles.find((f) => String(f.id) === String(params["fileId"]));
    nextId += 1;
    const job = `job-${String(nextId)}`;
    jobs.set(job, 0);
    const registered = stored
      ? await registerLegacyImport(null, `legacy:request:${String(params["number"])}`, undefined, {
          name: stored.name,
          size: 1,
        })
      : undefined;
    return HttpResponse.json(
      { job_id: job, ...(registered ? { registered_import: registered } : {}) },
      { status: 202 },
    );
  }),

  http.post("*/api/v1/erp/calc/:number/parse", async ({ params, request }) => {
    const held = guard("erp.calc", "full");
    if ("error" in held) return held.error;
    if (!find(read(), String(params["number"]))) return notFound();
    nextId += 1;
    const job = `job-${String(nextId)}`;
    jobs.set(job, 0);
    const body = (await request.json().catch(() => null)) as { text?: string } | null;
    const registered = await registerLegacyImport(null, "legacy:request", body?.text);
    return HttpResponse.json(
      { job_id: job, ...(registered ? { registered_import: registered } : {}) },
      { status: 202 },
    );
  }),
];
