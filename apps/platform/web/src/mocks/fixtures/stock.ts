/**
 * Демо-данные «Склада» (D2-2): остатки по ячейкам, резервы, заказы партнёрам ЗП, приёмки, отгрузки и запросы цены.
 * Партнёры, заявки и сотрудники вымышленные (репозиторий публичный). Состояние хранит и меняет мок `erpStock.ts` так же,
 * как ERP (`inventory.services.stock`, `supply.services.orders`): свободный остаток = остаток − резервы, приёмка растит
 * остаток, отгрузка уменьшает остаток и резерв.
 */
import type { SupplierOrderDetail } from "../../shared/api/generated/model";

export type OrderStatus = "draft" | "sent" | "confirmed" | "received" | "cancelled";

export type MockTracking = "serial" | "lot" | "none";

export interface MockProduct {
  id: number;
  name: string;
  article: string;
  unit: string;
  cells: { cell: string | null; onHand: number }[];
  /** Учёт единиц по категории товара (ADR-0021); нет — только количество. */
  tracking?: MockTracking;
  requiresDoc?: boolean;
  brand?: string;
}

export interface MockRequest {
  number: string;
  client: string;
  /** Стадия проекта (договор подписан): вид задаёт стадия, не обозначение номера */
  project?: boolean;
}

export interface MockSupplier {
  id: number;
  name: string;
  inn: string;
  email: string | null;
}

export interface MockReservation {
  id: number;
  productId: number;
  request: string;
  lineId: number | null;
  quantity: number;
  shipped: number;
  status: "active" | "released" | "fulfilled";
  createdAt: string;
  createdBy: string;
}

export interface MockOrderLine {
  id: number;
  productId: number;
  name: string;
  article: string;
  unit: string;
  quantity: number;
  received: number;
  unitPrice: string | null;
  request: string | null;
  lineId: number | null;
  /** Цена партнёра, из которой создана строка (ADR-0021 п. 6). */
  offer?: { incoterms: string | null; validUntil: string | null } | null;
  /** СНАБ-2: название строки — слова клиента, партнёру его надо назвать (строка из дефицита заявки). */
  needsName?: boolean;
}

export interface MockOrderShipment {
  id: number;
  supplierDoc: string;
  carrier: string | null;
  trackingNumber: string | null;
  shippedOn: string | null;
  source: "cabinet" | "phone" | "email" | "messenger" | "in_person" | "paper";
  sourcePerson?: string | null;
  occurredOn?: string | null;
  comment?: string | null;
  recordedBy: string | null;
  at: string;
}

export interface MockOrderLog {
  kind:
    "created" | "edited" | "sent" | "confirmed" | "receipt" | "received" | "cancelled" | "overdue";
  at: string;
  by: string;
  detail: string | null;
}

export interface MockReceipt {
  id: number;
  orderNumber: string;
  receivedAt: string;
  receivedBy: string;
  supplierDoc: string | null;
  note: string | null;
  lines: MockReceiptLine[];
}

export interface MockReceiptLine {
  orderLineId: number;
  productId?: number;
  name: string;
  quantity: number;
  cell: string | null;
  units?: string[];
  expiry?: string | null;
  docNumber?: string | null;
  docValidUntil?: string | null;
}

/** Единица прослеживаемости (ADR-0021): серийный (1 шт.) или партия; откуда — приёмка, куда — отгрузки. */
export interface MockUnit {
  id: number;
  productId: number;
  kind: "serial" | "lot";
  number: string;
  expiry: string | null;
  quantity: number;
  shipped: number;
  receivedAt: string;
  supplierDoc: string | null;
  orderNumber: string;
  supplierId: number;
  docNumber: string | null;
  docValidUntil: string | null;
  request: string | null;
  destinations: { shipmentNumber: string; shippedAt: string; quantity: number; request: string }[];
}

export interface MockOrder {
  /** WAY-OUT-3: the partner link was revoked and nothing was sent since */
  linkDead?: boolean;
  /** WAY-3: подсказка «пора отгружать» для сценария теста; без неё мок считает по строкам. */
  readyToShip?: SupplierOrderDetail["ready_to_ship"];
  id: number;
  number: string;
  status: OrderStatus;
  supplierId: number;
  expectedDate: string | null;
  /** Внутреннее примечание снабжения: партнёру не уходит (СЦ-10) */
  note: string;
  /** Комментарий партнёру: письмо с заказом и кабинет партнёра; правится только в черновике */
  partnerNote?: string;
  currency: string;
  createdAt: string;
  createdBy: string;
  sentAt: string | null;
  sentTo: string | null;
  /** 0.10 (FR-12): итог письма партнёру; нет — у отправленного демо-заказа «отправлено» */
  mail?: { state: "queued" | "sent" | "failed"; reason: string | null };
  confirmedAt: string | null;
  receivedAt: string | null;
  cancelledAt: string | null;
  cancelReason: string | null;
  /** ЗАКАЗ-2: письмо не ушло, партнёру передали вручную. */
  handedManually?: boolean;
  handedNote?: string | null;
  /** ПАРТНЁР-ЗА-2: у партнёра открыт Кабинет — сотруднику это не мешает записать подтверждение и отгрузку. */
  cabinetPartner?: boolean;
  confirmSource?: "cabinet" | "phone" | "email" | "messenger" | "in_person" | "paper";
  confirmPerson?: string | null;
  confirmOccurredOn?: string | null;
  confirmComment?: string | null;
  confirmedBy?: string | null;
  shipments?: MockOrderShipment[];
  lines: MockOrderLine[];
  log: MockOrderLog[];
}

export interface MockShipment {
  id: number;
  number: string;
  request: string;
  tracking: string | null;
  carrier: string | null;
  note: string | null;
  shippedAt: string;
  shippedBy: string;
  lines: {
    productId: number;
    name: string;
    quantity: number;
    cell: string | null;
    units?: { number: string; quantity: number }[];
  }[];
}

export interface MockPriceRequest {
  id: number;
  supplierId: number;
  /** Номер заявки; запрос из черновика заказа без заявки — пусто (СЦ-10). */
  request: string;
  /** Номер черновика заказа, из которого запрошена цена (СЦ-10). */
  order?: string;
  requestedAt: string;
  requestedBy: string;
  toEmail: string;
  subject: string;
  note: string | null;
  status: "sent" | "failed";
  /** ФРОНТ-1.6: письмо передано, но почта вернула отказ (мок итога из журнала писем) */
  mailDown?: boolean;
  answeredAt: string | null;
  answeredBy: string | null;
  answerNote: string | null;
  /** ПАРТНЁР-ЗА-1: валюта цен ответа и откуда пришёл ответ, который внёс сотрудник */
  answerCurrency?: string | null;
  answerSource?: { channel: string; from: string; occurredOn: string; by: string } | null;
  lines: {
    lineId: number;
    name: string;
    article: string;
    quantity: number;
    unit: string;
    answerPrice?: string | null;
    answerLeadDays?: number | null;
    answerAvailability?: "in_stock" | "to_order" | "out" | null;
    answerAnalogue?: string | null;
    answerNoOffer?: boolean;
  }[];
}

export interface MockMovement {
  productId: number;
  kind: "receipt" | "shipment" | "adjustment";
  quantity: number;
  cell: string | null;
  at: string;
  by: string;
  note: string | null;
}

export interface MockPartnerLink {
  hint: string;
  sentAt: string;
  openedAt: string | null;
  expiresAt: string;
  state: "active" | "revoked" | "expired";
}

export interface MockStock {
  products: MockProduct[];
  reservations: MockReservation[];
  orders: MockOrder[];
  receipts: MockReceipt[];
  shipments: MockShipment[];
  priceRequests: MockPriceRequest[];
  movements: MockMovement[];
  units?: MockUnit[];
  /** ДК-5: ссылки партнёра; ключ — `order:<номер>` или `request:<id>`; нет ключа — одна живая ссылка у ушедшего документа */
  partnerLinks?: Record<string, MockPartnerLink[]>;
  nextId: number;
  orderSeq: number;
  shipSeq: number;
}

export const REQUESTS: readonly MockRequest[] = [
  { number: "ЗВ-2026-097", client: "АО «Пример Логистик»" },
  { number: "ПР-2026-099", client: "ООО «Демо-Сервис»", project: true },
];

export const SUPPLIERS: readonly MockSupplier[] = [
  { id: 5, name: "ООО «Вымышленная Сталь»", inn: "7700000302", email: "sales@steel.example" },
  { id: 6, name: "ООО «Пример Лес»", inn: "7700000303", email: null },
];

export const YEAR = new Date().getFullYear();
const day = (offset: number): string => {
  const date = new Date();
  date.setDate(date.getDate() + offset);
  return date.toISOString().slice(0, 10);
};

/** Исходное состояние: приводы задвижек на складе, скрепления в резерве проекта, заказ партнёру, не пришедший в срок. */
export function seedStock(): MockStock {
  const now = new Date().toISOString();
  return {
    products: [
      {
        id: 31,
        name: "Насос центробежный Н65 марки 1/11",
        article: "ЭП-Н65-11",
        unit: "шт.",
        cells: [{ cell: "A-03-2", onHand: 1 }],
      },
      {
        id: 32,
        name: "Привод задвижки электромеханический ЭП-6М",
        article: "ЭП-6М",
        unit: "шт.",
        cells: [
          { cell: "B-04-1", onHand: 4 },
          { cell: "B-04-2", onHand: 2 },
        ],
      },
      {
        id: 41,
        name: "Фланец крепёжный КБ-65",
        article: "КБ-65",
        unit: "компл.",
        cells: [{ cell: "C-01-1", onHand: 50 }],
      },
      // Серийный товар с документом соответствия (L0-3): категория «Электрооборудование».
      {
        id: 33,
        name: "Электродвигатель асинхронный АИР-100",
        article: "АИР-100L4",
        unit: "шт.",
        cells: [],
        tracking: "serial",
        requiresDoc: true,
        brand: "Завод «Вымышленный Электро»",
      },
    ],
    reservations: [
      {
        id: 1,
        productId: 41,
        request: "ПР-2026-099",
        lineId: 801,
        quantity: 20,
        shipped: 0,
        status: "active",
        createdAt: now,
        createdBy: "Демо Снабженцев",
      },
    ],
    orders: [
      {
        id: 29,
        number: `ЗП-${String(YEAR)}-029`,
        status: "confirmed",
        supplierId: 5,
        expectedDate: day(-3),
        note: "",
        currency: "UZS",
        createdAt: now,
        createdBy: "Демо Снабженцев",
        sentAt: now,
        sentTo: "sales@steel.example",
        confirmedAt: now,
        receivedAt: null,
        cancelledAt: null,
        cancelReason: null,
        lines: [
          {
            id: 290,
            productId: 41,
            name: "Фланец крепёжный КБ-65",
            article: "КБ-65",
            unit: "компл.",
            quantity: 30,
            received: 0,
            unitPrice: "185000.00",
            request: null,
            lineId: null,
          },
        ],
        log: [
          { kind: "created", at: now, by: "Демо Снабженцев", detail: "ООО «Вымышленная Сталь»" },
          { kind: "sent", at: now, by: "Демо Снабженцев", detail: "sales@steel.example" },
          { kind: "confirmed", at: now, by: "Демо Снабженцев", detail: day(-3) },
        ],
      },
      {
        id: 28,
        number: `ЗП-${String(YEAR)}-028`,
        status: "confirmed",
        supplierId: 5,
        expectedDate: day(5),
        note: "",
        currency: "UZS",
        createdAt: now,
        createdBy: "Демо Снабженцев",
        sentAt: now,
        sentTo: "sales@steel.example",
        confirmedAt: now,
        receivedAt: null,
        cancelledAt: null,
        cancelReason: null,
        lines: [
          {
            id: 280,
            productId: 33,
            name: "Электродвигатель асинхронный АИР-100",
            article: "АИР-100L4",
            unit: "шт.",
            quantity: 2,
            received: 0,
            unitPrice: "4200000.00",
            request: "ПР-2026-099",
            lineId: 803,
            offer: { incoterms: "FCA", validUntil: day(40) },
          },
        ],
        log: [
          { kind: "created", at: now, by: "Демо Снабженцев", detail: "ООО «Вымышленная Сталь»" },
          { kind: "sent", at: now, by: "Демо Снабженцев", detail: "sales@steel.example" },
          { kind: "confirmed", at: now, by: "Демо Снабженцев", detail: day(5) },
        ],
      },
    ],
    receipts: [],
    shipments: [],
    priceRequests: [],
    movements: [],
    units: [],
    nextId: 1000,
    orderSeq: 29,
    shipSeq: 0,
  };
}
