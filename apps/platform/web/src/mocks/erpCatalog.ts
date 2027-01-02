import { HttpResponse, http } from "msw";

import type {
  Brigade,
  BrigadeCreate,
  BrigadeUpdate,
  CatalogItem,
  CatalogItemCreate,
  CatalogItemDetail,
  CatalogItemKind,
  CatalogItemUpdate,
  CatalogOffer,
  CatalogPrice,
  CatalogReviewInfo,
  CatalogReturnIssue,
  CategoryProposalIn,
  CategoryRequest,
  HsCode,
  HsCodeCreate,
  HsCodeUpdate,
  Manufacturer,
  ManufacturerCreate,
  ManufacturerUpdate,
  SupplierCreate,
  SupplierDetail,
  SupplierOfferCreate,
  SupplierOfferUpdate,
  SupplierOffersConfirmIn,
  SupplierOffersConfirmResult,
  SupplierRow,
  SupplierUpdate,
  CatalogImage,
  CatalogTechDocRef,
  TechDoc,
  TechDocReview,
  TechDocUpdate,
} from "../shared/api/generated/model";
import {
  COUNTRIES,
  CURRENCIES,
  DEALS,
  DELIVERY_BASES,
  MOCK_TODAY,
  type MockBrigade,
  type MockImage,
  type MockItem,
  type MockDoc,
  type MockOffer,
  type MockProposal,
  type MockSupplier,
  UNITS,
  dealNumber,
  nextId,
  productRef,
  readErpCatalog,
  validityOf,
  outsidePhoto,
} from "./fixtures/erpCatalog";
import { readCompanyMock, updateCompanyMock } from "./fixtures/company";
import { partnerPriceVisibility } from "./erpSupplierAccess";
import { activeKindRefs, kindTitle, readKinds } from "./documentKinds";
import { letterMail } from "./mailDelivery";
import { buildMe, readSession } from "./mockSession";
import { thumbnailOf } from "./fixtures/itemRef";
import { markOf } from "./doNotWorkMarks";
import { inScope } from "./testMarks";

/**
 * Моки «Расчёт · Номенклатура и партнёры» и «Техдокументация» (D2-3, BFF 0.26.0). Права — как в BFF: раздел `erp.stock`
 * (чтение — `read`, изменения — `full`); цена закупки — поле `supplier_prices`; ставка бригады — `cost_margin` или раздел
 * `erp.calc.services`. Отказы и коды причин — те же, что у настоящего ERP, чтобы экран и e2e видели настоящее поведение.
 * Запросы на категории и курс делят состояние с Admin · Компания (`fixtures/company.ts`).
 */
type Level = "read" | "full";

function failure(
  status: number,
  code: string,
  message: string,
  source: "bff" | "erp" = "bff",
  details?: Record<string, unknown>,
) {
  return HttpResponse.json({ code, message, source, ...(details ? { details } : {}) }, { status });
}

const invalid = (field: string, reason: string) =>
  failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", "erp", {
    fields: [field],
    reason,
  });

const notFound = () => failure(404, "NOT_FOUND", "Не найдено");

interface Caller {
  full: boolean;
  prices: boolean;
  rates: boolean;
  email: string;
  name: string;
}

function guard(need: Level): Caller | Response {
  const session = readSession();
  if (!session) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
  const me = buildMe(session);
  const level = me?.resources["erp.stock"];
  if (!me || !level || (need === "full" && level !== "full")) {
    return failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.", "bff", {
      resource: "erp.stock",
      need,
    });
  }
  const fields = me.restricted_fields ?? [];
  return {
    full: level === "full",
    prices: fields.includes("supplier_prices"),
    rates: fields.includes("cost_margin") || me.resources["erp.calc.services"] !== undefined,
    email: me.email,
    name: me.name,
  };
}

const isResponse = (value: Caller | Response): value is Response => value instanceof Response;

function pageOf<T>(rows: T[], params: URLSearchParams) {
  const page = Math.max(1, Number(params.get("page") ?? 1) || 1);
  const size = Math.min(200, Math.max(1, Number(params.get("page_size") ?? 25) || 25));
  return {
    items: rows.slice((page - 1) * size, page * size),
    total: rows.length,
    page,
    page_size: size,
  };
}

const contains = (haystack: string, needle: string | null) =>
  !needle || haystack.toLowerCase().includes(needle.trim().toLowerCase());

// --- сборка ответов ----------------------------------------------------------------------------

function unitOf(id: string | null) {
  const unit = UNITS.find((u) => u.id === id);
  return unit ? { id: unit.id, code: unit.code, name: unit.name } : null;
}

function categoryOf(id: string | null) {
  const found = readCompanyMock().categories.find((c) => c.id === id);
  return found ? { id: found.id, name: found.name } : null;
}

const HOUR_MS = 3_600_000;

/** Что ждёт решения (PART-3): карточка на проверке или предложения партнёра; срок — сутки от отправки (выходные в моке не считаются). */
function reviewOf(item: MockItem): CatalogReviewInfo | null {
  const partnerProposals = item.proposals.filter((p) => p.partner);
  const open = item.status === "REVIEW" ? item.review : null;
  if (!open && partnerProposals.length === 0) return null;
  const submitted = open?.submitted_at ?? partnerProposals[0]?.created_at ?? MOCK_TODAY;
  const supplierId = open ? item.sourceSupplierId : (partnerProposals[0]?.supplierId ?? null);
  return {
    kind: open ? "card" : "changes",
    partner: supplierName(supplierId),
    submitted_at: submitted,
    due_at: new Date(Date.parse(submitted) + 24 * HOUR_MS).toISOString(),
    overdue: open ? open.overdue : submitted.slice(0, 10) < "2026-10-28",
  };
}

const completenessOf = (item: MockItem) => 100 - missingOf(item).length * 20;

const ofPartner = (item: MockItem, partner: string | null) =>
  reviewOf(item)?.partner?.id === partner;

/** CATALOG-REVIEW-BATCH-1: очередь проверки, старые отправки сверху. */
/** Снимки пакетных действий: очередь в две сотни страниц от двух партнёров — по флагу в хранилище браузера. */
function crowdQueue() {
  if (window.localStorage.getItem("rt-pf-mock-review-crowd") === null) return;
  const state = readErpCatalog();
  const sample = state.items.find((i) => i.id === "7");
  if (!sample || state.items.some((i) => i.id === "1000")) return;
  for (let n = 0; n < 510; n += 1) {
    state.items.push({
      ...sample,
      id: String(1000 + n),
      sku: `T-${String(n)}`,
      name: `Кружка эмалированная ${String(n)}`,
      sourceSupplierId: n % 3 === 0 ? "1" : "2",
    });
  }
}

const waitingItems = () =>
  readErpCatalog()
    .items.filter((i) => i.status !== "ARCHIVED" && reviewOf(i) !== null)
    .sort((a, b) =>
      (reviewOf(a)?.submitted_at ?? "").localeCompare(reviewOf(b)?.submitted_at ?? ""),
    );

function skippedRow(id: string, item: MockItem | undefined, error: string, missing: string[] = []) {
  return { product_id: id, name: item?.name ?? null, error, missing };
}

/** Что получит каждый партнёр от пакетного решения (как ERP): один заголовок письма на партнёра. */
function decisionPreview(ids: string[], decision: "published" | "returned") {
  const ready: MockItem[] = [];
  const skipped: ReturnType<typeof skippedRow>[] = [];
  for (const id of ids) {
    const item = readErpCatalog().items.find((i) => i.id === id && i.status !== "ARCHIVED");
    if (!item) skipped.push(skippedRow(id, undefined, "product_not_found"));
    else if (item.status !== "REVIEW") skipped.push(skippedRow(id, item, "product_not_on_review"));
    else if (decision === "published" && missingOf(item).length > 0)
      skipped.push(skippedRow(id, item, "product_incomplete", missingOf(item)));
    else ready.push(item);
  }
  const partners = new Map<
    string,
    { partner: { id: string; name: string }; count: number; first: string }
  >();
  for (const item of ready) {
    const partner = supplierName(item.sourceSupplierId);
    if (!partner) continue;
    const row = partners.get(partner.id) ?? { partner, count: 0, first: item.name };
    row.count += 1;
    partners.set(partner.id, row);
  }
  const reachesNobody = window.localStorage.getItem("rt-pf-mock-no-partner-contacts") !== null;
  return {
    skipped,
    count: ready.length,
    partners: [...partners.values()].map(({ partner, count, first }) => ({
      partner,
      count,
      client_receives: {
        code: `partner_card_${decision}`,
        // одна карточка — письмо как по одной, несколько — одно со списком
        title:
          count === 1
            ? `Карточка «${first}» ${decision === "published" ? "опубликована" : "возвращена на доработку"}`
            : `${decision === "published" ? "Опубликованы карточки" : "Возвращены на доработку карточки"}: ${String(count)}`,
        attachment_pdf: false,
        recipients: reachesNobody
          ? []
          : [
              {
                name: "Отдел продаж",
                address: "partner@supplier.example",
                channels: ["email"],
              },
            ],
        reaches_nobody: reachesNobody,
      },
    })),
  };
}

/** OUT-A2: письмо партнёру после «Опубликовать» — только у его карточки на проверке (как ERP). */
function publishReceives(item: MockItem): CatalogItemDetail["client_receives"] {
  if (item.status !== "REVIEW" || item.sourceSupplierId === null) return null;
  // OUT-A2, тесты: у партнёра нет ни одного получателя
  if (window.localStorage.getItem("rt-pf-mock-no-partner-contacts") !== null) {
    return {
      code: "partner_card_published",
      title: `Карточка «${item.name}» опубликована`,
      attachment_pdf: false,
      recipients: [],
      reaches_nobody: true,
    };
  }
  return {
    code: "partner_card_published",
    title: `Карточка «${item.name}» опубликована`,
    attachment_pdf: false,
    recipients: [
      { name: "Шерзод Партнёров", address: "partner@supplier.example", channels: ["email"] },
    ],
    reaches_nobody: false,
  };
}

function rowOf(item: MockItem): CatalogItem {
  const { offers } = readErpCatalog();
  const own = offers.filter((o) => o.itemId === item.id && o.is_active);
  const live = own.filter((o) => validityOf(o.valid_until) !== "expired");
  const dates = live.map((o) => o.valid_until).filter((d): d is string => d !== null);
  const company = readCompanyMock();
  return {
    id: item.id,
    sku: item.sku,
    name: item.name,
    thumbnail: thumbnailOf(item.id),
    kind: item.kind,
    unit: unitOf(item.unitId),
    vat_rate: item.vat_rate,
    vat_effective: item.vat_rate ?? company.platform.vat_rate,
    category: categoryOf(item.categoryId),
    status: item.status,
    offers_count: own.length,
    nearest_valid_until: dates.sort()[0] ?? null,
    docs_count: readErpCatalog().docs.filter((d) => d.doc.product?.id === item.id).length,
    proposals_count: item.proposals.length,
    review: reviewOf(item),
    completeness: completenessOf(item),
  };
}

/** Поля строки «Новые из заявок» (ADR-0027): спрос, заявки, похожая карточка по названию. */
function requestFieldsOf(item: MockItem): Partial<CatalogItem> {
  const asked = item.askedIn ?? [];
  const twin = readErpCatalog().items.find(
    (other) => other.id !== item.id && other.name.toLowerCase() === item.name.toLowerCase(),
  );
  return {
    demand: item.demand ?? 0,
    asked_in: asked.slice(0, 3),
    asked_total: asked.length,
    duplicate: twin ? { id: twin.id, name: twin.name, sku: twin.sku, by: "name" } : null,
  };
}

function offerOf(offer: MockOffer, prices: boolean): CatalogOffer {
  const state = readErpCatalog();
  const supplier = state.suppliers.find((s) => s.id === offer.supplierId);
  const product = productRef(offer.itemId);
  if (!supplier || !product) throw new Error(`предложение ${offer.id} без партнёра или позиции`);
  return {
    id: offer.id,
    supplier: { id: supplier.id, name: supplier.name },
    product,
    supplier_sku: offer.supplier_sku,
    price: prices ? { amount: offer.amount, currency: offer.currency } : null,
    quota_qty: offer.quota_qty,
    min_order_qty: offer.min_order_qty,
    in_stock_lead_days: offer.in_stock_lead_days,
    order_lead_days: offer.order_lead_days,
    stock_status: offer.stock_status,
    delivery_basis: offer.delivery_basis,
    lead_time: offer.lead_time,
    source: offer.source,
    updated_at: offer.updated_at,
    valid_from: offer.valid_from,
    valid_until: offer.valid_until,
    is_active: offer.is_active,
    validity: validityOf(offer.valid_until),
  };
}

/**
 * Порог публикации мока: категория, единица и — у товара, ввозимого (страна происхождения не Узбекистан или не указана),
 * код товара от 6 цифр; у услуг код не требуется. МХИК и полный код — «к продаже» (МХИК-1), как на сервере.
 */
function missingOf(item: MockItem): string[] {
  return [
    ...(item.categoryId ? [] : ["category"]),
    ...(item.unitId ? [] : ["uom"]),
    ...(!isImported(item) || hsDigits(item).length >= 6 ? [] : ["hs_code"]),
  ];
}

function isImported(item: MockItem): boolean {
  const isGoods = item.kind === "stock" || item.kind === "on_order";
  return isGoods && originOf(item).effective?.id !== "1";
}

const hsDigits = (item: MockItem) => item.hs_code.replace(/\D/g, "");

/** К продаже (МХИК-1): МХИК и полный 10-значный код у ввозимого; публикацию не блокирует. */
function saleMissingOf(item: MockItem): string[] {
  return [
    ...(!isImported(item) || hsDigits(item).length >= 10 ? [] : ["hs_full"]),
    ...(item.mxik ? [] : ["mxik_code"]),
  ];
}

/** Бренд для ответа (ADR-0028 п. 4): название и роли компании-изготовителя, число товаров — из мока. */
function brandOf(row: Manufacturer): Manufacturer {
  const state = readErpCatalog();
  const company = state.suppliers.find((s) => s.id === row.company_id);
  return {
    ...row,
    company_name: company?.name ?? null,
    company_roles: company ? ["MANUFACTURER", "SUPPLIER"] : [],
    products_count: state.items.filter((item) => item.brandId === row.id).length,
  };
}

function supplierName(id: string | null): { id: string; name: string } | null {
  const supplier = readErpCatalog().suppliers.find((s) => s.id === id);
  return supplier ? { id: supplier.id, name: supplier.name } : null;
}

/** Что покажет каталог клиенту: видимость — карточка → договорённость с партнёром → компания («по запросу»). */
function catalogPriceOf(item: MockItem): CatalogPrice {
  const partner = item.sourceSupplierId ? partnerPriceVisibility(item.sourceSupplierId) : "";
  const visibility = partner === "" ? "on_request" : partner;
  return {
    visibility,
    source: partner === "" ? "company" : "partner",
    price:
      visibility === "cabinet" && item.list_price
        ? { amount: item.list_price, currency: "UZS" }
        : null,
  };
}

/** Возврат из архива: опубликованная возвращается опубликованной, если проходит проверку публикации, иначе черновиком. */
function backFromArchive(item: MockItem): "same" | "drafted" | "draft" {
  const wasPublished = item.wasPublished === true;
  item.wasPublished = false;
  if (wasPublished && missingOf(item).length === 0) {
    item.status = "PUBLISHED";
    return "same";
  }
  item.status = "DRAFT";
  return wasPublished ? "drafted" : "draft";
}

function detailOf(item: MockItem, who: Caller): CatalogItemDetail {
  const state = readErpCatalog();
  return {
    ...rowOf(item),
    description: item.description,
    gost_drawing: item.gost_drawing,
    hs_code: item.hs_code,
    mxik: item.mxik ?? null,
    manufacturer_part_number: item.mpn,
    brand: item.brand,
    brand_id: item.brandId,
    brand_company: (() => {
      const brand = state.manufacturers.find((m) => m.id === item.brandId);
      return brand?.company_id ? supplierName(brand.company_id) : null;
    })(),
    source_supplier: supplierName(item.sourceSupplierId),
    offers: state.offers.filter((o) => o.itemId === item.id).map((o) => offerOf(o, who.prices)),
    prices_visible: who.prices,
    tech_docs: state.docs.filter((d) => d.doc.product?.id === item.id).map((d) => docRefOf(d.doc)),
    images: item.images.map((image, index) => imageOf(image, index)),
    origin: originOf(item),
    warranty: warrantyOf(item),
    proposals: item.proposals.map((p) => ({
      id: p.id,
      field: p.field,
      current: p.current,
      proposed: p.proposed,
      supplier: supplierName(p.supplierId),
      created_at: p.created_at,
    })),
    publish: {
      publishable: missingOf(item).length === 0,
      missing: missingOf(item),
      sale_missing: saleMissingOf(item),
    },
    catalog_price: catalogPriceOf(item),
    client_receives: publishReceives(item),
    partner_letter:
      (item.status === "PUBLISHED" || item.status === "RETURNED") && item.sourceSupplierId !== null
        ? {
            sent_at: `${MOCK_TODAY}T09:00:00Z`,
            decision: item.status === "RETURNED" ? "returned" : "published",
            recipients: ["Шерзод Партнёров"],
            mail: letterMail(),
          }
        : null,
    can_manage: !item.foreign,
    used_in: (item.usedIn ?? []) as CatalogItemDetail["used_in"],
  };
}

function docRefOf(doc: MockDoc["doc"]): CatalogTechDocRef {
  return {
    id: doc.id,
    title: doc.title,
    kind: doc.kind,
    kind_name: doc.kind_name,
    number: doc.number,
    issued_by: doc.issued_by,
    issued_at: doc.issued_at,
    valid_until: doc.valid_until,
    is_expired: doc.is_expired,
    client_visible: doc.client_visible,
    review_state: doc.review_state,
    partner: doc.partner,
    original_name: doc.original_name,
    size_bytes: doc.size_bytes,
    previewable: doc.previewable,
  };
}

function imageOf(image: MockImage, index: number): CatalogImage {
  return { id: image.id, is_main: image.is_main, sort_order: index, alt: image.alt };
}

const countryRef = (id: string | null) => {
  const found = COUNTRIES.find((c) => c.id === id);
  return found ? { id: found.id, name: found.name } : null;
};

function originOf(item: MockItem): CatalogItemDetail["origin"] {
  const brand = readErpCatalog().manufacturers.find((m) => m.id === item.brandId);
  const own = countryRef(item.countryId);
  const fromBrand = countryRef(brand?.country_id ?? null);
  return {
    own,
    effective: own ?? fromBrand,
    brand: fromBrand,
    source: own ? "item" : fromBrand ? "brand" : "none",
  };
}

function warrantyOf(item: MockItem): CatalogItemDetail["warranty"] {
  const company = readCompanyMock().quote.default_warranty_months ?? null;
  const months = item.warranty_months;
  return {
    months,
    terms: item.warranty_terms,
    effective_months: months ?? company,
    company_months: company,
    source: months !== null ? "item" : company !== null ? "company" : "none",
  };
}

function supplierRowOf(supplier: MockSupplier): SupplierRow {
  const own = readErpCatalog().offers.filter((o) => o.supplierId === supplier.id && o.is_active);
  const states = own.map((o) => validityOf(o.valid_until));
  const live = own
    .flatMap((o) =>
      validityOf(o.valid_until) !== "expired" && o.valid_until ? [o.valid_until] : [],
    )
    .sort();
  return {
    id: supplier.id,
    name: supplier.name,
    tin: supplier.tin,
    registration_number: supplier.registration_number,
    country: supplier.country,
    country_id: supplier.country_id,
    currency: supplier.currency,
    is_manufacturer: supplier.is_manufacturer,
    offers_count: own.length,
    expired_count: states.filter((s) => s === "expired").length,
    expiring_count: states.filter((s) => s === "expiring").length,
    nearest_valid_until: live[0] ?? null,
    do_not_work: markOf(supplier.id) !== null,
  };
}

/** Партнёры каталога для таблицы «Контрагенты» (КОНТР-1): те же строки, что отдаёт список поставщиков. */
export function mockSupplierRows(test: string | null, q: string | null): SupplierRow[] {
  return readErpCatalog()
    .suppliers.filter((s) => inScope(s.id, test))
    .filter((s) => contains(s.name, q) || contains(s.tin, q) || contains(s.registration_number, q))
    .map(supplierRowOf);
}

function brigadeOf(brigade: MockBrigade, who: Caller): Brigade {
  return {
    ...brigade,
    rate: who.rates ? brigade.rate : null,
    rate_visible: who.rates,
  };
}

const KINDS: CatalogItemKind[] = [
  "stock",
  "on_order",
  "service_fixed",
  "service_milestones",
  "service_time",
];

const erpForbidden = (code: string) =>
  failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.", "erp", {
    backend_status: 403,
    backend_code: code,
  });

const conflict = (reason: string, message: string) =>
  failure(409, "CONFLICT", message, "erp", { reason, backend_status: 409 });

async function body<B>(request: Request): Promise<B> {
  return (await request.json().catch(() => ({}))) as B;
}

const DECIMAL = /^\d{1,12}(\.\d{1,2})?$/;

interface Upload {
  fields: Record<string, string>;
  file: { name: string; type: string; bytes: Uint8Array } | null;
}

/**
 * Разбор multipart по байтам, без `request.formData()`: в jsdom (vitest) разбор форм в Node не знает чужой `File`, а мок
 * работает и там, и в браузере. Содержимое файла сохраняется как есть (PDF не портится перекодировкой).
 */
async function parseUpload(request: Request): Promise<Upload | null> {
  const boundary = /boundary=([^;]+)/.exec(request.headers.get("content-type") ?? "")?.[1];
  if (!boundary) return null;
  const bytes = new Uint8Array(await request.arrayBuffer());
  let raw = "";
  for (let at = 0; at < bytes.length; at += 8192) {
    raw += String.fromCharCode(...bytes.subarray(at, at + 8192));
  }
  const upload: Upload = { fields: {}, file: null };
  for (const part of raw.split(`--${boundary}`)) {
    const split = part.indexOf("\r\n\r\n");
    if (split < 0) continue;
    const head = part.slice(0, split);
    const field = /name="([^"]*)"/.exec(head)?.[1];
    if (!field) continue;
    const body = part.slice(split + 4).replace(/\r\n$/, "");
    const content = Uint8Array.from(body, (c) => c.charCodeAt(0));
    const filename = /filename="([^"]*)"/.exec(head)?.[1];
    if (filename !== undefined && (field === "file" || field === "image")) {
      upload.file = {
        name: new TextDecoder().decode(Uint8Array.from(filename, (c) => c.charCodeAt(0))),
        type: /Content-Type:\s*([^\r\n]+)/i.exec(head)?.[1] ?? "",
        bytes: content,
      };
    } else {
      upload.fields[field] = new TextDecoder().decode(content);
    }
  }
  return upload;
}

function supplierDetailOf(supplier: MockSupplier, who: Caller): SupplierDetail {
  const state = readErpCatalog();
  const offers = state.offers.filter((o) => o.supplierId === supplier.id);
  const brands = new Map<string, string>();
  for (const offer of offers) {
    const item = state.items.find((i) => i.id === offer.itemId);
    if (item?.brandId && item.brand && offer.is_active) brands.set(item.brandId, item.brand);
  }
  return {
    ...supplierRowOf(supplier),
    contact_person: supplier.contact_person,
    phone: supplier.phone,
    email: supplier.email,
    website: supplier.website,
    legal_address: supplier.legal_address,
    offers: offers.map((o) => offerOf(o, who.prices)),
    prices_visible: who.prices,
    brands: [...brands].map(([id, name]) => ({ id, name })),
    manufactured_brands: state.manufacturers
      .filter((m) => m.company_id === supplier.id)
      .map((m) => ({ id: m.id, name: m.name })),
  };
}

/** Снимок цены в историю (CAT-1): как pghistory в ERP — при создании и каждой правке. */
function snapshot(offer: MockOffer, by: string | null): void {
  offer.updated_at = `${MOCK_TODAY}T${String(9 + offer.history.length).padStart(2, "0")}:00:00Z`;
  offer.history.unshift({
    at: offer.updated_at,
    amount: offer.amount,
    currency: offer.currency,
    valid_from: offer.valid_from,
    valid_until: offer.valid_until,
    delivery_basis: offer.delivery_basis,
    source: offer.source,
    by,
  });
}

function applyProposal(item: MockItem, proposal: MockProposal): void {
  if (proposal.field === "name") item.name = proposal.proposed;
  if (proposal.field === "description") item.description = proposal.proposed;
  if (proposal.field === "hs_code") item.hs_code = proposal.proposed;
  if (proposal.field === "gost_drawing") item.gost_drawing = proposal.proposed;
}

export const erpCatalogHandlers = [
  http.get("*/erp/catalog/lookups", () => {
    const who = guard("read");
    if (isResponse(who)) return who;
    return HttpResponse.json({
      units: UNITS,
      categories: readCompanyMock().categories.map((c) => ({
        id: c.id,
        name: c.name,
        parent_id: c.parent_id ?? null,
      })),
      currencies: CURRENCIES,
      countries: COUNTRIES,
      delivery_bases: DELIVERY_BASES,
      document_kinds: activeKindRefs(),
    });
  }),

  // --- позиции
  http.get("*/erp/catalog/items", ({ request }) => {
    crowdQueue();
    const who = guard("read");
    if (isResponse(who)) return who;
    const params = new URL(request.url).searchParams;
    const q = params.get("q");
    const kind = params.get("kind");
    const category = params.get("category_id");
    const pending = params.get("proposals") === "pending";
    const waiting = params.get("review") === "waiting";
    const requests = params.get("review") === "requests";
    if (params.get("review") !== null && !waiting && !requests)
      return invalid("review", "review_invalid");
    const archived = params.get("status") === "archived";
    if (params.get("status") !== null && !archived) return invalid("status", "status_invalid");
    const found = readErpCatalog().items.filter(
      (i) =>
        (i.status === "ARCHIVED") === archived &&
        (contains(i.name, q) || contains(i.sku, q) || contains(i.gost_drawing, q)) &&
        (!kind || i.kind === kind) &&
        (!category || i.categoryId === category) &&
        (!pending || i.proposals.length > 0) &&
        (!waiting || reviewOf(i) !== null) &&
        (!waiting || !params.get("partner_id") || ofPartner(i, params.get("partner_id"))) &&
        (!requests || (i.status === "DRAFT" && (i.demand ?? 0) > 0)),
    );
    // ADR-0027: «Новые из заявок» — самые спрашиваемые сверху
    if (requests) found.sort((a, b) => (b.demand ?? 0) - (a.demand ?? 0));
    // Очередь проверки: старые отправки сверху
    if (waiting)
      found.sort((a, b) =>
        (reviewOf(a)?.submitted_at ?? "").localeCompare(reviewOf(b)?.submitted_at ?? ""),
      );
    const rows = found.map((i) => (requests ? { ...rowOf(i), ...requestFieldsOf(i) } : rowOf(i)));
    return HttpResponse.json(pageOf(rows, params));
  }),
  http.post("*/erp/catalog/items/:id/merge", async ({ request, params }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const body = (await request.json()) as { into?: string };
    const state = readErpCatalog();
    const duplicate = state.items.find((i) => i.id === params["id"]);
    const into = state.items.find((i) => i.id === body.into);
    if (!duplicate || !into) return notFound();
    if (duplicate.id === into.id)
      return conflict("merge_same_product", "Выберите другую карточку для слияния.");
    // Дубль уходит в архив: из списков он пропадает, спрос переходит к выжившей карточке
    into.demand = (into.demand ?? 0) + (duplicate.demand ?? 0);
    state.items = state.items.filter((i) => i.id !== duplicate.id);
    return HttpResponse.json(detailOf(into, who));
  }),
  // --- очередь проверки пачками (CATALOG-REVIEW-BATCH-1)
  http.get("*/erp/catalog/review-scope", ({ request }) => {
    crowdQueue();
    const who = guard("read");
    if (isResponse(who)) return who;
    const params = new URL(request.url).searchParams;
    const q = params.get("q");
    const partner = params.get("partner_id");
    const partners = new Map<string, { id: string; name: string; count: number }>();
    for (const item of waitingItems()) {
      const found = reviewOf(item)?.partner;
      if (!found) continue;
      const row = partners.get(found.id) ?? { ...found, count: 0 };
      row.count += 1;
      partners.set(found.id, row);
    }
    return HttpResponse.json({
      partners: [...partners.values()].sort((a, b) => a.name.localeCompare(b.name)),
      ids: waitingItems()
        .filter(
          (i) =>
            (contains(i.name, q) || contains(i.sku, q) || contains(i.gost_drawing, q)) &&
            (!partner || ofPartner(i, partner)),
        )
        .map((i) => i.id),
      can_edit: who.full,
      can_publish: who.full,
    });
  }),
  http.post("*/erp/catalog/items/bulk-decision-preview", async ({ request }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const data = await body<{ ids: string[]; decision: "published" | "returned" }>(request);
    return HttpResponse.json(decisionPreview(data.ids, data.decision));
  }),
  ...(["category", "publish", "return"] as const).map((action) =>
    http.post(`*/erp/catalog/items/bulk-${action}`, async ({ request }) => {
      const who = guard("full");
      if (isResponse(who)) return who;
      const data = await body<{ ids?: string[]; category_id?: string; reason?: string }>(request);
      if (!data.ids?.length || data.ids.length > 500) return invalid("ids", "ids_invalid");
      const done: string[] = [];
      const skipped: ReturnType<typeof skippedRow>[] = [];
      for (const id of data.ids) {
        const item = readErpCatalog().items.find((i) => i.id === id && i.status !== "ARCHIVED");
        if (!item) {
          skipped.push(skippedRow(id, undefined, "product_not_found"));
          continue;
        }
        if (item.status !== "REVIEW") {
          skipped.push(skippedRow(id, item, "product_not_on_review"));
          continue;
        }
        if (action === "category") {
          item.categoryId = data.category_id ?? null;
        } else if (action === "publish" && missingOf(item).length > 0) {
          skipped.push(skippedRow(id, item, "product_incomplete", missingOf(item)));
          continue;
        } else {
          item.status = action === "publish" ? "PUBLISHED" : "RETURNED";
          item.review = null;
        }
        done.push(id);
      }
      return HttpResponse.json({ done, skipped });
    }),
  ),
  ...(["archive", "restore"] as const).map((action) =>
    http.post(`*/erp/catalog/items/bulk-${action}`, async ({ request }) => {
      const who = guard("full");
      if (isResponse(who)) return who;
      const data = await body<{ ids?: string[] }>(request);
      if (!data.ids?.length || data.ids.length > 500) return invalid("ids", "ids_invalid");
      const done: string[] = [];
      const drafted: string[] = [];
      const skipped: { product_id: string; error: string }[] = [];
      for (const id of data.ids) {
        const item = readErpCatalog().items.find((i) => i.id === id);
        if (!item) continue;
        if (action === "archive") {
          if (item.status === "ARCHIVED")
            skipped.push({ product_id: id, error: "product_already_archived" });
          else {
            item.wasPublished = item.status === "PUBLISHED";
            item.status = "ARCHIVED";
            item.review = null;
            done.push(id);
          }
        } else if (item.status !== "ARCHIVED") {
          skipped.push({ product_id: id, error: "product_not_archived" });
        } else {
          const back = backFromArchive(item);
          done.push(id);
          if (back === "drafted") drafted.push(id);
        }
      }
      return HttpResponse.json({ done, drafted, skipped });
    }),
  ),
  http.delete("*/erp/catalog/items/:id", ({ params }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const state = readErpCatalog();
    const item = state.items.find((i) => i.id === params["id"]);
    if (!item) return notFound();
    if (item.usedIn?.length)
      return failure(
        409,
        "CONFLICT",
        "Карточка используется в документах. Уберите её в архив вместо удаления.",
        "erp",
        { reason: "product_in_documents", backend_status: 409, used_in: item.usedIn },
      );
    state.items = state.items.filter((i) => i.id !== item.id);
    return new HttpResponse(null, { status: 204 });
  }),
  http.get("*/erp/catalog/items/:id", ({ params }) => {
    const who = guard("read");
    if (isResponse(who)) return who;
    const item = readErpCatalog().items.find((i) => i.id === params["id"]);
    return item ? HttpResponse.json(detailOf(item, who)) : notFound();
  }),
  http.post("*/erp/catalog/items", async ({ request }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const data = await body<Partial<CatalogItemCreate>>(request);
    if (!data.name?.trim()) return invalid("name", "item_name_required");
    if (!data.kind || !KINDS.includes(data.kind)) return invalid("kind", "item_kind_invalid");
    if (data.vat_rate && Number(data.vat_rate) > 100)
      return invalid("vat_rate", "vat_rate_invalid");
    const state = readErpCatalog();
    const id = nextId();
    const item: MockItem = {
      id,
      sku: `RT-${id.padStart(4, "0")}`,
      name: data.name.trim(),
      kind: data.kind,
      unitId: data.unit_id ?? null,
      vat_rate: data.vat_rate ?? null,
      categoryId: data.category_id ?? null,
      status: "DRAFT",
      review: null,
      list_price: null,
      description: data.description ?? "",
      gost_drawing: "",
      hs_code: "",
      brand: null,
      brandId: null,
      mpn: "",
      sourceSupplierId: null,
      proposals: [],
      countryId: data.country_of_origin_id ?? null,
      warranty_months: data.warranty_months ?? null,
      warranty_terms: data.warranty_terms ?? "",
      images: [],
    };
    state.items.push(item);
    return HttpResponse.json(detailOf(item, who), { status: 201 });
  }),
  http.patch("*/erp/catalog/items/:id", async ({ request, params }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const item = readErpCatalog().items.find((i) => i.id === params["id"]);
    if (!item) return notFound();
    const data = await body<CatalogItemUpdate>(request);
    if (data.name !== undefined) {
      if (!data.name.trim()) return invalid("name", "item_name_required");
      item.name = data.name.trim();
    }
    if (data.vat_rate !== undefined) {
      if (data.vat_rate !== null && !(Number(data.vat_rate) >= 0 && Number(data.vat_rate) <= 100))
        return invalid("vat_rate", "vat_rate_invalid");
      item.vat_rate = data.vat_rate === null ? null : Number(data.vat_rate).toFixed(2);
    }
    if (data.unit_id !== undefined) item.unitId = data.unit_id;
    if (data.category_id !== undefined) item.categoryId = data.category_id;
    if (data.kind !== undefined) item.kind = data.kind;
    if (data.description !== undefined) item.description = data.description;
    if (data.brand_id !== undefined) {
      const brand = readErpCatalog().manufacturers.find((m) => m.id === data.brand_id);
      if (data.brand_id !== null && !brand) return invalid("brand_id", "brand_not_found");
      item.brandId = brand?.id ?? null;
      item.brand = brand?.name ?? null;
    }
    if (data.manufacturer_part_number !== undefined) item.mpn = data.manufacturer_part_number;
    if (data.hs_code !== undefined) item.hs_code = data.hs_code;
    if (data.mxik_code !== undefined) {
      item.mxik = data.mxik_code
        ? {
            code: data.mxik_code,
            name: data.mxik_name ?? "",
            unit: data.mxik_unit ?? "",
            package: data.mxik_package ?? "",
          }
        : null;
    }
    if (data.country_of_origin_id !== undefined) {
      if (data.country_of_origin_id !== null && !countryRef(data.country_of_origin_id))
        return invalid("country_of_origin_id", "country_not_found");
      item.countryId = data.country_of_origin_id;
    }
    if (data.warranty_months !== undefined) item.warranty_months = data.warranty_months;
    if (data.warranty_terms !== undefined) item.warranty_terms = data.warranty_terms;
    return HttpResponse.json(detailOf(item, who));
  }),

  // --- фото позиции (CAT-CARD-1): до 10, одно главное, порядок задаёт сотрудник
  http.post("*/erp/catalog/items/:id/images", async ({ request, params }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const item = readErpCatalog().items.find((i) => i.id === params["id"]);
    if (!item) return notFound();
    const form = await parseUpload(request);
    const file = form?.file;
    if (!form || !file) return invalid("image", "no_file_provided");
    const ext = file.name.slice(file.name.lastIndexOf(".")).toLowerCase();
    const types: Record<string, string> = {
      ".jpg": "image/jpeg",
      ".jpeg": "image/jpeg",
      ".png": "image/png",
      ".webp": "image/webp",
    };
    if (!types[ext]) return invalid("image", "file_type_not_allowed");
    if (file.bytes.length > 5 * 1024 * 1024)
      return failure(413, "PAYLOAD_TOO_LARGE", "Фото больше 5 МБ.", "bff", {
        max_bytes: 5 * 1024 * 1024,
      });
    if (item.images.length >= 10) return invalid("image", "image_limit_reached");
    const makeMain = form.fields["is_main"] === "true";
    if (makeMain) for (const other of item.images) other.is_main = false;
    const created: MockImage = {
      id: nextId(),
      alt: (form.fields["alt_text"] ?? "").trim(),
      is_main: makeMain || item.images.length === 0,
      type: types[ext],
      bytes: file.bytes,
    };
    item.images.push(created);
    return HttpResponse.json(imageOf(created, item.images.length - 1), { status: 201 });
  }),
  http.patch("*/erp/catalog/items/:id/images/:image", async ({ request, params }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const item = readErpCatalog().items.find((i) => i.id === params["id"]);
    const image = item?.images.find((i) => i.id === params["image"]);
    if (!item || !image) return notFound();
    const data = await body<{ is_main?: boolean; sort_order?: number; alt_text?: string }>(request);
    if (data.alt_text !== undefined) image.alt = data.alt_text.trim();
    if (data.is_main === true) for (const other of item.images) other.is_main = other === image;
    if (data.sort_order !== undefined) {
      item.images.splice(item.images.indexOf(image), 1);
      item.images.splice(Math.min(data.sort_order, item.images.length), 0, image);
    }
    return HttpResponse.json(imageOf(image, item.images.indexOf(image)));
  }),
  http.delete("*/erp/catalog/items/:id/images/:image", ({ params }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const item = readErpCatalog().items.find((i) => i.id === params["id"]);
    const index = item?.images.findIndex((i) => i.id === params["image"]) ?? -1;
    if (!item || index < 0) return notFound();
    item.images.splice(index, 1);
    if (item.images.length > 0 && !item.images.some((i) => i.is_main)) {
      const first = item.images[0];
      if (first) first.is_main = true;
    }
    return new HttpResponse(null, { status: 204 });
  }),
  http.get("*/erp/catalog/items/:id/images/:image/content", ({ params }) => {
    const who = guard("read");
    if (isResponse(who)) return who;
    const item = readErpCatalog().items.find((i) => i.id === params["id"]);
    const image = item?.images.find((i) => i.id === params["image"]);
    if (!image) return notFound();
    return new HttpResponse(image.bytes, {
      headers: { "Content-Type": image.type, "X-Content-Type-Options": "nosniff" },
    });
  }),
  // ЕД-4: миниатюра — главное фото как есть (BFF отдаёт 96×96 WebP; мок картинку не пережимает)
  http.get("*/erp/catalog/items/:id/thumbnail", ({ params }) => {
    const main =
      readErpCatalog()
        .items.find((i) => i.id === params["id"])
        ?.images.find((i) => i.is_main) ?? outsidePhoto(String(params["id"]));
    if (!main) return notFound();
    return new HttpResponse(main.bytes, {
      headers: { "Content-Type": main.type, "Cache-Control": "private, max-age=86400" },
    });
  }),
  http.post("*/erp/catalog/items/:id/return", async ({ params, request }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const item = readErpCatalog().items.find((i) => i.id === params["id"]);
    if (!item) return notFound();
    const data = await body<{ reason?: string | null; issues?: CatalogReturnIssue[] | null }>(
      request,
    );
    if (!(data.reason ?? "").trim() && !(data.issues ?? []).length)
      return invalid("reason", "review_reason_required");
    if (item.status !== "REVIEW")
      return conflict("product_not_on_review", "Карточка уже не на проверке. Обновите страницу.");
    item.status = "RETURNED";
    item.review = null;
    return HttpResponse.json(detailOf(item, who));
  }),
  http.post("*/erp/catalog/items/:id/:action", ({ params }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const item = readErpCatalog().items.find((i) => i.id === params["id"]);
    if (!item) return notFound();
    if (params["action"] === "publish") {
      if (missingOf(item).length > 0)
        return conflict("product_incomplete", "Заполните недостающие поля, затем опубликуйте.");
      item.status = "PUBLISHED";
      item.review = null;
    } else if (params["action"] === "unpublish") {
      item.status = "DRAFT";
    } else if (params["action"] === "archive") {
      if (item.status === "ARCHIVED") return invalid("item", "product_already_archived");
      item.wasPublished = item.status === "PUBLISHED";
      item.status = "ARCHIVED";
      item.review = null;
    } else if (params["action"] === "restore") {
      if (item.status !== "ARCHIVED") return invalid("item", "product_not_archived");
      backFromArchive(item);
    } else return notFound();
    return HttpResponse.json(detailOf(item, who));
  }),
  http.post("*/erp/catalog/proposals/:id/:decision", ({ params }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const item = readErpCatalog().items.find((i) => i.proposals.some((p) => p.id === params["id"]));
    const proposal = item?.proposals.find((p) => p.id === params["id"]);
    if (!item || !proposal) return conflict("proposal_decided", "Изменение уже решено.");
    if (params["decision"] === "accept") applyProposal(item, proposal);
    item.proposals = item.proposals.filter((p) => p.id !== proposal.id);
    return HttpResponse.json(detailOf(item, who));
  }),

  // --- партнёры
  http.get("*/erp/catalog/suppliers", ({ request }) => {
    const who = guard("read");
    if (isResponse(who)) return who;
    const params = new URL(request.url).searchParams;
    const q = params.get("q");
    const rows = readErpCatalog()
      .suppliers.filter((s) => inScope(s.id, params.get("test")))
      .filter(
        (s) => contains(s.name, q) || contains(s.tin, q) || contains(s.registration_number, q),
      )
      .map(supplierRowOf);
    return HttpResponse.json(pageOf(rows, params));
  }),
  http.get("*/erp/catalog/suppliers/:id", ({ params }) => {
    const who = guard("read");
    if (isResponse(who)) return who;
    const state = readErpCatalog();
    const supplier = state.suppliers.find((s) => s.id === params["id"]);
    if (!supplier) return notFound();
    return HttpResponse.json(supplierDetailOf(supplier, who));
  }),
  http.post("*/erp/catalog/suppliers", async ({ request }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const data = await body<Partial<SupplierCreate>>(request);
    const name = (data.name ?? "").trim();
    if (!name) return invalid("name", "supplier_name_required");
    if (!data.tin && !data.registration_number?.trim())
      return invalid("tin", "supplier_id_required");
    const state = readErpCatalog();
    if (
      state.suppliers.some(
        (s) =>
          (data.tin && s.tin === data.tin) ||
          (data.registration_number &&
            s.registration_number.toLowerCase() === data.registration_number.trim().toLowerCase()),
      )
    )
      return conflict("supplier_exists", "Такой партнёр уже есть: найдите его в списке.");
    const country = COUNTRIES.find((c) => c.id === data.country_id);
    const supplier: MockSupplier = {
      id: nextId(),
      name,
      tin: data.tin ?? "",
      registration_number: data.registration_number?.trim() ?? "",
      country: country?.name ?? "",
      country_id: country?.id ?? null,
      currency: data.currency ?? null,
      is_manufacturer: data.is_manufacturer ?? false,
      contact_person: data.contact_person ?? "",
      phone: data.phone ?? "",
      email: data.email ?? "",
      website: data.website ?? "",
      legal_address: "",
    };
    state.suppliers.push(supplier);
    return HttpResponse.json(supplierDetailOf(supplier, who), { status: 201 });
  }),
  http.patch("*/erp/catalog/suppliers/:id", async ({ request, params }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const supplier = readErpCatalog().suppliers.find((s) => s.id === params["id"]);
    if (!supplier) return notFound();
    const data = await body<SupplierUpdate>(request);
    if (data.name !== undefined) supplier.name = data.name.trim();
    if (data.tin !== undefined) supplier.tin = data.tin;
    if (data.registration_number !== undefined)
      supplier.registration_number = data.registration_number;
    if (data.country_id !== undefined) {
      const country = COUNTRIES.find((c) => c.id === data.country_id);
      supplier.country_id = country?.id ?? null;
      supplier.country = country?.name ?? "";
    }
    if (data.currency !== undefined) supplier.currency = data.currency;
    if (data.contact_person !== undefined) supplier.contact_person = data.contact_person;
    if (data.phone !== undefined) supplier.phone = data.phone;
    if (data.email !== undefined) supplier.email = data.email;
    if (data.website !== undefined) supplier.website = data.website;
    if (data.is_manufacturer !== undefined) supplier.is_manufacturer = data.is_manufacturer;
    if (!supplier.tin && !supplier.registration_number)
      return invalid("tin", "supplier_id_required");
    return HttpResponse.json(supplierDetailOf(supplier, who));
  }),
  http.post("*/erp/catalog/suppliers/:id/offers", async ({ request, params }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    if (!who.prices) return erpForbidden("SUPPLIER_PRICES_REQUIRED");
    const state = readErpCatalog();
    const supplier = state.suppliers.find((s) => s.id === params["id"]);
    if (!supplier) return notFound();
    const data = await body<Partial<SupplierOfferCreate>>(request);
    if (!state.items.some((i) => i.id === data.product_id))
      return invalid("product_id", "product_not_found");
    if (!data.price || !DECIMAL.test(data.price.amount))
      return invalid("price", "offer_price_invalid");
    if (state.offers.some((o) => o.supplierId === supplier.id && o.itemId === data.product_id))
      return conflict("offer_exists", "Цена этого партнёра на товар уже есть — измените её.");
    if (data.valid_from && data.valid_until && data.valid_until < data.valid_from)
      return invalid("valid_until", "offer_validity_range_invalid");
    const offer: MockOffer = {
      id: nextId(),
      itemId: data.product_id ?? "",
      supplierId: supplier.id,
      supplier_sku: data.supplier_sku ?? "",
      amount: Number(data.price.amount).toFixed(2),
      currency: data.price.currency,
      quota_qty: data.quota_qty ?? 0,
      min_order_qty: data.min_order_qty ?? 1,
      in_stock_lead_days: data.in_stock_lead_days ?? 0,
      order_lead_days: data.order_lead_days ?? 0,
      stock_status: null,
      valid_from: data.valid_from ?? null,
      valid_until: data.valid_until ?? null,
      is_active: true,
      delivery_basis: data.delivery_basis ?? null,
      lead_time: data.lead_time ?? "",
      source: data.source ?? "manual",
      updated_at: `${MOCK_TODAY}T09:00:00Z`,
      history: [],
    };
    snapshot(offer, who.name);
    state.offers.push(offer);
    return HttpResponse.json(offerOf(offer, true), { status: 201 });
  }),
  http.post("*/erp/catalog/suppliers/:id/offers/confirm", async ({ request, params }) => {
    // ПАРТНЁР-ЗА-1: «Подтвердить актуальность» за партнёра — выбранные цены или все; цена с истёкшим сроком пропускается
    const who = guard("full");
    if (isResponse(who)) return who;
    if (!who.prices) return erpForbidden("SUPPLIER_PRICES_REQUIRED");
    const state = readErpCatalog();
    if (!state.suppliers.some((s) => s.id === params["id"])) return notFound();
    const data = await body<SupplierOffersConfirmIn>(request);
    const own = state.offers.filter((o) => o.supplierId === params["id"]);
    const picked = data.offer_ids ? own.filter((o) => data.offer_ids?.includes(o.id)) : own;
    if (data.offer_ids && picked.length !== new Set(data.offer_ids).size) return notFound();
    const expired = picked.filter((o) => o.valid_until !== null && o.valid_until < MOCK_TODAY);
    return HttpResponse.json<SupplierOffersConfirmResult>({
      confirmed: picked.length - expired.length,
      expired: expired.length,
    });
  }),
  http.get("*/erp/catalog/suppliers/:id/offers/:offerId/history", ({ params }) => {
    const who = guard("read");
    if (isResponse(who)) return who;
    const offer = readErpCatalog().offers.find(
      (o) => o.id === params["offerId"] && o.supplierId === params["id"],
    );
    if (!offer) return notFound();
    return HttpResponse.json({
      items: offer.history.map((h) => ({
        at: h.at,
        price: who.prices ? { amount: h.amount, currency: h.currency } : null,
        valid_from: h.valid_from,
        valid_until: h.valid_until,
        delivery_basis: h.delivery_basis,
        source: h.source,
        by: h.by,
      })),
    });
  }),
  http.patch("*/erp/catalog/suppliers/:id/offers/:offerId", async ({ request, params }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const offer = readErpCatalog().offers.find(
      (o) => o.id === params["offerId"] && o.supplierId === params["id"],
    );
    if (!offer) return notFound();
    const data = await body<SupplierOfferUpdate>(request);
    if (data.price !== undefined) {
      if (!who.prices) return erpForbidden("SUPPLIER_PRICES_REQUIRED");
      if (!DECIMAL.test(data.price.amount)) return invalid("price", "offer_price_invalid");
      offer.amount = Number(data.price.amount).toFixed(2);
      offer.currency = data.price.currency;
    }
    if (data.quota_qty !== undefined) offer.quota_qty = data.quota_qty;
    if (data.min_order_qty !== undefined) offer.min_order_qty = data.min_order_qty;
    if (data.in_stock_lead_days !== undefined) offer.in_stock_lead_days = data.in_stock_lead_days;
    if (data.order_lead_days !== undefined) offer.order_lead_days = data.order_lead_days;
    if (data.stock_status !== undefined) offer.stock_status = data.stock_status;
    if (data.valid_from !== undefined) offer.valid_from = data.valid_from;
    if (data.valid_until !== undefined) offer.valid_until = data.valid_until;
    if (data.is_active !== undefined) offer.is_active = data.is_active;
    if (data.delivery_basis !== undefined) offer.delivery_basis = data.delivery_basis;
    if (data.lead_time !== undefined) offer.lead_time = data.lead_time;
    if (data.supplier_sku !== undefined) offer.supplier_sku = data.supplier_sku;
    if (data.source !== undefined) offer.source = data.source;
    if (offer.valid_from && offer.valid_until && offer.valid_until < offer.valid_from)
      return invalid("valid_until", "offer_validity_range_invalid");
    snapshot(offer, who.name);
    return HttpResponse.json(offerOf(offer, who.prices));
  }),

  // --- бригады
  http.get("*/erp/catalog/brigades", ({ request }) => {
    const who = guard("read");
    if (isResponse(who)) return who;
    const params = new URL(request.url).searchParams;
    const q = params.get("q");
    const kind = params.get("kind");
    const inactive = params.get("include_inactive") === "true";
    const rows = readErpCatalog()
      .brigades.filter(
        (b) =>
          (inactive || b.is_active) &&
          (!kind || b.kind === kind) &&
          (contains(b.name, q) || contains(b.specialization, q)),
      )
      .map((b) => brigadeOf(b, who));
    return HttpResponse.json(pageOf(rows, params));
  }),
  http.post("*/erp/catalog/brigades", async ({ request }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const data = await body<Partial<BrigadeCreate>>(request);
    if (!data.name?.trim()) return invalid("name", "brigade_name_required");
    if (data.rate && !who.rates) return erpForbidden("CREW_RATES_REQUIRED");
    const brigade: MockBrigade = {
      id: nextId(),
      name: data.name.trim(),
      kind: data.kind ?? "brigade",
      specialization: data.specialization ?? "",
      headcount: data.headcount ?? 1,
      rate: data.rate
        ? {
            amount: Number(data.rate.amount).toFixed(2),
            currency: data.rate.currency,
            unit: data.rate_unit ?? "day",
          }
        : null,
      note: data.note ?? "",
      is_active: data.is_active ?? true,
    };
    readErpCatalog().brigades.push(brigade);
    return HttpResponse.json(brigadeOf(brigade, who), { status: 201 });
  }),
  http.patch("*/erp/catalog/brigades/:id", async ({ request, params }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const brigade = readErpCatalog().brigades.find((b) => b.id === params["id"]);
    if (!brigade) return notFound();
    const data = await body<BrigadeUpdate>(request);
    if ((data.rate !== undefined || data.rate_unit !== undefined) && !who.rates)
      return erpForbidden("CREW_RATES_REQUIRED");
    if (data.name !== undefined) {
      if (!data.name.trim()) return invalid("name", "brigade_name_required");
      brigade.name = data.name.trim();
    }
    if (data.kind !== undefined) brigade.kind = data.kind;
    if (data.specialization !== undefined) brigade.specialization = data.specialization;
    if (data.headcount !== undefined) brigade.headcount = data.headcount;
    if (data.note !== undefined) brigade.note = data.note;
    if (data.is_active !== undefined) brigade.is_active = data.is_active;
    if (data.rate !== undefined) {
      brigade.rate = data.rate
        ? {
            amount: Number(data.rate.amount).toFixed(2),
            currency: data.rate.currency,
            unit: data.rate_unit ?? brigade.rate?.unit ?? "day",
          }
        : null;
    } else if (data.rate_unit !== undefined && brigade.rate) {
      brigade.rate = { ...brigade.rate, unit: data.rate_unit };
    }
    return HttpResponse.json(brigadeOf(brigade, who));
  }),

  // --- запросы на категории (состояние общее с Admin · Компания)
  http.get("*/erp/catalog/category-requests", ({ request }) => {
    const who = guard("read");
    if (isResponse(who)) return who;
    const status = new URL(request.url).searchParams.get("status");
    return HttpResponse.json({
      items: readCompanyMock().requests.filter((r) => !status || r.status === status),
    });
  }),
  http.post("*/erp/catalog/category-requests", async ({ request }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const data = await body<Partial<CategoryProposalIn>>(request);
    const name = (data.name ?? "").trim();
    if (!name) return invalid("name", "category_request_name_required");
    const created = updateCompanyMock((state): CategoryRequest | Response => {
      if (
        state.requests.some(
          (r) => r.status === "pending" && r.proposed_name.toLowerCase() === name.toLowerCase(),
        )
      )
        return conflict("already_pending", "Запрос на такую категорию уже на рассмотрении.");
      const parent = state.categories.find((c) => c.id === data.parent_id);
      const row: CategoryRequest = {
        id: String(state.nextId++),
        proposed_name: name,
        ...(parent ? { parent_name: parent.name } : {}),
        ...(data.justification?.trim() ? { justification: data.justification.trim() } : {}),
        status: "pending",
        company_name: state.company.name,
        requested_by: who.email,
        created_at: `${MOCK_TODAY}T09:00:00.000Z`,
      };
      state.requests.unshift(row);
      return row;
    });
    return created instanceof Response ? created : HttpResponse.json(created, { status: 201 });
  }),

  // --- справочники
  http.get("*/erp/catalog/exchange-rates", ({ request }) => {
    const who = guard("read");
    if (isResponse(who)) return who;
    const params = new URL(request.url).searchParams;
    const currency = params.get("currency")?.toUpperCase();
    const state = readErpCatalog();
    // Курс, введённый в Admin · Компания, показывается и здесь.
    const manual = readCompanyMock().fx.journal.filter((j) => j.kind === "manual");
    const extra = manual
      .filter(
        (j) =>
          !state.rates.some(
            (r) => r.currency === "USD" && r.rate_date === j.rate_date && r.source === "MANUAL",
          ),
      )
      .map((j) => ({
        id: `m${j.id}`,
        currency: "USD",
        rate_to_uzs: j.rate_to_uzs,
        rate_date: j.rate_date,
        source: "MANUAL" as const,
      }));
    const rows = [...state.rates, ...extra]
      .filter((r) => !currency || r.currency === currency)
      .sort(
        (a, b) => b.rate_date.localeCompare(a.rate_date) || a.currency.localeCompare(b.currency),
      );
    return HttpResponse.json(pageOf(rows, params));
  }),
  // План 1.8: подбор МХИК — две позиции классификатора на «кабел», «реле» — недоступный классификатор (проверка запаса)
  http.get("*/erp/catalog/mxik", ({ request }) => {
    const q = (new URL(request.url).searchParams.get("q") ?? "").toLowerCase();
    if (q.startsWith("реле")) {
      return HttpResponse.json(
        {
          code: "BACKEND_UNAVAILABLE",
          message: "Классификатор МХИК не отвечает — введите код вручную.",
          source: "erp",
          details: { reason: "mxik_unavailable" },
        },
        { status: 503 },
      );
    }
    if (q.startsWith("накладк")) {
      // X-16: настоящий ответ классификатора на «накладка», как его отдаёт ERP: слово в названии, код товара выше узла группы,
      // под названием — путь по группам
      return HttpResponse.json({
        items: [
          {
            code: "06813002002002005",
            name: "Накладка тормозная для автомобилей: HOWO, передняя (1 шт, 10 отв)",
            group: "ИЗДЕЛИЯ ИЗ КАМНЯ, ГИПСА, ЦЕМЕНТА, АСБЕСТА, СЛЮДЫ ИЛИ АНАЛОГИЧНЫХ МАТЕРИАЛОВ",
            path: "ИЗДЕЛИЯ ИЗ КАМНЯ, ГИПСА, ЦЕМЕНТА, АСБЕСТА, СЛЮДЫ ИЛИ АНАЛОГИЧНЫХ МАТЕРИАЛОВ › Фрикционные материалы и изделия из них, не содержащие асбест",
            unit: "шт.",
            package: "",
          },
          {
            code: "07302001001000370",
            name: "Изделия из черных металлов, используемые для строительных конструкций (кроме профилей, подкладок профильных и стыковых накладок)",
            group: "ИЗДЕЛИЯ ИЗ ЧЕРНЫХ МЕТАЛЛОВ",
            path: "ИЗДЕЛИЯ ИЗ ЧЕРНЫХ МЕТАЛЛОВ › Изделия из черных металлов, используемые для строительных конструкций",
            unit: "шт.",
            package: "",
          },
          {
            code: "06813002002000000",
            name: "Накладка тормозная для автомобилей",
            group: "ИЗДЕЛИЯ ИЗ КАМНЯ, ГИПСА, ЦЕМЕНТА, АСБЕСТА, СЛЮДЫ ИЛИ АНАЛОГИЧНЫХ МАТЕРИАЛОВ",
            path: "ИЗДЕЛИЯ ИЗ КАМНЯ, ГИПСА, ЦЕМЕНТА, АСБЕСТА, СЛЮДЫ ИЛИ АНАЛОГИЧНЫХ МАТЕРИАЛОВ › Фрикционные материалы и изделия из них, не содержащие асбест",
            unit: "шт.",
            package: "",
          },
        ],
      });
    }
    const items = q.startsWith("кабел")
      ? [
          {
            code: "08544001001000000",
            name: "Кабели силовые с медными жилами",
            group: "Кабели",
            unit: "метр",
            package: "барабан",
          },
          {
            code: "08544001002000000",
            name: "Кабели контрольные",
            group: "Кабели",
            unit: "метр",
            package: "бухта",
          },
        ]
      : [];
    return HttpResponse.json({ items });
  }),

  http.get("*/erp/catalog/hs-codes", ({ request }) => {
    const who = guard("read");
    if (isResponse(who)) return who;
    const params = new URL(request.url).searchParams;
    const q = params.get("q");
    const level = params.get("level");
    const rows = readErpCatalog().hs.filter(
      (c) =>
        (!q || c.code.startsWith(q.trim()) || contains(c.name, q)) &&
        (!level || c.level === Number(level)) &&
        (params.get("active") !== "true" || c.is_active),
    );
    return HttpResponse.json(pageOf(rows, params));
  }),
  http.post("*/erp/catalog/hs-codes", async ({ request }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const data = await body<Partial<HsCodeCreate>>(request);
    const code = data.code ?? "";
    const name = (data.name ?? "").trim();
    if (!/^\d{2}$|^\d{4}$|^\d{6}$|^\d{8}$|^\d{10}$/.test(code))
      return invalid("code", "hs_code_invalid");
    if (!name) return invalid("name", "hs_name_required");
    const state = readErpCatalog();
    if (state.hs.some((c) => c.code === code))
      return conflict("hs_code_exists", "Такой код ТН ВЭД уже есть в справочнике.");
    const row: HsCode = {
      id: nextId(),
      code,
      name,
      unit_name: data.unit_name ?? "",
      extra_unit_name: data.extra_unit_name ?? "",
      level: code.length as HsCode["level"],
      valid_from: data.valid_from ?? null,
      valid_until: data.valid_until ?? null,
      is_active: !data.valid_until || data.valid_until >= MOCK_TODAY,
      source: "вручную",
    };
    state.hs.push(row);
    state.hs.sort((a, b) => a.code.localeCompare(b.code));
    return HttpResponse.json(row, { status: 201 });
  }),
  http.patch("*/erp/catalog/hs-codes/:id", async ({ request, params }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const row = readErpCatalog().hs.find((c) => c.id === params["id"]);
    if (!row) return notFound();
    const data = await body<HsCodeUpdate>(request);
    if (data.name !== undefined) {
      if (!data.name.trim()) return invalid("name", "hs_name_required");
      row.name = data.name.trim();
    }
    if (data.unit_name !== undefined) row.unit_name = data.unit_name;
    if (data.extra_unit_name !== undefined) row.extra_unit_name = data.extra_unit_name;
    if (data.valid_from !== undefined) row.valid_from = data.valid_from;
    if (data.valid_until !== undefined) row.valid_until = data.valid_until;
    if (row.valid_from && row.valid_until && row.valid_until < row.valid_from)
      return invalid("valid_until", "hs_validity_range_invalid");
    row.is_active = !row.valid_until || row.valid_until >= MOCK_TODAY;
    return HttpResponse.json(row);
  }),
  http.get("*/erp/catalog/manufacturers", ({ request }) => {
    const who = guard("read");
    if (isResponse(who)) return who;
    const params = new URL(request.url).searchParams;
    const inactive = params.get("include_inactive") === "true" && who.full;
    const rows = readErpCatalog().manufacturers.filter(
      (m) => (inactive || m.is_active) && contains(m.name, params.get("q")),
    );
    return HttpResponse.json(pageOf(rows.map(brandOf), params));
  }),
  http.post("*/erp/catalog/manufacturers", async ({ request }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const data = await body<Partial<ManufacturerCreate>>(request);
    const name = (data.name ?? "").trim();
    if (!name) return invalid("name", "name_required");
    const state = readErpCatalog();
    // Без учёта регистра и пробелов, выключенные тоже; ERP называет двойника (`existing`)
    const key = (text: string) => text.toLowerCase().split(/\s+/).join("");
    const twin = state.manufacturers.find((m) => key(m.name) === key(name));
    if (twin) {
      return HttpResponse.json(
        {
          code: "CONFLICT",
          message: "Такой производитель уже есть в справочнике.",
          source: "erp",
          details: {
            reason: "manufacturer_exists",
            existing_id: twin.id,
            existing: { id: Number(twin.id), name: twin.name },
          },
        },
        { status: 409 },
      );
    }
    const country = COUNTRIES.find((c) => c.id === data.country_id);
    const row: Manufacturer = {
      id: nextId(),
      name,
      country_id: country?.id ?? null,
      country_name: country?.name ?? null,
      website: data.website ?? "",
      is_active: data.is_active ?? true,
      company_id: data.company_id ?? null,
      company_name: null,
      company_roles: [],
      products_count: null,
    };
    state.manufacturers.push(row);
    return HttpResponse.json(brandOf(row), { status: 201 });
  }),
  http.patch("*/erp/catalog/manufacturers/:id", async ({ request, params }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const row = readErpCatalog().manufacturers.find((m) => m.id === params["id"]);
    if (!row) return notFound();
    const data = await body<ManufacturerUpdate>(request);
    if (data.name !== undefined) {
      if (!data.name.trim()) return invalid("name", "name_required");
      row.name = data.name.trim();
    }
    if (data.country_id !== undefined) {
      const country = COUNTRIES.find((c) => c.id === data.country_id);
      row.country_id = country?.id ?? null;
      row.country_name = country?.name ?? null;
    }
    if (data.website !== undefined) row.website = data.website;
    if (data.is_active !== undefined) row.is_active = data.is_active;
    if (data.company_id !== undefined) row.company_id = data.company_id;
    return HttpResponse.json(brandOf(row));
  }),

  // --- техдокументация
  http.get("*/erp/docs/files", ({ request }) => {
    const who = guard("read");
    if (isResponse(who)) return who;
    const params = new URL(request.url).searchParams;
    const q = params.get("q");
    const rows = readErpCatalog()
      .docs.map((d) => d.doc)
      .filter(
        (d) =>
          (contains(d.title, q) ||
            contains(d.original_name, q) ||
            contains(d.product?.name ?? "", q)) &&
          (!params.get("kind") || d.kind === params.get("kind")) &&
          (!params.get("product_id") || d.product?.id === params.get("product_id")) &&
          (!params.get("deal_id") || d.dealId === params.get("deal_id")) &&
          (!params.get("review_state") || d.review_state === params.get("review_state")),
      )
      .sort((a, b) => b.created_at.localeCompare(a.created_at))
      .map(docOf);
    return HttpResponse.json(pageOf(rows, params));
  }),
  http.post("*/erp/docs/files", async ({ request }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const form = await parseUpload(request);
    const file = form?.file;
    if (!form || !file) return invalid("file", "no_file_provided");
    const name = file.name;
    const ext = name.slice(name.lastIndexOf(".")).toLowerCase();
    if (![".pdf", ".png", ".jpg", ".jpeg", ".doc", ".docx", ".xls", ".xlsx"].includes(ext))
      return invalid("file", "file_type_not_allowed");
    if (file.bytes.length > 20 * 1024 * 1024)
      return failure(413, "PAYLOAD_TOO_LARGE", "Файл больше 20 МБ.", "bff", {
        max_bytes: 20 * 1024 * 1024,
      });
    const productId = form.fields["product_id"] || null;
    const dealId = form.fields["deal_id"] || null;
    if (!productId && !dealId) return invalid("product_id", "tech_doc_link_required");
    const kind = form.fields["kind"] || "other";
    if (!readKinds().some((k) => k.active && k.code === kind))
      return invalid("kind", "tech_doc_kind_invalid");
    const issuedAt = form.fields["issued_at"] || null;
    const validUntil = form.fields["valid_until"] || null;
    if (issuedAt && validUntil && validUntil < issuedAt)
      return invalid("valid_until", "tech_doc_validity_range_invalid");
    const bytes = file.bytes;
    const type =
      ext === ".pdf"
        ? "application/pdf"
        : ext === ".png"
          ? "image/png"
          : ext === ".jpg" || ext === ".jpeg"
            ? "image/jpeg"
            : file.type || "application/octet-stream";
    const doc = {
      id: nextId(),
      kind,
      kind_name: kindTitle(kind),
      number: (form.fields["number"] ?? "").trim(),
      issued_by: (form.fields["issued_by"] ?? "").trim(),
      issued_at: issuedAt,
      valid_until: validUntil,
      is_expired: validUntil !== null && validUntil < MOCK_TODAY,
      client_visible:
        form.fields["client_visible"] !== undefined
          ? form.fields["client_visible"] === "true"
          : readKinds().some((k) => k.code === kind && k.client_visible_default),
      review_state: "approved" as const,
      partner: null,
      title: (form.fields["title"] ?? "").trim() || name.replace(/\.[^.]+$/, ""),
      original_name: name,
      content_type: type,
      size_bytes: bytes.length,
      previewable: ["application/pdf", "image/png", "image/jpeg"].includes(type),
      product: productId ? productRef(productId) : null,
      dealId,
      uploaded_by: who.name,
      created_at: `${MOCK_TODAY}T10:00:00Z`,
    };
    readErpCatalog().docs.unshift({ doc, bytes });
    return HttpResponse.json(docOf(doc), { status: 201 });
  }),
  http.patch("*/erp/docs/files/:id", async ({ request, params }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const found = readErpCatalog().docs.find((d) => d.doc.id === params["id"]);
    if (!found) return notFound();
    const data = await body<TechDocUpdate>(request);
    const doc = found.doc;
    if (data.kind !== undefined) {
      if (!readKinds().some((k) => k.active && k.code === data.kind))
        return invalid("kind", "tech_doc_kind_invalid");
      doc.kind = data.kind;
      doc.kind_name = kindTitle(data.kind);
    }
    if (data.title !== undefined && data.title.trim()) doc.title = data.title.trim();
    if (data.number !== undefined) doc.number = data.number.trim();
    if (data.issued_by !== undefined) doc.issued_by = data.issued_by.trim();
    if (data.issued_at !== undefined) doc.issued_at = data.issued_at;
    if (data.valid_until !== undefined) doc.valid_until = data.valid_until;
    if (data.client_visible !== undefined) doc.client_visible = data.client_visible;
    if (doc.issued_at && doc.valid_until && doc.valid_until < doc.issued_at)
      return invalid("valid_until", "tech_doc_validity_range_invalid");
    doc.is_expired = doc.valid_until !== null && doc.valid_until < MOCK_TODAY;
    return HttpResponse.json(docOf(doc));
  }),
  http.post("*/erp/docs/files/:id/review", async ({ request, params }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const found = readErpCatalog().docs.find((d) => d.doc.id === params["id"]);
    if (!found) return notFound();
    const data = await body<TechDocReview>(request);
    const doc = found.doc;
    if (doc.review_state !== "pending")
      return failure(409, "TECH_DOC_NOT_PENDING", "Решение по документу уже принято.", "erp");
    if (data.decision === "approve") {
      doc.review_state = "approved";
      doc.client_visible =
        data.client_visible ??
        readKinds().some((k) => k.code === doc.kind && k.client_visible_default);
    } else {
      doc.review_state = "rejected";
      doc.client_visible = false;
    }
    return HttpResponse.json(docOf(doc));
  }),
  http.delete("*/erp/docs/files/:id", ({ params }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const state = readErpCatalog();
    const index = state.docs.findIndex((d) => d.doc.id === params["id"]);
    if (index < 0) return notFound();
    state.docs.splice(index, 1);
    return new HttpResponse(null, { status: 204 });
  }),
  http.get("*/erp/docs/files/:id/content", ({ params }) => {
    const who = guard("read");
    if (isResponse(who)) return who;
    const found = readErpCatalog().docs.find((d) => d.doc.id === params["id"]);
    if (!found) return notFound();
    return new HttpResponse(found.bytes, {
      headers: {
        "Content-Type": "application/octet-stream",
        "Content-Disposition": `attachment; filename="${found.doc.original_name}"`,
        "X-Content-Type-Options": "nosniff",
      },
    });
  }),
  http.get("*/erp/docs/deals", ({ request }) => {
    const who = guard("read");
    if (isResponse(who)) return who;
    const q = (new URL(request.url).searchParams.get("q") ?? "").trim().toLowerCase();
    const items = DEALS.filter(
      (d) =>
        !q ||
        dealNumber(d).toLowerCase().includes(q.replace(/^zv/, "зв").replace(/^pr/, "пр")) ||
        d.title.toLowerCase().includes(q) ||
        d.company.toLowerCase().includes(q),
    ).map((d) => ({
      erp_deal_id: d.id,
      number: dealNumber(d),
      title: d.title,
      company: d.company,
    }));
    return HttpResponse.json({ items, sources: { crm: "ok", erp: "ok" } });
  }),
];

function docOf(doc: MockDoc["doc"]): TechDoc {
  const deal = DEALS.find((d) => String(d.id) === doc.dealId);
  return {
    ...docRefOf(doc),
    content_type: doc.content_type,
    size_bytes: doc.size_bytes,
    previewable: doc.previewable,
    product: doc.product,
    deal: deal
      ? { id: String(deal.id), number: dealNumber(deal), title: deal.title, client: deal.company }
      : null,
    uploaded_by: doc.uploaded_by,
    created_at: doc.created_at,
  };
}
