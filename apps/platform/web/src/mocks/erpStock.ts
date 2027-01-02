import { HttpResponse, http } from "msw";

import type {
  CalcSheet,
  Me,
  PriceRequest,
  PriceRequestAnswerChannel,
  PriceRequestAnswerOnBehalfIn,
  PriceRequestAnswerIn,
  PriceRequestIn,
  PriceRequestPreview,
  PriceRequestList,
  QueueItem,
  StockAdjustIn,
  StockBalanceList,
  StockProduct,
  StockReceipts,
  StockRequestRef,
  StockReservation,
  StockReservationList,
  StockReserveIn,
  StockRow,
  StockShipIn,
  StockShipment,
  StockShipmentList,
  StockSupplierList,
  StockTraceList,
  StockTraceUnitRef,
  SupplierOrderCancelIn,
  SupplierOrderConfirmIn,
  SupplierOrderShipIn,
  SupplierOrderCreate,
  SupplierOrderDetail,
  SupplierOrderExpectedDateIn,
  SupplierOrderFromRequest,
  SupplierOrderList,
  SupplierOrderPatch,
  SupplierOrderReceiptIn,
  SupplierOrderRow,
  SupplierOrderPriceRequestIn,
  SupplierOrderSendIn,
} from "../shared/api/generated/model";
import { canEdit } from "../app/access";
import { formatQuantity } from "../shared/lib/money";
import { isDeciderRole } from "./erpWork";
import { CATALOG } from "./fixtures/calc";
import {
  type MockOrder,
  type MockReceiptLine,
  type MockOrderLog,
  type MockProduct,
  type MockReservation,
  type MockPartnerLink,
  type MockStock,
  type MockUnit,
  REQUESTS,
  SUPPLIERS,
  seedStock,
} from "./fixtures/stock";
import { itemRefOf } from "./fixtures/itemRef";
import { receives } from "./fixtures/projects";
import { clientRefOf } from "./pictures";
import { staffRef } from "./fixtures/personRef";
import {
  calcLineIds,
  calcSheetByNumber,
  canZone,
  failure,
  fields,
  guard,
  level,
  lookupCalcLine,
} from "./erpCalc";

/**
 * Моки «Склада» (D2-2, BFF 0.27.0) — поведение BFF и ERP вместе: доступ по разделу `erp.stock` (чтение — `read`, действия —
 * `full`), свободный остаток = остаток − резервы, резерв строки один и не больше свободного, заказ партнёру идёт
 * черновик → отправлен → подтверждён → получен (недопустимый переход — 409 `transition_not_allowed`), «Отправить» пишет
 * письмо в журнал заказа, приёмка растит остаток и резервирует под проект, отгрузка уменьшает остаток и резерв, цены
 * партнёра — группе `supplier_prices`/`cost_margin` или держателю `erp.calc.goods`. Состояние — в `localStorage`.
 */
const KEY = "rt-pf-mock-stock-v1";
let memory: MockStock | null = null;

function read(): MockStock {
  try {
    const raw = window.localStorage.getItem(KEY);
    if (raw) {
      const saved = JSON.parse(raw) as MockStock;
      saved.units ??= [];
      return saved;
    }
  } catch {
    // Хранилище недоступно — состояние в памяти.
  }
  memory ??= seedStock();
  return memory;
}

function write(state: MockStock): void {
  memory = state;
  try {
    window.localStorage.setItem(KEY, JSON.stringify(state));
  } catch {
    // Только в памяти.
  }
}

/** Для тестов: исходные остатки, резервы и заказы. */
export function resetStockMock(): void {
  memory = null;
  try {
    window.localStorage.removeItem(KEY);
  } catch {
    // нечего удалять
  }
}

/** Для тестов и снимков: поправить заказ мока (например, письмо партнёру не ушло). */
export function patchOrderMock(number: string, patch: Partial<MockOrder>): void {
  const state = read();
  const order = state.orders.find((o) => o.number === number);
  if (order) Object.assign(order, patch);
  write(state);
}

const seg = (value: string) => encodeURIComponent(value);

/** Ссылки партнёра документа: ушедший партнёру документ — одна живая ссылка контакту; черновик и не ушедший запрос — пусто. */
function partnerLinksOf(state: MockStock, key: string, sent: boolean, newLinkPossible: boolean) {
  const links = (state.partnerLinks ??= {})[key] ?? (sent ? [seedPartnerLink()] : []);
  return {
    links: links.map((l) => ({
      id: 1,
      recipient_hint: l.hint,
      sent_at: l.sentAt,
      first_opened_at: l.openedAt,
      last_opened_at: l.openedAt,
      expires_at: l.expiresAt,
      state: l.state,
      resend_due: l.state !== "active" && !links.some((o) => o.state === "active"),
    })),
    can_revoke: links.some((l) => l.state === "active"),
    new_link_possible: newLinkPossible,
  };
}

function seedPartnerLink(): MockPartnerLink {
  const now = Date.now();
  return {
    hint: "d***@steel.example",
    sentAt: new Date(now - 86_400_000).toISOString(),
    openedAt: null,
    expiresAt: new Date(now + 30 * 86_400_000).toISOString(),
    state: "active",
  };
}

function revokePartnerLinks(
  state: MockStock,
  key: string,
  sent: boolean,
  newLinkPossible: boolean,
) {
  const current = (state.partnerLinks ??= {})[key] ?? (sent ? [seedPartnerLink()] : []);
  state.partnerLinks[key] = current.map((l) =>
    l.state === "active" ? { ...l, state: "revoked" } : l,
  );
  const order = state.orders.find((o) => `order:${o.number}` === key);
  if (order) order.linkDead = true;
  write(state);
  return partnerLinksOf(state, key, sent, newLinkPossible);
}
const today = () => new Date().toISOString().slice(0, 10);
const money = (value: number) => value.toFixed(2);

const conflict = (reason: string, message: string, extra: Record<string, unknown> = {}) =>
  failure(409, "CONFLICT", message, { source: "erp", reason, ...extra });
const missing = (reason: string, message: string) =>
  failure(404, "NOT_FOUND", message, { source: "erp", reason });

/** Отказ по партнёру одной причиной, как ERP: компания в архиве (id 20 в справочнике выбора) или «такого нет». */
const refusedSupplier = (id: string) =>
  id === "20"
    ? missing("supplier_archived", "Компания в архиве.")
    : missing("supplier_not_found", "Партнёра нет.");

function pricesVisible(user: Me): boolean {
  const held = fields(user);
  return held.has("supplier_prices") || held.has("cost_margin") || canZone(user, "goods");
}

const rights = (user: Me) => ({
  manage: level(user, "erp.stock") === "full",
  ship: level(user, "erp.stock") === "full",
});

// --- остатки ------------------------------------------------------------------------------------

const onHandOf = (product: MockProduct) => product.cells.reduce((sum, c) => sum + c.onHand, 0);

function remaining(r: MockReservation): number {
  return r.status === "active" ? r.quantity - r.shipped : 0;
}

function reservedOf(state: MockStock, productId: number): number {
  return state.reservations
    .filter((r) => r.productId === productId)
    .reduce((sum, r) => sum + remaining(r), 0);
}

function incomingOf(
  state: MockStock,
  productId: number,
): { quantity: number; next: string | null } {
  let quantity = 0;
  let next: string | null = null;
  for (const order of state.orders) {
    if (order.status !== "sent" && order.status !== "confirmed") continue;
    for (const line of order.lines) {
      if (line.productId !== productId || line.quantity <= line.received) continue;
      quantity += line.quantity - line.received;
      if (order.expectedDate && (next === null || order.expectedDate < next)) {
        next = order.expectedDate;
      }
    }
  }
  return { quantity, next };
}

function mainCell(product: MockProduct): string | null {
  const best = [...product.cells].sort((a, b) => b.onHand - a.onHand).find((c) => c.onHand > 0);
  return best?.cell ?? null;
}

/** Склад строки расчёта: общий для `erpCalc` и экрана «Склад», чтобы резерв из расчёта был виден в обоих. */
export function stockOfLine(
  productId: number | null,
  lineId: number,
): {
  onHand: number;
  free: number;
  reserved: number;
  cell: string | null;
  available: number;
} | null {
  if (productId === null) return null;
  const state = read();
  const product = state.products.find((p) => p.id === productId);
  if (!product) return null;
  const onHand = onHandOf(product);
  const reservedAll = reservedOf(state, productId);
  const mine = state.reservations
    .filter((r) => r.lineId === lineId && r.status === "active")
    .reduce((sum, r) => sum + remaining(r), 0);
  return {
    onHand,
    free: Math.max(onHand - reservedAll, 0),
    reserved: mine,
    cell: mainCell(product),
    available: Math.max(onHand - reservedAll, 0) + mine,
  };
}

function refOf(number: string): StockRequestRef {
  const known = REQUESTS.find((r) => r.number === number);
  return {
    number,
    client: known?.client ?? null,
    path: known?.project ? `/eds/projects/${seg(number)}` : `/erp/calc/${seg(number)}`,
  };
}

function rowOf(state: MockStock, product: MockProduct): StockRow {
  const onHand = onHandOf(product);
  const reserved = reservedOf(state, product.id);
  const incoming = incomingOf(state, product.id);
  return {
    product_id: String(product.id),
    item: itemRefOf(product.id, product.name),
    name: product.name,
    article: product.article,
    unit: product.unit,
    on_hand: onHand,
    reserved,
    free: Math.max(onHand - reserved, 0),
    incoming: incoming.quantity,
    next_expected: incoming.next,
    cells: product.cells
      .filter((c) => c.onHand > 0)
      .map((c) => ({ cell: c.cell, on_hand: c.onHand })),
  };
}

function presentReservation(state: MockStock, r: MockReservation): StockReservation {
  const product = state.products.find((p) => p.id === r.productId);
  return {
    id: String(r.id),
    product_id: String(r.productId),
    product_name: product?.name ?? "Товар",
    item: itemRefOf(r.productId, product?.name ?? "Товар"),
    request: refOf(r.request),
    line_id: r.lineId === null ? null : String(r.lineId),
    quantity: r.quantity,
    shipped_quantity: r.shipped,
    remaining: remaining(r),
    status: r.status,
    created_at: r.createdAt,
    created_by: staffRef(r.createdBy),
    tracking: product?.tracking ?? "none",
    units: freeUnits(state, r.productId).map(unitRef),
  };
}

// --- прослеживаемость (ADR-0021, L0-3): как `inventory.services.trace` ERP -----------------------

const unitsOf = (state: MockStock): MockUnit[] => (state.units ??= []);
const availableOf = (u: MockUnit) => u.quantity - u.shipped;

function freeUnits(state: MockStock, productId: number): MockUnit[] {
  return unitsOf(state)
    .filter((u) => u.productId === productId && availableOf(u) > 0)
    .sort(
      (a, b) => (a.expiry ?? "").localeCompare(b.expiry ?? "") || a.number.localeCompare(b.number),
    );
}

function unitRef(u: MockUnit): StockTraceUnitRef {
  return {
    id: String(u.id),
    kind: u.kind,
    number: u.number,
    expiry_date: u.expiry,
    available: availableOf(u),
  };
}

const erpField = (
  reason: string,
  field: string,
  message: string,
  extra: Record<string, unknown> = {},
) =>
  failure(422, "VALIDATION_FAILED", message, {
    source: "erp",
    reason,
    fields: [field],
    ...extra,
  });

type ReceiptItem = SupplierOrderReceiptIn["lines"][number];

/** Проверка строки приёмки по классу товара: та же, что `trace.validate_receipt` ERP. */
function receiptProblem(state: MockStock, product: MockProduct | undefined, item: ReceiptItem) {
  const tracking = product?.tracking ?? "none";
  if (product?.requiresDoc) {
    if (!item.doc_number?.trim()) {
      return erpField(
        "conformity_doc_required",
        "doc_number",
        "Укажите № сертификата или декларации.",
      );
    }
    if (!item.doc_valid_until) {
      return erpField(
        "conformity_doc_valid_until_required",
        "doc_valid_until",
        "Укажите срок действия документа.",
      );
    }
    if (item.doc_valid_until < today()) {
      return erpField(
        "conformity_doc_expired",
        "doc_valid_until",
        "Срок действия документа истёк.",
      );
    }
  }
  if (tracking === "serial") {
    const serials = (item.serials ?? []).map((n) => n.trim()).filter(Boolean);
    if (serials.length === 0) {
      return erpField("serials_required", "serials", "Укажите серийные номера.", {
        expected: item.quantity,
      });
    }
    if (serials.length !== item.quantity) {
      return erpField(
        "serials_count_mismatch",
        "serials",
        "Серийных номеров должно быть столько, сколько принимаете.",
        {
          expected: item.quantity,
          given: serials.length,
        },
      );
    }
    const repeated = serials.find((n, i) => serials.indexOf(n) !== i);
    if (repeated)
      return erpField("serial_duplicate", "serials", `Номер ${repeated} повторяется.`, {
        number: repeated,
      });
    const taken = unitsOf(state).find(
      (u) => u.productId === product?.id && u.kind === "serial" && serials.includes(u.number),
    );
    if (taken)
      return conflict("serial_exists", `Серийный номер ${taken.number} уже принят.`, {
        number: taken.number,
      });
  }
  if (tracking === "lot" && !item.lot?.trim()) {
    return erpField("lot_required", "lot", "Укажите номер партии.");
  }
  return null;
}

function recordUnits(
  state: MockStock,
  product: MockProduct,
  item: ReceiptItem,
  order: MockOrder,
  line: MockOrder["lines"][number],
  receivedAt: string,
  supplierDoc: string | null,
): string[] {
  const tracking = product.tracking ?? "none";
  if (tracking === "none") return [];
  const base = {
    productId: product.id,
    receivedAt,
    supplierDoc,
    orderNumber: order.number,
    supplierId: order.supplierId,
    docNumber: product.requiresDoc ? (item.doc_number?.trim() ?? null) : null,
    docValidUntil: product.requiresDoc ? (item.doc_valid_until ?? null) : null,
    request: line.request,
    shipped: 0,
    destinations: [],
  };
  const numbers =
    tracking === "serial"
      ? (item.serials ?? []).map((n) => n.trim()).filter(Boolean)
      : [item.lot?.trim() ?? ""];
  for (const number of numbers) {
    state.nextId += 1;
    unitsOf(state).push({
      ...base,
      id: state.nextId,
      kind: tracking,
      number,
      expiry: tracking === "lot" ? (item.expiry_date ?? null) : null,
      quantity: tracking === "serial" ? 1 : item.quantity,
    });
  }
  return numbers;
}

function presentProduct(state: MockStock, product: MockProduct, user: Me): StockProduct {
  const incoming = state.orders
    .filter((o) => o.status === "sent" || o.status === "confirmed")
    .flatMap((o) =>
      o.lines
        .filter((l) => l.productId === product.id && l.quantity > l.received)
        .map((l) => ({
          number: o.number,
          status: o.status,
          supplier: SUPPLIERS.find((s) => s.id === o.supplierId)?.name ?? "—",
          expected_date: o.expectedDate,
          quantity_left: l.quantity - l.received,
          path: `/erp/stock/${seg(o.number)}`,
        })),
    );
  return {
    ...rowOf(state, product),
    reservations: state.reservations
      .filter((r) => r.productId === product.id && r.status === "active")
      .map((r) => presentReservation(state, r)),
    incoming_orders: incoming,
    movements: state.movements
      .filter((m) => m.productId === product.id)
      .slice(-30)
      .reverse()
      .map((m) => ({
        kind: m.kind,
        quantity: m.quantity,
        cell: m.cell,
        at: m.at,
        by: staffRef(m.by),
        note: m.note,
      })),
    rights: rights(user),
  };
}

// --- заказы -------------------------------------------------------------------------------------

const overdueDays = (order: MockOrder): number | null => {
  if (!order.expectedDate || (order.status !== "sent" && order.status !== "confirmed")) return null;
  const diff = Math.floor((Date.parse(today()) - Date.parse(order.expectedDate)) / 86_400_000);
  return diff > 0 ? diff : null;
};

/** СЦ-10: последний запрос цены из этого черновика. */
function priceRequestState(order: MockOrder) {
  const last = read()
    .priceRequests.filter((p) => p.order === order.number)
    .at(-1);
  return last
    ? {
        id: String(last.id),
        requested_at: last.requestedAt,
        status: last.mailDown ? "failed" : last.status,
        reason: last.mailDown ? "smtp_not_configured" : null,
        answered_at: last.answeredAt,
      }
    : null;
}

/** СЦ-10: чего не хватает черновику для отправки — как `send_gaps` ERP. */
function sendGaps(order: MockOrder): { prices: number; date: boolean } {
  return {
    prices: order.lines.filter((l) => l.unitPrice === null).length,
    date: !order.expectedDate,
  };
}

/** Автозаказ принятого КП «Поставщик не выбран» (supplier в ответе — null): у такого черновика `supplierId` равен 0. */
const NO_SUPPLIER = 0;

const resendDue = (order: MockOrder) =>
  order.status === "sent" && (order.mail?.state === "failed" || order.linkDead === true);

function actionsOf(order: MockOrder, user: Me) {
  const manage = level(user, "erp.stock") === "full";
  const live = order.status === "draft" || order.status === "sent" || order.status === "confirmed";
  const touched = order.lines.some((l) => l.received > 0);
  return {
    edit: manage && order.status === "draft",
    send:
      manage &&
      order.status === "draft" &&
      order.supplierId !== NO_SUPPLIER &&
      sendGaps(order).prices === 0 &&
      !sendGaps(order).date,
    request_price:
      manage &&
      order.status === "draft" &&
      order.supplierId !== NO_SUPPLIER &&
      sendGaps(order).prices > 0,
    // письмо партнёру не ушло (Б-5) или ссылка отозвана и заказ после этого не уходил (WAY-OUT-3)
    resend: manage && resendDue(order),
    confirm: manage && order.status === "sent",
    ship: manage && order.status === "confirmed",
    receive: manage && order.status === "confirmed",
    reschedule: manage && (order.status === "sent" || order.status === "confirmed"),
    cancel: manage && live && !touched,
  };
}

function orderRow(order: MockOrder, user: Me): SupplierOrderRow {
  const supplier = SUPPLIERS.find((s) => s.id === order.supplierId);
  const quantity = order.lines.reduce((sum, l) => sum + l.quantity, 0);
  const received = order.lines.reduce((sum, l) => sum + l.received, 0);
  const days = overdueDays(order);
  const prices = pricesVisible(user);
  const priced = order.lines.some((l) => l.unitPrice !== null);
  const requests = [
    ...new Set(order.lines.map((l) => l.request).filter((r): r is string => r !== null)),
  ].map(refOf);
  return {
    number: order.number,
    status: order.status,
    // СНАБ-1: итог письма у отправленного заказа — в строке списка и в карточке
    mail_state: order.status === "sent" ? (order.mail?.state ?? "sent") : null,
    supplier:
      order.supplierId === NO_SUPPLIER
        ? null
        : {
            id: String(order.supplierId),
            name: supplier?.name ?? "Партнёр",
            email: null,
            logo_url: clientRefOf(supplier?.name).client_logo_url,
          },
    expected_date: order.expectedDate,
    overdue: days !== null,
    days_overdue: days,
    currency: order.currency,
    lines_count: order.lines.length,
    quantity,
    received_quantity: received,
    receipt_state: received === 0 ? "none" : received >= quantity ? "full" : "partial",
    total:
      prices && priced
        ? money(order.lines.reduce((sum, l) => sum + Number(l.unitPrice ?? 0) * l.quantity, 0))
        : null,
    requests,
    created_at: order.createdAt,
    created_by: staffRef(order.createdBy),
    actions: actionsOf(order, user),
    path: `/erp/stock/${seg(order.number)}`,
  };
}

/** WAY-3: принятый товар проекта ждёт отгрузки (ERP: резерв без отгрузки); кто отгружает — по праву склада. */
function readyToShip(order: MockOrder, user: Me): SupplierOrderDetail["ready_to_ship"] {
  // WAY-ACCEPT-1, снимки: товар принят, а договор не подписан — отгрузка ждёт подписи
  const arrived = order.lines.some((l) => l.received > 0);
  if (window.localStorage.getItem("rt-pf-mock-order-uncontracted") && arrived) {
    const number = "ПР-2026-097";
    return [
      {
        number,
        path: `/eds/projects/${seg(number)}`,
        wait: "contract" as const,
        can_ship: canEdit(user, "erp.stock"),
        who: [{ name: "Демо Директоров", position: "Директор" }],
      },
    ];
  }
  // SHIP-NEXT-2, снимки: товар принят, а счёт по проекту не выставлен — выход на карточке проекта
  if (window.localStorage.getItem("rt-pf-mock-order-unbilled")) {
    const number = "ПР-2026-097";
    return [
      {
        number,
        path: `/eds/projects/${seg(number)}`,
        wait: "invoice" as const,
        can_ship: canEdit(user, "erp.stock"),
        who: [{ name: "Демо Бухгалтеров", position: "Бухгалтер" }],
      },
    ];
  }
  const numbers = new Set(
    order.lines.flatMap((l) => (l.received > 0 && l.request ? [l.request] : [])),
  );
  return [...numbers].map((number) => ({
    number,
    path: `/erp/stock?view=shipments&request=${encodeURIComponent(number)}`,
    wait: "shipment" as const,
    can_ship: canEdit(user, "erp.stock"),
    who: [{ name: "Демо Складов", position: "Кладовщик" }],
  }));
}

function presentOrder(state: MockStock, order: MockOrder, user: Me): SupplierOrderDetail {
  const prices = pricesVisible(user);
  const supplier = SUPPLIERS.find((s) => s.id === order.supplierId);
  const row = orderRow(order, user);
  return {
    ...row,
    supplier: row.supplier ? { ...row.supplier, email: supplier?.email ?? null } : null,
    note: order.note,
    partner_note: order.partnerNote ?? "",
    price_request: priceRequestState(order),
    send_missing:
      order.status === "draft" && (sendGaps(order).prices > 0 || sendGaps(order).date)
        ? sendGaps(order)
        : null,
    sent_at: order.sentAt,
    sent_to: order.sentTo,
    mail: order.sentAt ? (order.mail ?? { state: "sent", reason: null }) : null,
    handed_manually: order.handedManually === true,
    handed_note: order.handedNote ?? null,
    confirmed_at: order.confirmedAt,
    confirm_source: order.confirmSource ?? null,
    confirm_person: order.confirmPerson ?? null,
    confirm_occurred_on: order.confirmOccurredOn ?? null,
    confirm_comment: order.confirmComment ?? null,
    confirmed_by: staffRef(order.confirmedBy ?? null),
    shipments: (order.shipments ?? []).map((n) => ({
      id: String(n.id),
      supplier_doc: n.supplierDoc,
      carrier: n.carrier,
      tracking_number: n.trackingNumber,
      shipped_on: n.shippedOn,
      source: n.source,
      source_person: n.sourcePerson ?? null,
      occurred_on: n.occurredOn ?? null,
      comment: n.comment ?? null,
      recorded_by: staffRef(n.recordedBy),
      at: n.at,
    })),
    received_at: order.receivedAt,
    ready_to_ship: order.readyToShip ?? readyToShip(order, user),
    cancelled_at: order.cancelledAt,
    cancel_reason: order.cancelReason,
    lines: order.lines.map((l, index) => ({
      id: String(l.id),
      position: index + 1,
      product_id: String(l.productId),
      item: itemRefOf(l.productId, l.name),
      name: l.name,
      article: l.article,
      unit: l.unit,
      quantity: l.quantity,
      received_quantity: l.received,
      unit_price: prices ? l.unitPrice : null,
      line_total: prices && l.unitPrice !== null ? money(Number(l.unitPrice) * l.quantity) : null,
      request: l.request ? refOf(l.request) : null,
      line_id: l.lineId === null ? null : String(l.lineId),
      offer: l.offer
        ? {
            incoterms: l.offer.incoterms,
            valid_until: l.offer.validUntil,
            expired: l.offer.validUntil !== null && l.offer.validUntil < today(),
          }
        : null,
      price_from_calc: l.lineId !== null && l.unitPrice !== null && !l.offer,
      tracking: state.products.find((p) => p.id === l.productId)?.tracking ?? "none",
      requires_doc: state.products.find((p) => p.id === l.productId)?.requiresDoc ?? false,
      needs_partner_name: order.status === "draft" && l.needsName === true,
    })),
    receipts: state.receipts
      .filter((r) => r.orderNumber === order.number)
      .map((r) => ({
        id: String(r.id),
        received_at: r.receivedAt,
        received_by: staffRef(r.receivedBy),
        supplier_doc: r.supplierDoc,
        note: r.note,
        lines: r.lines.map((l) => ({
          order_line_id: String(l.orderLineId),
          ...receiptLine(l, order),
        })),
      })),
    log: order.log.map((e) => ({ kind: e.kind, at: e.at, by: staffRef(e.by), detail: e.detail })),
    rights: { ...rights(user), prices },
    client_receives:
      order.status === "confirmed" && rights(user).manage
        ? {
            code: "partner_goods_received",
            title: `Склад принял поставку по заказу ${order.number}`,
            attachment_pdf: false,
            recipients: [
              {
                name: "Шерзод Партнёров",
                address: "partner@supplier.example",
                channels: ["cabinet"],
              },
            ],
            reaches_nobody: false,
          }
        : null,
  };
}

function receiptLine(l: MockReceiptLine, order: MockOrder | undefined) {
  return {
    unit: order?.lines.find((line) => line.id === l.orderLineId)?.unit ?? "",
    name: l.name,
    item: l.productId === undefined ? null : itemRefOf(l.productId, l.name),
    quantity: l.quantity,
    cell: l.cell,
    units: l.units ?? [],
    expiry_date: l.expiry ?? null,
    doc_number: l.docNumber ?? null,
    doc_valid_until: l.docValidUntil ?? null,
  };
}

function findOrder(state: MockStock, number: string): MockOrder | undefined {
  return state.orders.find((o) => o.number === decodeURIComponent(number));
}

const orderMissing = () => missing("order_not_found", "Заказа с таким номером нет.");
const log = (
  order: MockOrder,
  user: Me,
  kind: MockOrderLog["kind"],
  detail: string | null = null,
) => {
  order.log.push({ kind, at: new Date().toISOString(), by: user.name, detail });
};

function transitionError(order: MockOrder) {
  return conflict("transition_not_allowed", "Заказ уже в другом статусе: обновите экран.", {
    current: order.status,
  });
}

function reserveFor(
  state: MockStock,
  user: Me,
  lineNumber: string,
  lineId: number,
  quantity: number,
) {
  const calcLine = lookupCalcLine(lineNumber, lineId);
  if (!calcLine) return missing("line_not_found", "Строки нет.");
  if (calcLine.productId === null) {
    return conflict("product_required", "Сначала сопоставьте строку с карточкой каталога.");
  }
  const product = state.products.find((p) => p.id === calcLine.productId);
  if (!product) return conflict("product_required", "Товара нет на складе.");
  const current = state.reservations.find((r) => r.lineId === lineId && r.status === "active");
  const free =
    Math.max(onHandOf(product) - reservedOf(state, product.id), 0) +
    (current ? remaining(current) : 0);
  if (quantity > calcLine.quantity) {
    return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", {
      source: "erp",
      reason: "quantity_out_of_range",
      fields: ["quantity"],
      max: calcLine.quantity,
    });
  }
  if (quantity > free) {
    return conflict("not_enough_stock", "Столько свободного товара на складе нет.", { free });
  }
  if (current) {
    current.quantity = quantity;
  } else {
    state.nextId += 1;
    state.reservations.push({
      id: state.nextId,
      productId: product.id,
      request: lineNumber,
      lineId,
      quantity,
      shipped: 0,
      status: "active",
      createdAt: new Date().toISOString(),
      createdBy: user.name,
    });
  }
  return null;
}

const addMovement = (
  state: MockStock,
  user: Me,
  productId: number,
  kind: "receipt" | "shipment" | "adjustment",
  quantity: number,
  cell: string | null,
  note: string | null,
) => {
  state.movements.push({
    productId,
    kind,
    quantity,
    cell,
    at: new Date().toISOString(),
    by: user.name,
    note,
  });
};

function addToCell(product: MockProduct, cell: string | null, quantity: number): boolean {
  const target = product.cells.find((c) => c.cell === cell);
  if (target) {
    if (target.onHand + quantity < 0) return false;
    target.onHand += quantity;
    return true;
  }
  if (quantity < 0) return false;
  product.cells.push({ cell, onHand: quantity });
  return true;
}

/** Очередь «Моих задач»: просроченные заказы партнёрам — тем, у кого `erp.stock` полный (вид `supplier_overdue`). */
export function stockQueueItems(
  view: readonly { id: string; access: Partial<Record<string, string>> }[],
): QueueItem[] {
  const full = view.find((r) => r.access["erp.stock"] === "full");
  if (!full) return [];
  return read()
    .orders.filter((o) => overdueDays(o) !== null)
    .map((o): QueueItem => {
      const supplier = SUPPLIERS.find((s) => s.id === o.supplierId)?.name ?? null;
      const days = overdueDays(o) ?? 0;
      return {
        id: `supplier_order:${String(o.id)}`,
        role_id: full.id,
        kind: "supplier_overdue",
        title: `Просрочен заказ ${o.number}`,
        subtitle: [supplier, `${String(days)} дн. просрочки`].filter(Boolean).join(" · "),
        due_label: "overdue",
        due_at: new Date(`${o.expectedDate ?? today()}T18:59:59Z`).toISOString(),
        object: {
          kind: "supplier_order",
          number: o.number,
          ...(supplier ? { title: supplier } : {}),
          path: `/erp/stock/${seg(o.number)}`,
        },
      };
    });
}

/**
 * План 0.7 (FR-6): дела снабженца из ERP `/stock/tasks/` — здесь черновики заказов партнёрам («Отправить заказ … партнёру»).
 * Тем же, кому просроченные заказы: `erp.stock` полный.
 */
export function supplyTaskQueueItems(
  view: readonly { id: string; access: Partial<Record<string, string>> }[],
): QueueItem[] {
  const full = view.find((r) => r.access["erp.stock"] === "full");
  if (!full) return [];
  // СЦ-9: строки по проекту — «Заказать недостающее» и «Отгрузить товар» (ERP считает их сам); ролям «решающего» (одобрение КП и служебок) не приходят.
  const project = REQUESTS.find((r) => r.project);
  const executor = view.find((r) => r.access["erp.stock"] === "full" && !isDeciderRole(r));
  const projectItems: QueueItem[] =
    project && executor
      ? [
          {
            id: "order_shortage:900",
            role_id: executor.id,
            kind: "order_shortage",
            title: `Заказать недостающее по ${project.number}`,
            subtitle: `${project.client} · Болт М22: 5 шт.`,
            due_label: "later",
            object: {
              kind: "project",
              number: project.number,
              title: project.client,
              path: `/erp/stock/new?mode=shortage&request=${seg(project.number)}`,
            },
          },
          {
            id: "ship_project:900",
            role_id: executor.id,
            kind: "ship_project",
            title: `Отгрузить товар по ${project.number}`,
            subtitle: `${project.client} · в резерве 40 т`,
            due_label: "later",
            action_label: "Отгрузить",
            object: {
              kind: "project",
              number: project.number,
              title: project.client,
              path: `/erp/stock?view=shipments&request=${seg(project.number)}`,
            },
          },
          // SHIP-NEXT-2, снимки: отгруженный товар ждёт отметок (как BFF `_delivery_mark_item`)
          ...(window.localStorage.getItem("rt-pf-mock-queue-marks")
            ? (["in_transit", "delivered"] as const).map((mark): QueueItem => ({
                id: `ship_project:901:${mark}`,
                role_id: executor.id,
                kind: "ship_project",
                title:
                  mark === "delivered"
                    ? `Отметить поставку по ${project.number}`
                    : `Отметить «В пути» по ${project.number}`,
                // WAY-ACCEPT-1: дело одно на проект — несколько отгрузок называются числом
                subtitle: `${project.client} · отгружено 22.10 · отгрузок: 4`,
                due_label: "later",
                action_label: mark === "delivered" ? "Отметить поставку" : "Отметить «В пути»",
                object: {
                  kind: "project",
                  number: project.number,
                  title: project.client,
                  path: `/eds/projects/${seg(project.number)}?mark=${mark}`,
                },
              }))
            : []),
        ]
      : [];
  // CLAIM-LATE-1, снимки: открытая претензия — дело ответственного, в том числе по выполненному проекту
  const claimItems: QueueItem[] = window.localStorage.getItem("rt-pf-mock-queue-claim")
    ? [
        {
          id: "project:97:claim",
          role_id: full.id,
          kind: "problem_project",
          title: "Разобрать претензию по ПР-2026-097",
          subtitle: "ООО «Демо-Сигнал» · Насосные агрегаты, этап 1",
          due_label: "later",
          action_label: "Разобрать",
          object: {
            kind: "project",
            number: "ПР-2026-097",
            path: `/eds/projects/${seg("ПР-2026-097")}`,
          },
        },
      ]
    : [];
  return [
    ...projectItems,
    ...claimItems,
    ...read()
      .orders.filter((o) => o.status === "draft")
      .map((o): QueueItem => {
        const supplier = SUPPLIERS.find((s) => s.id === o.supplierId)?.name ?? null;
        // как у BFF: черновик без поставщика — шаг «выбрать», а не «отправить» (ORDER-DATE-1)
        if (o.supplierId === NO_SUPPLIER) {
          return {
            id: `send_supplier_order:${String(o.id)}`,
            role_id: full.id,
            kind: "send_supplier_order",
            title: `Выбрать поставщика для заказа ${o.number}`,
            subtitle: "черновик создан системой",
            action_label: "Выбрать поставщика",
            action_key: "choose_supplier",
            due_label: "later",
            object: {
              kind: "supplier_order",
              number: o.number,
              path: `/erp/stock/${seg(o.number)}`,
            },
          };
        }
        return {
          id: `send_supplier_order:${String(o.id)}`,
          role_id: full.id,
          kind: "send_supplier_order",
          title: `Отправить заказ ${o.number} партнёру`,
          subtitle: supplier ?? "",
          due_label: "later",
          object: {
            kind: "supplier_order",
            number: o.number,
            ...(supplier ? { title: supplier } : {}),
            path: `/erp/stock/${seg(o.number)}`,
          },
        };
      }),
  ];
}

/** Тестам (план 0.7): черновик заказа партнёру в демо-данных — как от «Заказать по дефициту». */
export function seedDraftOrder(): string {
  const state = read();
  const source = state.orders[0];
  if (!source) throw new Error("в демо нет заказов");
  state.orderSeq += 1;
  state.nextId += 1;
  const number = `ЗП-${String(new Date().getFullYear())}-${String(state.orderSeq).padStart(3, "0")}`;
  state.orders.push({
    ...source,
    id: state.nextId,
    number,
    status: "draft",
    expectedDate: null,
    sentAt: null,
    sentTo: null,
    confirmedAt: null,
    receivedAt: null,
    cancelledAt: null,
    cancelReason: null,
    log: [],
  });
  write(state);
  return number;
}

/** Тестам (ПАРТНЁР-ЗА-2): отправленный заказ партнёра, у которого открыт Кабинет. */
export function seedCabinetPartnerOrder(): string {
  const number = seedDraftOrder();
  const state = read();
  const order = state.orders.find((o) => o.number === number);
  if (!order) throw new Error("заказ не создан");
  order.status = "sent";
  order.expectedDate = "2099-01-10";
  order.sentAt = new Date().toISOString();
  order.sentTo = "sales@steel.example";
  order.cabinetPartner = true;
  write(state);
  return number;
}

/** Строки вида «Закупки · Только просроченные» — то, что считает пункт меню «Заявки». */
export function overdueOrdersCount(): number {
  return read().orders.filter((order) => overdueDays(order) !== null).length;
}

export const erpStockHandlers = [
  http.get("*/api/v1/erp/stock/balances", ({ request }) => {
    const held = guard("erp.stock", "read");
    if ("error" in held) return held.error;
    const state = read();
    const params = new URL(request.url).searchParams;
    const words = (params.get("q") ?? "").toLowerCase().split(/\s+/).filter(Boolean);
    const only = params.get("only");
    const products = state.products.filter((p) => {
      if (words.length)
        return words.every((w) => `${p.name} ${p.article}`.toLowerCase().includes(w));
      const row = rowOf(state, p);
      return row.on_hand > 0 || row.reserved > 0 || row.incoming > 0;
    });
    const items = products
      .map((p) => rowOf(state, p))
      .filter((row) =>
        only === "reserved" ? row.reserved > 0 : only === "incoming" ? row.incoming > 0 : true,
      );
    return HttpResponse.json<StockBalanceList>({ items, rights: rights(held.user) });
  }),

  http.get("*/api/v1/erp/stock/balances/:product", ({ params }) => {
    const held = guard("erp.stock", "read");
    if ("error" in held) return held.error;
    const state = read();
    const product = state.products.find((p) => String(p.id) === String(params["product"]));
    return product
      ? HttpResponse.json<StockProduct>(presentProduct(state, product, held.user))
      : missing("product_not_found", "Товара нет.");
  }),

  http.post("*/api/v1/erp/stock/adjustments", async ({ request }) => {
    const held = guard("erp.stock", "full");
    if ("error" in held) return held.error;
    const body = (await request.json()) as StockAdjustIn;
    const state = read();
    let product = state.products.find((p) => String(p.id) === body.product_id);
    if (!product) {
      const known = CATALOG.find((c) => String(c.id) === body.product_id && c.kind === "goods");
      if (!known) return missing("product_not_found", "Товара нет.");
      product = { id: known.id, name: known.name, article: known.article, unit: "шт.", cells: [] };
      state.products.push(product);
    }
    if (body.quantity === 0) {
      return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", {
        source: "erp",
        reason: "quantity_required",
        fields: ["quantity"],
      });
    }
    const onHand = onHandOf(product);
    if (body.quantity < 0 && onHand + body.quantity < 0) {
      return conflict("not_enough_stock", "Столько свободного товара на складе нет.", {
        free: onHand,
      });
    }
    if (body.quantity < 0 && onHand + body.quantity < reservedOf(state, product.id)) {
      return conflict("below_reserved", "Остаток не может стать меньше резервов проектов.");
    }
    const cell = body.cell?.trim() ? body.cell.trim() : null;
    if (!addToCell(product, cell, body.quantity)) {
      return conflict("not_enough_stock", "В этой ячейке столько нет.");
    }
    addMovement(state, held.user, product.id, "adjustment", body.quantity, cell, body.note ?? null);
    write(state);
    return HttpResponse.json<StockProduct>(presentProduct(state, product, held.user));
  }),

  http.get("*/api/v1/erp/stock/reservations", ({ request }) => {
    const held = guard("erp.stock", "read");
    if ("error" in held) return held.error;
    const state = read();
    const number = new URL(request.url).searchParams.get("request");
    if (number && !REQUESTS.some((r) => r.number === number)) {
      return missing("calc_task_not_found", "Заявки нет среди заявок с заданием расчёта.");
    }
    const items = state.reservations
      .filter((r) => r.status === "active")
      .filter((r) => !number || r.request.slice(3) === number.slice(3))
      .map((r) => presentReservation(state, r));
    // SHIP-NEXT-1, снимки: резерв есть, а отгружать рано — договор не подписан или счёт не выставлен
    const early = !number
      ? null
      : window.localStorage.getItem("rt-pf-mock-contract-needed")
        ? "contract"
        : window.localStorage.getItem("rt-pf-mock-invoice-needed")
          ? "invoice"
          : null;
    const product = state.products[0];
    if (early && product && items.length === 0) {
      items.push(
        presentReservation(state, {
          id: 1,
          productId: product.id,
          request: number ?? "",
          lineId: 1,
          quantity: 2,
          shipped: 0,
          status: "active",
          createdAt: "2026-11-20T10:00:00+05:00",
          createdBy: held.user.name,
        }),
      );
    }
    return HttpResponse.json<StockReservationList>({
      items,
      ship_blocked:
        early && number
          ? {
              reason: early,
              who_can: [
                early === "contract"
                  ? { name: "Дарья Директорова", position: "Директор" }
                  : { name: "Вера Бухгалтерова", position: "Бухгалтер" },
              ],
              project: `ПР${number.slice(2)}`,
            }
          : null,
      client_receives:
        number && items.length > 0
          ? receives("delivery_status_changed", `Заказ по проекту ${number} отгружен`, false)
          : null,
    });
  }),

  http.delete("*/api/v1/erp/stock/reservations/:id", ({ params }) => {
    const held = guard("erp.stock", "full");
    if ("error" in held) return held.error;
    const state = read();
    const reservation = state.reservations.find((r) => String(r.id) === String(params["id"]));
    if (!reservation) return missing("reservation_not_found", "Резерва нет.");
    if (reservation.status !== "active") {
      return conflict("reservation_not_active", "Резерв уже снят или отгружен.");
    }
    reservation.status = reservation.shipped ? "fulfilled" : "released";
    if (reservation.shipped) reservation.quantity = reservation.shipped;
    write(state);
    return HttpResponse.json<StockReservation>(presentReservation(state, reservation));
  }),

  http.put("*/api/v1/erp/calc/:number/lines/:line/reserve", async ({ params, request }) => {
    const held = guard("erp.stock", "full");
    if ("error" in held) return held.error;
    const body = (await request.json()) as StockReserveIn;
    const state = read();
    const number = decodeURIComponent(String(params["number"]));
    const refused = reserveFor(state, held.user, number, Number(params["line"]), body.quantity);
    if (refused) return refused;
    write(state);
    return calcSheetResponse(number, held.user);
  }),

  http.delete("*/api/v1/erp/calc/:number/lines/:line/reserve", ({ params }) => {
    const held = guard("erp.stock", "full");
    if ("error" in held) return held.error;
    const state = read();
    const number = decodeURIComponent(String(params["number"]));
    const lineId = Number(params["line"]);
    const reservation = state.reservations.find(
      (r) => r.lineId === lineId && r.status === "active",
    );
    if (!reservation) return missing("reservation_not_found", "Резерва у этой строки нет.");
    reservation.status = reservation.shipped ? "fulfilled" : "released";
    write(state);
    return calcSheetResponse(number, held.user);
  }),

  http.get("*/api/v1/erp/calc/:number/price-requests", ({ params }) => {
    const held = guard("erp.calc", "read");
    if ("error" in held) return held.error;
    const number = decodeURIComponent(String(params["number"]));
    const items = read()
      .priceRequests.filter((p) => p.request === number)
      .map((p) => presentPriceRequest(p))
      .reverse();
    return HttpResponse.json<PriceRequestList>({ items });
  }),

  http.post("*/api/v1/erp/calc/:number/price-requests/preview", async ({ params, request }) => {
    // В-2: что увидит партнёр — название нашей карточки; слова клиента — только сотруднику и только для правки.
    const held = guard("erp.stock", "full");
    if ("error" in held) return held.error;
    const body = (await request.json()) as PriceRequestIn;
    const number = decodeURIComponent(String(params["number"]));
    // роль «партнёр» ставится при отправке: предпросмотр доступен и компании, которой в списке партнёров ещё нет
    const supplier = SUPPLIERS.find((s) => String(s.id) === body.supplier_id);
    const lines = partnerLines(number, body);
    if (lines === null) return missing("line_not_found", "Строки нет.");
    const first = lines.find((l) => l.name !== null)?.name ?? "…";
    return HttpResponse.json<PriceRequestPreview>({
      subject: `Запрос цены и срока поставки — ${first}${lines.length > 1 ? ` и ещё ${String(lines.length - 1)}` : ""}`,
      supplier: { id: body.supplier_id, name: supplier?.name ?? "Партнёр" },
      to_email: body.to_email ?? supplier?.email ?? "",
      note: body.note ?? null,
      ready: lines.every((l) => l.name !== null),
      lines,
    });
  }),

  http.post("*/api/v1/erp/calc/:number/price-requests", async ({ params, request }) => {
    const held = guard("erp.stock", "full");
    if ("error" in held) return held.error;
    const body = (await request.json()) as PriceRequestIn;
    const number = decodeURIComponent(String(params["number"]));
    const state = read();
    const supplier = SUPPLIERS.find((s) => String(s.id) === body.supplier_id);
    if (!supplier) return missing("supplier_not_found", "Партнёра нет.");
    const email = body.to_email ?? supplier.email;
    if (!email) {
      return conflict("supplier_email_required", "У партнёра нет почты: укажите адрес для письма.");
    }
    const named = partnerLines(number, body);
    if (named === null) return missing("line_not_found", "Строки нет.");
    if (named.some((l) => l.name === null)) {
      return conflict("partner_name_required", "У строки нет карточки каталога: укажите название.");
    }
    const lines = body.line_ids.map((id) => ({
      id: Number(id),
      line: lookupCalcLine(number, Number(id)),
    }));
    state.nextId += 1;
    const entry = {
      id: state.nextId,
      supplierId: supplier.id,
      request: number,
      requestedAt: new Date().toISOString(),
      requestedBy: held.user.name,
      toEmail: email,
      subject: `Запрос цены и срока поставки — ${number}`,
      note: body.note ?? null,
      status: "sent" as const,
      mailDown: (body.note ?? "").includes("[mail-down]"),
      answeredAt: null,
      answeredBy: null,
      answerNote: null,
      lines: lines.map(({ id, line }) => {
        const shown = named.find((n) => n.line_id === String(id));
        return {
          lineId: id,
          name: shown?.name ?? "",
          article: shown?.article ?? line?.article ?? "",
          quantity: line?.quantity ?? 1,
          unit: line?.unit ?? "",
        };
      }),
    };
    state.priceRequests.push(entry);
    write(state);
    return HttpResponse.json<PriceRequest>(presentPriceRequest(entry, true));
  }),

  http.get("*/api/v1/erp/stock/orders/:number/price-requests", ({ params }) => {
    const held = guard("erp.stock", "read");
    if ("error" in held) return held.error;
    const number = decodeURIComponent(String(params["number"]));
    const items = read()
      .priceRequests.filter((p) => p.order === number)
      .map((p) => presentPriceRequest(p))
      .reverse();
    return HttpResponse.json<PriceRequestList>({ items });
  }),

  http.post("*/api/v1/erp/stock/orders/:number/price-request", async ({ params, request }) => {
    // СЦ-10: «Запросить цену» из черновика — строки без цены уходят партнёру заказа.
    const held = guard("erp.stock", "full");
    if ("error" in held) return held.error;
    const body = (await request.json().catch(() => ({}))) as SupplierOrderPriceRequestIn;
    const state = read();
    const order = findOrder(state, String(params["number"]));
    if (!order) return orderMissing();
    if (order.status !== "draft")
      return conflict("order_not_draft", "Запрос цены — только из черновика.");
    const lines = order.lines.filter((l) => l.unitPrice === null);
    if (lines.length === 0) return conflict("nothing_to_price", "У всех строк уже есть цена.");
    const supplier = SUPPLIERS.find((s) => s.id === order.supplierId);
    const email = body.to_email ?? supplier?.email ?? null;
    if (!email) {
      return conflict("supplier_email_required", "У партнёра нет почты: укажите адрес для письма.");
    }
    state.nextId += 1;
    const entry = {
      id: state.nextId,
      supplierId: order.supplierId,
      request: "",
      order: order.number,
      requestedAt: new Date().toISOString(),
      requestedBy: held.user.name,
      toEmail: email,
      subject: `Запрос цены и срока поставки — ${lines[0]?.name ?? ""}`,
      note: body.note ?? null,
      // как на сервере: передача почте проходит (`sent`), итог «почта не настроена» приходит позже событием CRM и виден
      // на следующем чтении карточки. Метка [mail-down] в комментарии имитирует этот итог (ФРОНТ-1.6)
      status: "sent" as const,
      mailDown: (body.note ?? "").includes("[mail-down]"),
      answeredAt: null,
      answeredBy: null,
      answerNote: null,
      lines: lines.map((l) => ({
        lineId: l.id,
        name: l.name,
        article: l.article,
        quantity: l.quantity,
        unit: l.unit,
      })),
    };
    state.priceRequests.push(entry);
    write(state);
    return HttpResponse.json<PriceRequest>(presentPriceRequest(entry));
  }),

  http.post("*/api/v1/erp/price-requests/:id/answer", async ({ params, request }) => {
    const held = guard("erp.stock", "full");
    if ("error" in held) return held.error;
    const body = (await request.json().catch(() => ({}))) as PriceRequestAnswerIn;
    const state = read();
    const entry = state.priceRequests.find((p) => String(p.id) === String(params["id"]));
    if (!entry) return missing("request_not_found", "Запроса нет.");
    if (entry.answeredAt) return conflict("already_answered", "Ответ партнёра уже отмечен.");
    entry.answeredAt = new Date().toISOString();
    entry.answeredBy = held.user.name;
    entry.answerNote = body.note ?? null;
    write(state);
    return HttpResponse.json<PriceRequest>(presentPriceRequest(entry));
  }),

  http.post("*/api/v1/erp/price-requests/:id/answer-on-behalf", async ({ params, request }) => {
    // ПАРТНЁР-ЗА-1: ответ партнёра вносит сотрудник; те же последствия, что у ответа из кабинета, плюс откуда он пришёл
    const held = guard("erp.stock", "full");
    if ("error" in held) return held.error;
    const body = (await request.json()) as PriceRequestAnswerOnBehalfIn;
    const state = read();
    const entry = state.priceRequests.find((p) => String(p.id) === String(params["id"]));
    if (!entry) return missing("request_not_found", "Запроса нет.");
    if (entry.answeredAt) return conflict("already_answered", "Ответ партнёра уже отмечен.");
    for (const row of body.lines) {
      const line = entry.lines.find((l) => String(l.lineId) === row.id);
      if (!line) return missing("request_not_found", "Строки нет.");
      line.answerNoOffer = row.no_offer ?? false;
      line.answerPrice = row.no_offer ? null : (row.unit_price ?? null);
      line.answerLeadDays = row.no_offer ? null : (row.lead_days ?? null);
      line.answerAvailability = row.no_offer ? null : (row.availability ?? null);
      line.answerAnalogue = row.no_offer ? null : (row.analogue ?? null);
    }
    // как настоящий ERP: цены ответа ложатся в строки черновика заказа, из которого ушёл запрос
    const order = entry.order ? findOrder(state, entry.order) : undefined;
    if (order && order.status === "draft") {
      for (const row of body.lines) {
        const price = row.no_offer ? null : (row.unit_price ?? null);
        const target = order.lines.find((l) => String(l.id) === row.id);
        if (target && price !== null) target.unitPrice = price;
      }
      if (body.currency) order.currency = body.currency;
    }
    entry.answeredAt = new Date().toISOString();
    entry.answerNote = body.note ?? null;
    entry.answerCurrency = body.currency ?? null;
    entry.answerSource = {
      channel: body.channel,
      from: body.from_name,
      occurredOn: body.occurred_on,
      by: held.user.name,
    };
    write(state);
    return HttpResponse.json<PriceRequest>(presentPriceRequest(entry));
  }),

  // ДК-5: ссылки партнёра на запрос цены и заказ; ERP отдаёт их тому, кто отправляет документ (`erp.stock`)
  http.get("*/api/v1/erp/stock/orders/:number/partner-links", ({ params }) => {
    const held = guard("erp.stock", "read");
    if ("error" in held) return held.error;
    const order = read().orders.find(
      (o) => o.number === decodeURIComponent(String(params["number"])),
    );
    if (!order) return orderMissing();
    return HttpResponse.json(
      partnerLinksOf(
        read(),
        `order:${order.number}`,
        order.status !== "draft",
        order.status === "sent",
      ),
    );
  }),

  http.post("*/api/v1/erp/stock/orders/:number/partner-links/revoke", ({ params }) => {
    const held = guard("erp.stock", "full");
    if ("error" in held) return held.error;
    const state = read();
    const order = state.orders.find(
      (o) => o.number === decodeURIComponent(String(params["number"])),
    );
    if (!order) return orderMissing();
    return HttpResponse.json(
      revokePartnerLinks(
        state,
        `order:${order.number}`,
        order.status !== "draft",
        order.status === "sent",
      ),
    );
  }),

  http.get("*/api/v1/erp/price-requests/:id/partner-links", ({ params }) => {
    const held = guard("erp.calc", "read");
    if ("error" in held) return held.error;
    const entry = read().priceRequests.find((p) => String(p.id) === String(params["id"]));
    if (!entry) return missing("request_not_found", "Запроса нет.");
    return HttpResponse.json(
      partnerLinksOf(read(), `request:${String(entry.id)}`, entry.status === "sent", false),
    );
  }),

  http.post("*/api/v1/erp/price-requests/:id/partner-links/revoke", ({ params }) => {
    const held = guard("erp.stock", "full");
    if ("error" in held) return held.error;
    const state = read();
    const entry = state.priceRequests.find((p) => String(p.id) === String(params["id"]));
    if (!entry) return missing("request_not_found", "Запроса нет.");
    return HttpResponse.json(
      revokePartnerLinks(state, `request:${String(entry.id)}`, entry.status === "sent", false),
    );
  }),

  http.get("*/api/v1/erp/stock/suppliers", ({ request }) => {
    const held = guard("erp.stock", "read");
    if ("error" in held) return held.error;
    const q = (new URL(request.url).searchParams.get("q") ?? "").toLowerCase();
    return HttpResponse.json<StockSupplierList>({
      items: SUPPLIERS.filter((s) => `${s.name} ${s.inn}`.toLowerCase().includes(q)).map((s) => ({
        id: String(s.id),
        name: s.name,
        inn: s.inn,
        email: s.email,
      })),
    });
  }),

  http.get("*/api/v1/erp/stock/orders", ({ request }) => {
    const held = guard("erp.stock", "read");
    if ("error" in held) return held.error;
    const state = read();
    const params = new URL(request.url).searchParams;
    const status = params.get("status");
    const q = (params.get("q") ?? "").toLowerCase();
    const supplierId = params.get("supplier_id");
    const items = state.orders
      .filter((o) => !status || o.status === status)
      .filter((o) => params.get("overdue") !== "true" || overdueDays(o) !== null)
      .filter((o) => !supplierId || String(o.supplierId) === supplierId)
      .filter(
        (o) =>
          !q ||
          o.number.toLowerCase().includes(q) ||
          o.lines.some((l) => l.name.toLowerCase().includes(q)),
      )
      .map((o) => orderRow(o, held.user))
      .reverse();
    return HttpResponse.json<SupplierOrderList>({
      items,
      rights: { ...rights(held.user), prices: pricesVisible(held.user) },
    });
  }),

  http.get("*/api/v1/erp/stock/overdue", () => {
    const held = guard("erp.stock", "full");
    if ("error" in held) return held.error;
    const state = read();
    return HttpResponse.json<SupplierOrderList>({
      items: state.orders.filter((o) => overdueDays(o) !== null).map((o) => orderRow(o, held.user)),
      rights: { ...rights(held.user), prices: pricesVisible(held.user) },
    });
  }),

  http.post("*/api/v1/erp/stock/orders/from-request", async ({ request }) => {
    const held = guard("erp.stock", "full");
    if ("error" in held) return held.error;
    const body = (await request.json()) as SupplierOrderFromRequest;
    const state = read();
    const supplier = SUPPLIERS.find((s) => String(s.id) === body.supplier_id);
    if (!supplier) return refusedSupplier(body.supplier_id);
    const lines = shortageLines(state, body.request);
    if (lines === null)
      return missing("calc_task_not_found", "Заявки нет среди заявок с заданием расчёта.");
    if (lines.length === 0) {
      const orders = coveringOrders(state, body.request);
      return conflict(
        "no_shortage",
        "Дефицита нет: всё удержано резервом или уже заказано.",
        orders.length > 0 ? { orders } : {},
      );
    }
    const order = createOrder(
      state,
      held.user,
      supplier.id,
      null,
      `Дефицит проекта ${body.request}`,
      "UZS",
      lines,
    );
    write(state);
    return HttpResponse.json<SupplierOrderDetail>(presentOrder(state, order, held.user), {
      status: 201,
    });
  }),

  http.post("*/api/v1/erp/stock/orders", async ({ request }) => {
    const held = guard("erp.stock", "full");
    if ("error" in held) return held.error;
    const body = (await request.json()) as SupplierOrderCreate;
    const state = read();
    const supplier = SUPPLIERS.find((s) => String(s.id) === body.supplier_id);
    if (!supplier) return refusedSupplier(body.supplier_id);
    const lines = linesFrom(state, body.lines, held.user);
    if ("error" in lines) return lines.error;
    const order = createOrder(
      state,
      held.user,
      supplier.id,
      body.expected_date ?? null,
      body.note ?? "",
      body.currency ?? "UZS",
      lines.lines,
      body.partner_note ?? "",
    );
    write(state);
    return HttpResponse.json<SupplierOrderDetail>(presentOrder(state, order, held.user), {
      status: 201,
    });
  }),

  http.get("*/api/v1/erp/stock/orders/:number", ({ params }) => {
    const held = guard("erp.stock", "read");
    if ("error" in held) return held.error;
    const state = read();
    const order = findOrder(state, String(params["number"]));
    return order
      ? HttpResponse.json<SupplierOrderDetail>(presentOrder(state, order, held.user))
      : orderMissing();
  }),

  http.patch("*/api/v1/erp/stock/orders/:number", async ({ params, request }) => {
    const held = guard("erp.stock", "full");
    if ("error" in held) return held.error;
    const body = (await request.json()) as SupplierOrderPatch;
    const state = read();
    const order = findOrder(state, String(params["number"]));
    if (!order) return orderMissing();
    if (order.status === "received" || order.status === "cancelled") {
      return conflict("order_closed", "Заказ закрыт: изменить его нельзя.");
    }
    const partnerNoteChanged =
      body.partner_note !== undefined && body.partner_note !== (order.partnerNote ?? "");
    if (
      (body.lines !== undefined || body.supplier_id !== undefined || partnerNoteChanged) &&
      order.status !== "draft"
    ) {
      return conflict(
        "order_not_draft",
        "Состав, партнёра и комментарий партнёру можно менять только в черновике.",
      );
    }
    if (body.supplier_id !== undefined) order.supplierId = Number(body.supplier_id);
    if ("expected_date" in body) {
      const next = body.expected_date ?? null;
      if (order.status !== "draft" && next !== order.expectedDate) {
        return conflict(
          "expected_date_by_action",
          "Дату отправленного заказа меняют кнопкой «Изменить ожидаемую дату»: там дата и причина.",
        );
      }
      order.expectedDate = next;
    }
    if (body.note !== undefined) order.note = body.note;
    if (body.partner_note !== undefined) order.partnerNote = body.partner_note;
    if (body.lines) {
      const lines = linesFrom(state, body.lines, held.user, order);
      if ("error" in lines) return lines.error;
      order.lines = lines.lines;
    }
    log(order, held.user, "edited");
    write(state);
    return HttpResponse.json<SupplierOrderDetail>(presentOrder(state, order, held.user));
  }),

  http.post("*/api/v1/erp/stock/orders/:number/send", async ({ params, request }) => {
    const held = guard("erp.stock", "full");
    if ("error" in held) return held.error;
    const body = (await request.json().catch(() => ({}))) as SupplierOrderSendIn;
    const state = read();
    const order = findOrder(state, String(params["number"]));
    if (!order) return orderMissing();
    const resend = resendDue(order);
    if (order.status !== "draft" && !resend) return transitionError(order);
    const gaps = sendGaps(order);
    if (!resend && (gaps.prices > 0 || gaps.date)) {
      return HttpResponse.json(
        {
          code: "CONFLICT",
          message: "Не хватает цены или ожидаемой даты.",
          source: "erp",
          details: {
            reason: "order_incomplete",
            missing_prices: gaps.prices,
            missing_date: gaps.date,
          },
        },
        { status: 409 },
      );
    }
    const supplier = SUPPLIERS.find((s) => s.id === order.supplierId);
    const email = body.to_email ?? supplier?.email ?? null;
    if (!email)
      return conflict("supplier_email_required", "У партнёра нет почты: укажите адрес для письма.");
    // СНАБ-2: названия для партнёра из окна отправки; строка без названия не уходит
    for (const given of body.partner_names ?? []) {
      const line = order.lines.find((l) => String(l.id) === given.line_id && l.needsName);
      if (!line) continue;
      line.name = given.name.trim();
      if (given.article?.trim()) line.article = given.article.trim();
      line.needsName = false;
    }
    if (order.lines.some((l) => l.needsName)) {
      return conflict("partner_name_required", "Укажите, как назвать строки партнёру.");
    }
    order.status = "sent";
    order.sentAt = new Date().toISOString();
    order.sentTo = email;
    order.linkDead = false;
    // the partner contact with Cabinet access gets a new link; a typed address gets the letter without one
    const key = `order:${order.number}`;
    const links = state.partnerLinks?.[key];
    if (resend && links && email === supplier?.email) {
      (state.partnerLinks ??= {})[key] = [seedPartnerLink(), ...links];
    }
    // письмо уходит через почтовый сервис — сразу после отправки итога ещё нет (0.10, FR-12)
    order.mail = { state: "queued", reason: null };
    log(order, held.user, "sent", email);
    write(state);
    return HttpResponse.json<SupplierOrderDetail>(presentOrder(state, order, held.user));
  }),

  http.post("*/api/v1/erp/stock/orders/:number/confirm", async ({ params, request }) => {
    const held = guard("erp.stock", "full");
    if ("error" in held) return held.error;
    const body = (await request.json().catch(() => ({}))) as SupplierOrderConfirmIn;
    const state = read();
    const order = findOrder(state, String(params["number"]));
    if (!order) return orderMissing();
    if (order.status !== "sent") return transitionError(order);
    const date = body.expected_date ?? order.expectedDate;
    if (!date) return conflict("expected_date_required", "Укажите ожидаемую дату поставки.");
    // ЗАКАЗ-2: письмо не ушло — подтверждение только с «передан вручную»
    const manual = order.mail?.state === "failed";
    if (manual && body.delivery !== "manual") {
      return conflict("delivery_required", "Письмо не ушло: укажите, как партнёр получил заказ.");
    }
    order.status = "confirmed";
    order.expectedDate = date;
    order.confirmedAt = new Date().toISOString();
    order.confirmSource = body.source ?? undefined;
    order.confirmPerson = body.person?.trim() || null;
    order.confirmOccurredOn = body.occurred_on ?? null;
    order.confirmComment = body.comment?.trim() || null;
    order.confirmedBy = held.user.name;
    order.handedManually = manual;
    const note = body.delivery_note?.trim();
    order.handedNote = manual && note ? note : null;
    log(
      order,
      held.user,
      "confirmed",
      manual ? `${date} · передан вручную${note ? `: ${note}` : ""}` : date,
    );
    write(state);
    return HttpResponse.json<SupplierOrderDetail>(presentOrder(state, order, held.user));
  }),

  http.post("*/api/v1/erp/stock/orders/:number/expected-date", async ({ params, request }) => {
    const held = guard("erp.stock", "full");
    if ("error" in held) return held.error;
    const body = (await request.json()) as SupplierOrderExpectedDateIn;
    const state = read();
    const order = findOrder(state, String(params["number"]));
    if (!order) return orderMissing();
    if (order.status === "received" || order.status === "cancelled") {
      return conflict("order_closed", "Заказ закрыт: изменить его нельзя.");
    }
    if (order.status === "draft") return transitionError(order);
    if (!body.reason.trim()) return conflict("reason_required", "Укажите причину.");
    if (body.expected_date === order.expectedDate) {
      return conflict("expected_date_unchanged", "Эта дата уже стоит в заказе: выберите другую.");
    }
    if (body.expected_date < today()) {
      return conflict("expected_date_past", "Новая дата уже прошла: выберите сегодня или позже.");
    }
    const words = (iso: string) => iso.split("-").reverse().join(".");
    const old = order.expectedDate ? words(order.expectedDate) : "не задана";
    order.expectedDate = body.expected_date;
    log(
      order,
      held.user,
      "edited",
      `Ожидаемая дата: ${old} → ${words(body.expected_date)}. ${body.reason}`,
    );
    write(state);
    return HttpResponse.json<SupplierOrderDetail>(presentOrder(state, order, held.user));
  }),

  http.post("*/api/v1/erp/stock/orders/:number/ship", async ({ params, request }) => {
    const held = guard("erp.stock", "full");
    if ("error" in held) return held.error;
    const body = (await request.json().catch(() => ({}))) as Partial<SupplierOrderShipIn>;
    const state = read();
    const order = findOrder(state, String(params["number"]));
    if (!order) return orderMissing();
    const doc = body.supplier_doc?.trim();
    const person = body.person?.trim();
    if (!doc || !body.source || !person || !body.occurred_on) {
      return missing("validation_error", "Укажите накладную, как, кто у партнёра и когда.");
    }
    if (order.status !== "confirmed") {
      return conflict("order_not_confirmed", "Это возможно только по подтверждённому заказу.");
    }
    order.shipments ??= [];
    if (order.shipments.some((n) => n.supplierDoc.toLowerCase() === doc.toLowerCase())) {
      return conflict("shipment_notice_duplicate", "Эта накладная уже записана.");
    }
    order.shipments.push({
      id: order.shipments.length + 1,
      supplierDoc: doc,
      carrier: body.carrier?.trim() || null,
      trackingNumber: body.tracking_number?.trim() || null,
      shippedOn: body.shipped_on ?? null,
      source: body.source,
      sourcePerson: person,
      occurredOn: body.occurred_on,
      comment: body.comment?.trim() || null,
      recordedBy: held.user.name,
      at: new Date().toISOString(),
    });
    write(state);
    return HttpResponse.json<SupplierOrderDetail>(presentOrder(state, order, held.user));
  }),

  http.post("*/api/v1/erp/stock/orders/:number/cancel", async ({ params, request }) => {
    const held = guard("erp.stock", "full");
    if ("error" in held) return held.error;
    const body = (await request.json().catch(() => ({}))) as Partial<SupplierOrderCancelIn>;
    if (!body.reason?.trim()) return conflict("cancel_reason_required", "Укажите причину отмены.");
    const state = read();
    const order = findOrder(state, String(params["number"]));
    if (!order) return orderMissing();
    if (order.status === "received" || order.status === "cancelled") return transitionError(order);
    if (order.lines.some((l) => l.received > 0)) {
      return conflict("order_has_receipts", "По заказу уже есть приёмка: отменить его нельзя.");
    }
    order.status = "cancelled";
    order.cancelledAt = new Date().toISOString();
    order.cancelReason = body.reason ?? null;
    log(order, held.user, "cancelled", body.reason ?? null);
    write(state);
    return HttpResponse.json<SupplierOrderDetail>(presentOrder(state, order, held.user));
  }),

  http.post("*/api/v1/erp/stock/orders/:number/receipts", async ({ params, request }) => {
    const held = guard("erp.stock", "full");
    if ("error" in held) return held.error;
    const body = (await request.json()) as SupplierOrderReceiptIn;
    const state = read();
    const order = findOrder(state, String(params["number"]));
    if (!order) return orderMissing();
    if (order.status !== "confirmed") {
      return conflict("order_not_confirmed", "Это возможно только по подтверждённому заказу.");
    }
    for (const item of body.lines) {
      const line = order.lines.find((l) => String(l.id) === item.order_line_id);
      if (!line) return missing("line_not_found", "Строки нет в этом заказе.");
      if (item.quantity > line.quantity - line.received) {
        return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", {
          source: "erp",
          reason: "quantity_out_of_range",
          fields: ["quantity"],
          max: line.quantity - line.received,
        });
      }
      const problem = receiptProblem(
        state,
        state.products.find((p) => p.id === line.productId),
        item,
      );
      if (problem) return problem;
    }
    state.nextId += 1;
    const receipt = {
      id: state.nextId,
      orderNumber: order.number,
      receivedAt: new Date().toISOString(),
      receivedBy: held.user.name,
      supplierDoc: body.supplier_doc ?? null,
      note: body.note ?? null,
      lines: [] as MockReceiptLine[],
    };
    const received = new Map<string, number>(); // единица строки заказа → принято (как журнал ERP, СЦ-10)
    for (const item of body.lines) {
      const line = order.lines.find((l) => String(l.id) === item.order_line_id);
      if (!line) continue;
      const cell = item.cell?.trim() ? item.cell.trim() : null;
      let product = state.products.find((p) => p.id === line.productId);
      if (!product) {
        product = {
          id: line.productId,
          name: line.name,
          article: line.article,
          unit: line.unit,
          cells: [],
        };
        state.products.push(product);
      }
      addToCell(product, cell, item.quantity);
      addMovement(state, held.user, product.id, "receipt", item.quantity, cell, order.number);
      line.received += item.quantity;
      const numbers = recordUnits(
        state,
        product,
        item,
        order,
        line,
        receipt.receivedAt,
        receipt.supplierDoc,
      );
      receipt.lines.push({
        orderLineId: line.id,
        productId: line.productId,
        name: line.name,
        quantity: item.quantity,
        cell,
        units: numbers,
        expiry: product.tracking === "lot" ? (item.expiry_date ?? null) : null,
        docNumber: product.requiresDoc ? (item.doc_number?.trim() ?? null) : null,
        docValidUntil: product.requiresDoc ? (item.doc_valid_until ?? null) : null,
      });
      received.set(line.unit, (received.get(line.unit) ?? 0) + item.quantity);
      if (line.request !== null && line.lineId !== null) {
        const held_ = state.reservations.find(
          (r) => r.lineId === line.lineId && r.status === "active",
        );
        const wanted = lookupCalcLine(line.request, line.lineId)?.quantity ?? item.quantity;
        const have = held_ ? held_.quantity : 0;
        const add = Math.min(item.quantity, Math.max(wanted - have, 0));
        if (add > 0 && held_) held_.quantity += add;
        if (add > 0 && !held_) {
          state.nextId += 1;
          state.reservations.push({
            id: state.nextId,
            productId: product.id,
            request: line.request,
            lineId: line.lineId,
            quantity: add,
            shipped: 0,
            status: "active",
            createdAt: new Date().toISOString(),
            createdBy: held.user.name,
          });
        }
      }
    }
    state.receipts.push(receipt);
    log(
      order,
      held.user,
      "receipt",
      `${[...received].map(([unit, amount]) => (unit ? `${formatQuantity(amount)}\u00a0${unit}` : formatQuantity(amount))).join(", ")}${body.supplier_doc ? ` · накладная ${body.supplier_doc}` : ""}`,
    );
    if (order.lines.every((l) => l.received >= l.quantity)) {
      order.status = "received";
      order.receivedAt = new Date().toISOString();
      log(order, held.user, "received");
    }
    write(state);
    return HttpResponse.json<SupplierOrderDetail>(presentOrder(state, order, held.user));
  }),

  http.get("*/api/v1/erp/stock/receipts", () => {
    const held = guard("erp.stock", "read");
    if ("error" in held) return held.error;
    const state = read();
    const pending = state.orders
      .filter((o) => o.status === "confirmed")
      .flatMap((o) =>
        o.lines
          .filter((l) => l.received < l.quantity)
          .map((l) => ({
            order_number: o.number,
            order_path: `/erp/stock/${seg(o.number)}`,
            supplier: SUPPLIERS.find((s) => s.id === o.supplierId)?.name ?? "—",
            expected_date: o.expectedDate,
            overdue: overdueDays(o) !== null,
            order_line_id: String(l.id),
            name: l.name,
            item: itemRefOf(l.productId, l.name),
            article: l.article,
            unit: l.unit,
            quantity: l.quantity,
            received_quantity: l.received,
            request: l.request ? refOf(l.request) : null,
            tracking: state.products.find((p) => p.id === l.productId)?.tracking ?? "none",
            requires_doc: state.products.find((p) => p.id === l.productId)?.requiresDoc ?? false,
          })),
      );
    const done = [...state.receipts].reverse().map((r) => {
      const order = state.orders.find((o) => o.number === r.orderNumber);
      return {
        id: String(r.id),
        order_number: r.orderNumber,
        order_path: `/erp/stock/${seg(r.orderNumber)}`,
        supplier: SUPPLIERS.find((s) => s.id === order?.supplierId)?.name ?? "—",
        received_at: r.receivedAt,
        received_by: staffRef(r.receivedBy),
        supplier_doc: r.supplierDoc,
        quantity: r.lines.reduce((sum, l) => sum + l.quantity, 0),
        lines: r.lines.map((l) => receiptLine(l, order)),
      };
    });
    return HttpResponse.json<StockReceipts>({ pending, done, rights: rights(held.user) });
  }),

  http.get("*/api/v1/erp/stock/shipments", ({ request }) => {
    const held = guard("erp.stock", "read");
    if ("error" in held) return held.error;
    const number = new URL(request.url).searchParams.get("request");
    const items = read()
      .shipments.filter((s) => !number || s.request.slice(3) === number.slice(3))
      .map((s) => presentShipment(s))
      .reverse();
    return HttpResponse.json<StockShipmentList>({ items, rights: rights(held.user) });
  }),

  http.post("*/api/v1/erp/stock/shipments", async ({ request }) => {
    const held = guard("erp.stock", "full");
    if ("error" in held) return held.error;
    const body = (await request.json()) as StockShipIn;
    const state = read();
    if (!REQUESTS.find((r) => r.number === body.request)?.project) {
      return conflict(
        "fulfillment_not_ready",
        "Проект ещё не подписан: отгрузка возможна после подписания договора.",
      );
    }
    const picked: {
      reservation: MockReservation;
      product: MockProduct;
      quantity: number;
      chosen: { unit: MockUnit; size: number }[];
    }[] = [];
    for (const item of body.lines) {
      const reservation = state.reservations.find((r) => String(r.id) === item.reservation_id);
      if (!reservation || reservation.request !== body.request) {
        return missing("reservation_not_found", "Резерва этой заявки нет.");
      }
      if (reservation.status !== "active") {
        return conflict("reservation_not_active", "Резерв уже снят или отгружен.");
      }
      if (item.quantity > remaining(reservation)) {
        return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", {
          source: "erp",
          reason: "quantity_out_of_range",
          fields: ["quantity"],
          max: remaining(reservation),
        });
      }
      const product = state.products.find((p) => p.id === reservation.productId);
      if (!product) return missing("product_not_found", "Товара нет.");
      const chosen: { unit: MockUnit; size: number }[] = [];
      if ((product.tracking ?? "none") !== "none") {
        const picks = item.units ?? [];
        if (picks.length === 0) {
          return erpField("units_required", "units", "Выберите серийные номера или партии.", {
            expected: item.quantity,
          });
        }
        for (const pick of picks) {
          const unit = unitsOf(state).find((u) => String(u.id) === pick.unit_id);
          if (!unit || unit.productId !== product.id) {
            return missing("unit_not_found", "Такой единицы этого товара на складе нет.");
          }
          const size = unit.kind === "serial" ? 1 : (pick.quantity ?? 1);
          if (size > availableOf(unit)) {
            return conflict("unit_not_available", `${unit.number} уже отгружен.`, {
              number: unit.number,
              max: availableOf(unit),
            });
          }
          chosen.push({ unit, size });
        }
        const total = chosen.reduce((sum, c) => sum + c.size, 0);
        if (total !== item.quantity) {
          return erpField(
            "units_count_mismatch",
            "units",
            "Выберите столько номеров, сколько отгружаете.",
            {
              expected: item.quantity,
              given: total,
            },
          );
        }
      }
      picked.push({ reservation, product, quantity: item.quantity, chosen });
    }
    state.shipSeq += 1;
    state.nextId += 1;
    const shipment = {
      id: state.nextId,
      number: `ОТГ-${String(new Date().getFullYear())}-${String(state.shipSeq).padStart(3, "0")}`,
      request: body.request,
      tracking: body.tracking ?? null,
      carrier: body.carrier ?? null,
      note: body.note ?? null,
      shippedAt: new Date().toISOString(),
      shippedBy: held.user.name,
      lines: [] as MockStock["shipments"][number]["lines"],
    };
    for (const { reservation, product, quantity, chosen } of picked) {
      const first = shipment.lines.length;
      let left = quantity;
      for (const cell of [...product.cells].sort((a, b) => b.onHand - a.onHand)) {
        if (left <= 0) break;
        const part = Math.min(cell.onHand, left);
        if (part <= 0) continue;
        cell.onHand -= part;
        left -= part;
        shipment.lines.push({
          productId: product.id,
          name: product.name,
          quantity: part,
          cell: cell.cell,
        });
        addMovement(state, held.user, product.id, "shipment", -part, cell.cell, shipment.number);
      }
      reservation.shipped += quantity;
      if (reservation.shipped >= reservation.quantity) reservation.status = "fulfilled";
      const line = shipment.lines[first];
      if (line && chosen.length > 0) {
        line.units = chosen.map(({ unit, size }) => ({ number: unit.number, quantity: size }));
        for (const { unit, size } of chosen) {
          unit.shipped += size;
          unit.destinations.push({
            shipmentNumber: shipment.number,
            shippedAt: shipment.shippedAt,
            quantity: size,
            request: body.request,
          });
        }
      }
    }
    state.shipments.push(shipment);
    write(state);
    return HttpResponse.json<StockShipment>(presentShipment(shipment), { status: 201 });
  }),

  http.get("*/api/v1/erp/stock/trace", ({ request }) => {
    const held = guard("erp.stock", "read");
    if ("error" in held) return held.error;
    const text = (new URL(request.url).searchParams.get("q") ?? "").trim().toLowerCase();
    const state = read();
    const found =
      text.length < 2
        ? []
        : unitsOf(state)
            .filter((u) => u.number.toLowerCase().includes(text))
            .sort(
              (a, b) =>
                Number(a.number.toLowerCase() !== text) - Number(b.number.toLowerCase() !== text) ||
                a.number.localeCompare(b.number),
            );
    const items = found.map((u) => {
      const product = state.products.find((p) => p.id === u.productId);
      return {
        ...unitRef(u),
        quantity: u.quantity,
        shipped_quantity: u.shipped,
        status: availableOf(u) > 0 ? ("in_stock" as const) : ("shipped" as const),
        product: {
          id: String(u.productId),
          item: itemRefOf(u.productId, product?.name ?? "Товар"),
          name: product?.name ?? "Товар",
          article: product?.article ?? "",
        },
        origin: {
          received_at: u.receivedAt,
          supplier_doc: u.supplierDoc,
          order_number: u.orderNumber,
          order_path: `/erp/stock/${seg(u.orderNumber)}`,
          supplier: SUPPLIERS.find((x) => x.id === u.supplierId)?.name ?? "—",
          manufacturer: product?.brand ?? null,
          doc_number: u.docNumber,
          doc_valid_until: u.docValidUntil,
          request: u.request ? refOf(u.request) : null,
        },
        destinations: u.destinations.map((d) => ({
          shipment_number: d.shipmentNumber,
          shipped_at: d.shippedAt,
          quantity: d.quantity,
          request: refOf(d.request),
        })),
      };
    });
    return HttpResponse.json<StockTraceList>({ items });
  }),
];

// --- общие помощники обработчиков ----------------------------------------------------------------

/** Строки запроса так, как их увидит партнёр: карточка каталога или название, подтверждённое сотрудником; иначе `null`. */
function partnerLines(number: string, body: PriceRequestIn): PriceRequestPreview["lines"] | null {
  const confirmed = new Map((body.partner_names ?? []).map((row) => [row.line_id, row]));
  const rows: PriceRequestPreview["lines"] = [];
  for (const id of body.line_ids) {
    const line = lookupCalcLine(number, Number(id));
    if (line === null) return null;
    const staff = confirmed.get(id);
    const staffName = staff?.name.trim() ?? "";
    const named = staffName !== "";
    rows.push({
      line_id: id,
      name: named ? staffName : line.productId === null ? null : line.name,
      article: staff?.article?.trim() || (line.productId === null ? "" : line.article),
      source: named ? "staff" : line.productId === null ? "missing" : "card",
      client_name: line.name,
      quantity: line.quantity,
      unit: line.unit,
    });
  }
  return rows;
}

function presentPriceRequest(
  p: ReturnType<typeof read>["priceRequests"][number],
  fresh = false,
): PriceRequest {
  const supplier = SUPPLIERS.find((s) => s.id === p.supplierId);
  return {
    id: String(p.id),
    supplier: { id: String(p.supplierId), name: supplier?.name ?? "Партнёр" },
    request: p.request || null,
    order: p.order ?? null,
    requested_at: p.requestedAt,
    requested_by: staffRef(p.requestedBy),
    to_email: p.toEmail,
    subject: p.subject,
    note: p.note,
    status: p.mailDown && !fresh ? "failed" : p.status,
    error: p.mailDown && !fresh ? "smtp_not_configured" : null,
    answered_at: p.answeredAt,
    answered_by: staffRef(p.answeredBy),
    answer_note: p.answerNote,
    answer_currency: p.answerCurrency ?? null,
    answer_source: p.answerSource
      ? {
          channel: p.answerSource.channel as PriceRequestAnswerChannel,
          from_name: p.answerSource.from,
          occurred_on: p.answerSource.occurredOn,
          recorded_by: staffRef(p.answerSource.by),
        }
      : null,
    lines: p.lines.map((l) => ({
      id: String(l.lineId),
      line_id: String(l.lineId),
      name: l.name,
      article: l.article,
      quantity: l.quantity,
      unit: l.unit,
      answer_price: l.answerPrice ?? null,
      answer_lead_days: l.answerLeadDays ?? null,
      answer_availability: l.answerAvailability ?? null,
      answer_analogue: l.answerAnalogue ?? null,
      answer_no_offer: l.answerNoOffer ?? false,
    })),
  };
}

function presentShipment(s: ReturnType<typeof read>["shipments"][number]): StockShipment {
  return {
    id: String(s.id),
    number: s.number,
    request: refOf(s.request),
    tracking: s.tracking,
    carrier: s.carrier,
    note: s.note,
    shipped_at: s.shippedAt,
    shipped_by: staffRef(s.shippedBy),
    lines: s.lines.map((l) => ({
      product_id: String(l.productId),
      item: itemRefOf(l.productId, l.name),
      name: l.name,
      quantity: l.quantity,
      cell: l.cell,
      units: l.units ?? [],
    })),
  };
}

type NewLine = MockOrder["lines"][number];

function linesFrom(
  state: MockStock,
  input: SupplierOrderCreate["lines"],
  user: Me,
  existing?: MockOrder,
): { lines: NewLine[] } | { error: Response } {
  const prices = pricesVisible(user);
  const lines: NewLine[] = [];
  for (const item of input) {
    if (item.unit_price !== undefined && item.unit_price !== null && !prices) {
      return {
        error: failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.", {
          source: "erp",
          reason: "prices_forbidden",
          fields: ["unit_price"],
        }),
      };
    }
    const product =
      state.products.find((p) => String(p.id) === item.product_id) ??
      CATALOG.find((p) => String(p.id) === item.product_id && p.kind === "goods");
    if (!product) {
      return { error: missing("product_not_found", "Товара нет в каталоге.") };
    }
    const kept = item.id ? existing?.lines.find((l) => String(l.id) === item.id) : undefined;
    if (item.id && !kept) return { error: missing("line_not_found", "Строки нет в этом заказе.") };
    state.nextId += 1;
    lines.push({
      id: kept?.id ?? state.nextId,
      productId: Number(item.product_id),
      name: item.name || product.name,
      article: item.article || product.article,
      unit: item.unit || ("unit" in product ? product.unit : "шт."),
      quantity: item.quantity,
      received: kept?.received ?? 0,
      unitPrice: item.unit_price !== undefined ? item.unit_price : (kept?.unitPrice ?? null),
      request: "request" in item ? (item.request ?? null) : (kept?.request ?? null),
      lineId:
        "line_id" in item ? (item.line_id ? Number(item.line_id) : null) : (kept?.lineId ?? null),
    });
  }
  return { lines };
}

function createOrder(
  state: MockStock,
  user: Me,
  supplierId: number,
  expectedDate: string | null,
  note: string,
  currency: string,
  lines: NewLine[],
  partnerNote = "",
): MockOrder {
  state.orderSeq += 1;
  state.nextId += 1;
  const now = new Date().toISOString();
  const order: MockOrder = {
    id: state.nextId,
    number: `ЗП-${String(new Date().getFullYear())}-${String(state.orderSeq).padStart(3, "0")}`,
    status: "draft",
    supplierId,
    expectedDate,
    note,
    partnerNote,
    currency,
    createdAt: now,
    createdBy: user.name,
    sentAt: null,
    sentTo: null,
    confirmedAt: null,
    receivedAt: null,
    cancelledAt: null,
    cancelReason: null,
    lines,
    log: [],
  };
  log(order, user, "created", SUPPLIERS.find((s) => s.id === supplierId)?.name ?? null);
  state.orders.push(order);
  return order;
}

function shortageLines(state: MockStock, number: string): NewLine[] | null {
  const known = REQUESTS.find((r) => r.number.slice(3) === number.slice(3));
  if (!known) return null;
  const lines: NewLine[] = [];
  for (const lineId of calcLineIds(known.number)) {
    const line = lookupCalcLine(known.number, lineId);
    if (!line || line.productId === null || line.kind === "service") continue;
    const held = state.reservations
      .filter((r) => r.lineId === lineId && r.status === "active")
      .reduce((sum, r) => sum + remaining(r), 0);
    const ordered = state.orders
      .filter((o) => o.status === "draft" || o.status === "sent" || o.status === "confirmed")
      .flatMap((o) => o.lines)
      .filter((l) => l.lineId === lineId)
      .reduce((sum, l) => sum + l.quantity - l.received, 0);
    const shortage = line.quantity - held - ordered;
    if (shortage <= 0) continue;
    state.nextId += 1;
    lines.push({
      id: state.nextId,
      productId: line.productId,
      name: line.name,
      article: line.article,
      unit: line.unit,
      quantity: shortage,
      received: 0,
      // ЗАКАЗ-3: закупка из расчёта переходит в черновик; цена партнёра — с пометкой предложения, цена руками — «из расчёта»
      unitPrice: line.unitCost > 0 ? line.unitCost.toFixed(2) : null,
      request: known.number,
      lineId,
      offer: line.offered ? { incoterms: null, validUntil: line.offerValidUntil } : null,
      needsName: true,
    });
  }
  return lines;
}

/** Живые заказы, по которым идёт товар строк этой заявки (ответ ERP на «Дефицита нет») */
function coveringOrders(state: MockStock, number: string) {
  const ids = new Set(calcLineIds(number));
  return state.orders
    .filter((o) => o.status === "draft" || o.status === "sent" || o.status === "confirmed")
    .filter((o) =>
      o.lines.some((l) => l.lineId !== null && ids.has(l.lineId) && l.quantity > l.received),
    )
    .map((o) => ({ number: o.number, status: o.status }));
}

function calcSheetResponse(number: string, user: Me) {
  const sheet = calcSheetByNumber(number, user);
  return sheet
    ? HttpResponse.json<CalcSheet>(sheet)
    : failure(404, "NOT_FOUND", "Заявки нет среди заявок с заданием расчёта.", {
        source: "erp",
        reason: "calc_task_not_found",
      });
}
