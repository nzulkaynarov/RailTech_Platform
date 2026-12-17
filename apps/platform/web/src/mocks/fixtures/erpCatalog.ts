import type {
  Brigade,
  CatalogCountryRef,
  CatalogOffer,
  ExchangeRateRow,
  HsCode,
  Manufacturer,
  TechDoc,
} from "../../shared/api/generated/model";

/**
 * Вымышленные данные «Расчёт · Номенклатура и партнёры» и «Техдокументация» для MSW (D2-3, BFF 0.26.0): позиции с
 * предложениями партнёров, бригады, справочники и файлы-образцы (сгенерированные заглушки без чертежей). Состояние живёт
 * в памяти страницы: изменения видны следующему запросу; `resetErpCatalog()` возвращает исходное (тесты).
 */

/** «Сегодня» мока: сроки цен считаются от него, а не от часов, чтобы снимки и e2e не плыли. */
export const MOCK_TODAY = "2026-10-28";
const EXPIRING_DAYS = 14;

export interface MockOffer {
  id: string;
  itemId: string;
  supplierId: string;
  supplier_sku: string;
  amount: string;
  currency: string;
  quota_qty: number;
  min_order_qty: number;
  in_stock_lead_days: number;
  order_lead_days: number;
  stock_status: string | null;
  valid_from: string | null;
  valid_until: string | null;
  is_active: boolean;
  delivery_basis: string | null;
  lead_time: string;
  source: "price_list" | "rfq_reply" | "manual";
  updated_at: string;
  /** История цены (CAT-1): снимки, новые сверху. */
  history: {
    at: string;
    amount: string;
    currency: string;
    valid_from: string | null;
    valid_until: string | null;
    delivery_basis: string | null;
    source: "price_list" | "rfq_reply" | "manual";
    by: string | null;
  }[];
}

/** Изменение карточки из прайса партнёра, ждёт решения (CAT-1). */
export interface MockProposal {
  id: string;
  field: "name" | "description" | "category" | "hs_code" | "uom" | "domain_type" | "gost_drawing";
  current: string;
  proposed: string;
  supplierId: string;
  created_at: string;
  /** Предложение прислал партнёр из кабинета (PART-3): такие предложения попадают в очередь проверки. */
  partner?: boolean;
}

/** Открытая проверка карточки партнёра (PART-3): когда отправлена; просрочена ли — задаёт сид, часов у мока нет. */
export interface MockReview {
  submitted_at: string;
  overdue: boolean;
}

/** Фото позиции в моке: байты хранятся как есть, порядок — порядок в массиве `images`. */
export interface MockImage {
  id: string;
  alt: string;
  is_main: boolean;
  type: string;
  bytes: Uint8Array;
}

export interface MockItem {
  id: string;
  /** План 1.8: МХИК (ИКПУ); нет — код не задан */
  mxik?: { code: string; name: string; unit: string; package: string } | null;
  sku: string;
  name: string;
  kind: "stock" | "on_order" | "service_fixed" | "service_milestones" | "service_time";
  unitId: string | null;
  vat_rate: string | null;
  categoryId: string | null;
  status: "DRAFT" | "REVIEW" | "RETURNED" | "PUBLISHED" | "ARCHIVED";
  /** Открытая проверка (PART-3); у карточки не на проверке — `null`. */
  review: MockReview | null;
  /** Цена-витрина, сум (PART-3); `null` — не задана. */
  list_price: string | null;
  description: string;
  gost_drawing: string;
  hs_code: string;
  brand: string | null;
  brandId: string | null;
  mpn: string;
  sourceSupplierId: string | null;
  proposals: MockProposal[];
  countryId: string | null;
  warranty_months: number | null;
  warranty_terms: string;
  images: MockImage[];
  /** ADR-0027: черновик из строк расчёта — сколько раз спрашивали и в каких заявках (новые первыми) */
  demand?: number;
  askedIn?: string[];
  /** CATALOG-ARCHIVE-1: где карточка используется (КП, счёт…): с этим её не удалить, только в архив */
  /** Карточка партнёра, которой сотрудник не распоряжается: без «В архив» и «Удалить» (`can_manage = false`) */
  foreign?: boolean;
  /** До архива карточка была опубликована: возврат вернёт её опубликованной, если она проходит проверку публикации */
  wasPublished?: boolean;
  usedIn?: { kind: string; count: number; refs: { id: string; number: string }[] }[];
}

export interface MockSupplier {
  id: string;
  name: string;
  tin: string;
  registration_number: string;
  country: string;
  country_id: string | null;
  currency: string | null;
  is_manufacturer: boolean;
  contact_person: string;
  phone: string;
  email: string;
  website: string;
  legal_address: string;
}

export interface MockBrigade extends Omit<Brigade, "rate" | "rate_visible"> {
  rate: { amount: string; currency: string; unit: "day" | "hour" } | null;
}

export interface MockDoc {
  doc: Omit<TechDoc, "deal"> & { dealId: string | null };
  bytes: Uint8Array;
}

export interface MockDeal {
  id: number;
  title: string;
  company: string;
  stage_code: string;
  created_at: string;
}

export const UNITS = [
  { id: "1", code: "pcs", name: "шт" },
  { id: "2", code: "m", name: "м" },
  { id: "3", code: "set", name: "компл." },
  { id: "4", code: "md", name: "чел.-день" },
  { id: "5", code: "svc", name: "услуга" },
];
export const CURRENCIES = [
  { code: "UZS", symbol: "сум" },
  { code: "USD", symbol: "$" },
  { code: "EUR", symbol: "€" },
];
export const DELIVERY_BASES = [
  { code: "EXW", name: "Ex Works" },
  { code: "FCA", name: "Free Carrier" },
  { code: "DAP", name: "Delivered at Place" },
];
export const COUNTRIES = [
  { id: "1", name: "Узбекистан", names: { ru: "Узбекистан", uz: "Özbekiston", en: "Uzbekistan" } },
  { id: "2", name: "Россия", names: { ru: "Россия", uz: "Rossiya", en: "Russia" } },
  { id: "3", name: "Германия", names: { ru: "Германия", uz: "Germaniya", en: "Germany" } },
] satisfies CatalogCountryRef[];
/** Справочник видов документов товара: сид миграции ERP (CAT-CARD-1). */
export const DOC_KINDS = [
  {
    code: "certificate",
    name: "Сертификат соответствия",
    has_validity: true,
    client_visible_default: true,
  },
  {
    code: "declaration",
    name: "Декларация о соответствии",
    has_validity: true,
    client_visible_default: true,
  },
  { code: "passport", name: "Паспорт изделия", has_validity: false, client_visible_default: true },
  { code: "manual", name: "Инструкция", has_validity: false, client_visible_default: true },
  {
    code: "warranty_card",
    name: "Гарантийный талон",
    has_validity: false,
    client_visible_default: true,
  },
  { code: "tz", name: "Техническое задание", has_validity: false, client_visible_default: false },
  { code: "drawing", name: "Чертёж", has_validity: false, client_visible_default: false },
  { code: "pnr", name: "Регламент ПНР", has_validity: false, client_visible_default: false },
  { code: "other", name: "Прочее", has_validity: false, client_visible_default: false },
];

export function kindName(code: string): string {
  return DOC_KINDS.find((k) => k.code === code)?.name ?? code;
}

export const DEALS: MockDeal[] = [
  {
    id: 905,
    title: "Монтаж насосных агрегатов",
    company: "АО «Пример-Ресурс»",
    stage_code: "CALCULATING",
    created_at: "2026-10-05T09:00:00Z",
  },
  {
    id: 904,
    title: "Поставка насосов Н65",
    company: "ООО «Демо-Путь»",
    stage_code: "CONTRACT_SIGNED",
    created_at: "2026-10-01T09:00:00Z",
  },
];

/** Номер для показа: `ЗВ-2026-905` (заявка) или `ПР-…` (проект, договор подписан) — как считает BFF до ERP-09. */
export function dealNumber(deal: MockDeal): string {
  const prefix = deal.stage_code === "CONTRACT_SIGNED" ? "ПР" : "ЗВ";
  return `${prefix}-${deal.created_at.slice(0, 4)}-${String(deal.id).padStart(3, "0")}`;
}

/** Сохранённый «образец» файла: корректный PDF с латинским текстом-заглушкой (без чертежей и реальных документов). */
export function makePdf(title: string, lines: readonly string[]): Uint8Array {
  const text = [title, ...lines];
  const stream = [
    "0.2 0.2 0.2 RG 1 w 60 740 475 -2 re S",
    ...text.map(
      (line, index) =>
        `BT /F1 ${String(index === 0 ? 18 : 12)} Tf 60 ${String(760 - index * 22)} Td (${line.replace(/[()\\]/g, "")}) Tj ET`,
    ),
    "60 400 200 150 re S 60 400 m 260 550 l S 60 550 m 260 400 l S",
  ].join("\n");
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
    `<< /Length ${String(stream.length)} >>\nstream\n${stream}\nendstream`,
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
  ];
  let out = "%PDF-1.4\n";
  const offsets: number[] = [];
  objects.forEach((body, index) => {
    offsets.push(out.length);
    out += `${String(index + 1)} 0 obj\n${body}\nendobj\n`;
  });
  const xref = out.length;
  out += `xref\n0 ${String(objects.length + 1)}\n0000000000 65535 f \n`;
  for (const offset of offsets) out += `${String(offset).padStart(10, "0")} 00000 n \n`;
  out += `trailer\n<< /Size ${String(objects.length + 1)} /Root 1 0 R >>\nstartxref\n${String(xref)}\n%%EOF\n`;
  return new TextEncoder().encode(out);
}

function offer(
  id: number,
  itemId: string,
  supplierId: string,
  amount: string,
  currency: string,
  extra: Partial<MockOffer> = {},
): MockOffer {
  return {
    id: String(id),
    itemId,
    supplierId,
    supplier_sku: `П-${String(id).padStart(3, "0")}`,
    amount,
    currency,
    quota_qty: 0,
    min_order_qty: 1,
    in_stock_lead_days: 0,
    order_lead_days: 14,
    stock_status: null,
    valid_from: null,
    valid_until: "2027-03-31",
    is_active: true,
    delivery_basis: "FCA",
    lead_time: "",
    source: "manual",
    updated_at: "2026-10-20T09:00:00Z",
    history: [],
    ...extra,
  };
}

/** Образцы фото: маленькие PNG-картинки-заглушки (не снимки реальных изделий). */
const SAMPLE_PHOTOS = [
  "iVBORw0KGgoAAAANSUhEUgAAAGAAAABgCAIAAABt+uBvAAAAmUlEQVR42u3YMQ0AQAgEQdQh5zVhkh4HX5Mwm1Mw5UXrWyAABAgQIECAAAESIECAAAECBAiQAAECBAgQIECABAgQIECAAAECBEiAAAECBOgsUL5aNUCAAAECBAgQIECAAAECBAgQIEAOM0CAAAECBAiQAAECBAgQIECABAgQIECAAAECBEiAAAECBAgQIEACBAgQIECAAJ1oAPoDwL9WmgTlAAAAAElFTkSuQmCC",
  "iVBORw0KGgoAAAANSUhEUgAAAGAAAABgCAIAAABt+uBvAAAA/klEQVR42u3bwRUCIQxAwZRjdZZoV9ztwNUnCYGd/7aA7BwhxNDHAgEgQIAAAQIECJAAAQIECBAgQIAECBAgQIAAXfR6Pr7/7gX0E81aptjCZaFU7KhTaRQ70lQyxdY6BUaxu062URygk2oUZ+jkGcUxOklGcZJOhhGgWqDlOtON4jyduUaAADUBaqUz0QhQCVBDnVlGgAABAgQIECBAgAABAgQIEKB7AjkPAuRMGhCg9kBuVt3NAyoAGvaD2hpl/IgdxXVAw5ZrE6PU+W3aNwBKYqoZ22ufTkD/S9WP6sVhY6AtAgQIECBAgAABAiRAgAABAgQIECABAgQIUJPe+6urKP498sUAAAAASUVORK5CYII=",
  "iVBORw0KGgoAAAANSUhEUgAAAGAAAABgCAIAAABt+uBvAAAAmElEQVR42u3QMQ0AQAjAQHSi6e2yo4BfScg1VXBR+hYIAAECBAgQIECABAgQIECAAAECJECAAAECBAjQUL5cGRAgQIAAAQIECBAgQIAAAQIECBAgQIAAAQIECBAgQIAAAQIECBAgQIAAAQIECBAgQIAAAQIECBAgQIAACRAgQIAAAQIESIAAAQIECBAgQAIECBAgQIAAna4Btsg41savzSQAAAAASUVORK5CYII=",
];

function fromBase64(value: string): Uint8Array {
  return Uint8Array.from(atob(value), (c) => c.charCodeAt(0));
}

function photo(id: string, alt: string, isMain: boolean, sample: number): MockImage {
  return {
    id,
    alt,
    is_main: isMain,
    type: "image/png",
    bytes: fromBase64(SAMPLE_PHOTOS[sample] ?? ""),
  };
}

/**
 * Склад, расчёт и КП мока живут своими id позиций вне каталога мока; у части из них есть фото-образец (ЕД-4), чтобы строки
 * показывали миниатюру, а не только значок типа. id фото — «9» и номер позиции, как у настоящего главного фото.
 */
const OUTSIDE_PHOTOS: Record<string, number> = { "31": 0, "32": 1, "33": 2, "34": 0, "41": 1 };

export function outsidePhoto(itemId: string): MockImage | null {
  const sample = OUTSIDE_PHOTOS[itemId];
  return sample === undefined ? null : photo(`9${itemId}`, "Образец", true, sample);
}

function seedItems(): MockItem[] {
  const base = {
    status: "PUBLISHED" as MockItem["status"],
    review: null as MockReview | null,
    list_price: null as string | null,
    description: "",
    gost_drawing: "",
    hs_code: "",
    brand: null,
    brandId: null,
    mpn: "",
    sourceSupplierId: null,
    proposals: [] as MockProposal[],
    countryId: null,
    warranty_months: null,
    warranty_terms: "",
    images: [] as MockImage[],
  };
  return [
    {
      ...base,
      id: "1",
      usedIn: [
        {
          kind: "quote",
          count: 2,
          refs: [
            { id: "71", number: "КП-2026-0071" },
            { id: "72", number: "КП-2026-0072" },
          ],
        },
        { kind: "warehouse", count: 3, refs: [] },
      ],
      sku: "RT-0001",
      name: "Кабель силовой ВВГнг 3×2,5",
      kind: "stock",
      unitId: "2",
      vat_rate: null,
      categoryId: "5",
      description: "Кабель медный с ПВХ-изоляцией, негорючий",
      gost_drawing: "ГОСТ 31996",
      hs_code: "854449",
      mxik: {
        code: "08544001001000000",
        name: "Кабели силовые с медными жилами",
        unit: "метр",
        package: "",
      },
      brand: "Электрокабель-Тест",
      brandId: "1",
      mpn: "ВВГ-3-2.5",
      images: [
        photo("101", "Кабель, общий вид", true, 0),
        photo("102", "Кабель, срез", false, 1),
        photo("103", "Кабель, бухта", false, 2),
      ],
    },
    {
      ...base,
      id: "2",
      sku: "RT-0002",
      name: "Реле защиты РЗ-1",
      kind: "on_order",
      unitId: "1",
      vat_rate: "12.00",
      categoryId: "5",
      hs_code: "853690",
      mxik: { code: "08536001001000000", name: "Реле защиты", unit: "штука", package: "" },
    },
    {
      ...base,
      id: "3",
      sku: "RT-0003",
      name: "Насос Н65, 25 м",
      kind: "stock",
      unitId: "1",
      vat_rate: null,
      categoryId: "1",
      gost_drawing: "ГОСТ 8240",
      hs_code: "730210",
      mxik: {
        code: "07302001001000299",
        name: "Профили строительные",
        unit: "штука",
        package: "",
      },
      brand: "Ровно-Сталь",
      brandId: "2",
      countryId: "2",
      warranty_months: 36,
      warranty_terms: "Замена при заводском браке в течение срока гарантии.",
    },
    {
      ...base,
      id: "4",
      sku: "RT-0004",
      name: "Монтаж насосного агрегата",
      kind: "service_fixed",
      unitId: "5",
      vat_rate: "12.00",
      categoryId: "1",
    },
    {
      ...base,
      id: "5",
      sku: "RT-0005",
      name: "Пусконаладочные работы",
      kind: "service_time",
      unitId: "4",
      vat_rate: "0.00",
      categoryId: null,
      status: "DRAFT",
    },
    // PART-3: карточки партнёра «Южный Металл» (партнёр 2) в очереди проверки
    {
      ...base,
      id: "6",
      sku: "RT-0006",
      name: "Болт М20×80 оцинкованный",
      kind: "on_order",
      unitId: "1",
      vat_rate: null,
      categoryId: "1",
      status: "REVIEW",
      review: { submitted_at: "2026-10-26T09:30:00+05:00", overdue: true },
      description: "Болт с шестигранной головкой, класс прочности 8.8",
      brand: "Ровно-Сталь",
      brandId: "2",
      mpn: "BM20-80",
      sourceSupplierId: "2",
    },
    {
      ...base,
      id: "7",
      sku: "RT-0007",
      name: "Шайба пружинная 20",
      kind: "on_order",
      unitId: "1",
      vat_rate: null,
      categoryId: "1",
      status: "REVIEW",
      review: { submitted_at: "2026-10-28T08:00:00+05:00", overdue: false },
      // МХИК-1: карточка иностранного поставщика — код товара из 6 цифр, без МХИК и сертификата; публикуется
      hs_code: "731816",
      brand: "Ровно-Сталь",
      brandId: "2",
      mpn: "SH-20",
      sourceSupplierId: "2",
      list_price: "1500.00",
    },
    {
      ...base,
      id: "8",
      sku: "RT-0008",
      name: "Хомут кабельный 200 мм",
      kind: "on_order",
      unitId: "1",
      vat_rate: null,
      categoryId: "5",
      hs_code: "392690",
      mxik: { code: "03926001001000000", name: "Хомуты кабельные", unit: "штука", package: "" },
      brand: "Электрокабель-Тест",
      brandId: "1",
      mpn: "HK-200",
      sourceSupplierId: "2",
      list_price: "800.00",
      proposals: [
        {
          id: "9001",
          field: "description",
          current: "",
          proposed: "Нейлоновый хомут, стойкий к ультрафиолету, упаковка 100 шт.",
          supplierId: "2",
          created_at: "2026-10-27T10:00:00+05:00",
          partner: true,
        },
      ],
    },
    // ADR-0027: «Новые из заявок» — черновики, рождённые строками расчёта
    {
      ...base,
      id: "20",
      sku: "ТВ-0020",
      name: "реле защиты рз-1",
      kind: "on_order",
      unitId: "1",
      vat_rate: null,
      categoryId: null,
      status: "DRAFT",
      demand: 3,
      askedIn: ["ЗВ-2026-014", "ЗВ-2026-009", "ЗВ-2026-002", "ЗВ-2026-001"],
    },
    {
      ...base,
      id: "21",
      sku: "ТВ-0021",
      name: "Задвижка стальная",
      kind: "on_order",
      unitId: "1",
      vat_rate: null,
      categoryId: null,
      status: "DRAFT",
      demand: 1,
      askedIn: ["ЗВ-2026-002"],
    },
    // CATALOG-ARCHIVE-1: карточка в архиве — из общего списка скрыта, видна в виде «В архиве»
    {
      ...base,
      id: "22",
      sku: "RT-0022",
      name: "Кабель контрольный КВВГ 7×1,5 (старый)",
      kind: "on_order",
      unitId: "1",
      vat_rate: null,
      categoryId: null,
      status: "ARCHIVED",
    },
  ];
}

function seedOffers(): MockOffer[] {
  return [
    offer(1, "1", "1", "12.50", "USD", {
      quota_qty: 500,
      min_order_qty: 10,
      in_stock_lead_days: 2,
      stock_status: "IN_STOCK",
      valid_until: "2026-12-31",
    }),
    offer(2, "1", "2", "13.10", "USD", {
      quota_qty: 120,
      in_stock_lead_days: 5,
      valid_until: "2026-11-05",
    }),
    offer(3, "2", "1", "310.00", "USD", { order_lead_days: 21, valid_until: "2026-11-12" }),
    offer(4, "3", "2", "1850000.00", "UZS", {
      quota_qty: 40,
      min_order_qty: 4,
      in_stock_lead_days: 7,
      stock_status: "IN_STOCK",
      valid_until: "2027-01-31",
    }),
    offer(5, "3", "3", "1790000.00", "UZS", {
      quota_qty: 0,
      order_lead_days: 30,
      valid_until: "2026-10-20",
    }),
  ];
}

function seedSuppliers(): MockSupplier[] {
  return [
    {
      id: "1",
      name: "ООО «Поставщик Север»",
      tin: "300000777",
      registration_number: "",
      country: "Узбекистан",
      country_id: "1",
      currency: "USD",
      is_manufacturer: false,
      contact_person: "Отдел продаж",
      phone: "+998 00 000 00 01",
      email: "sales@sever.example",
      website: "https://sever.example",
      legal_address: "г. Демоград, ул. Вымышленная, 10",
    },
    {
      id: "2",
      name: "АО «Южный Металл»",
      tin: "300000888",
      registration_number: "",
      country: "Россия",
      country_id: "2",
      currency: "UZS",
      is_manufacturer: false,
      contact_person: "Менеджер по насосному оборудованию",
      phone: "+7 000 000-00-02",
      email: "rail@yug.example",
      website: "",
      legal_address: "г. Примерск, пр. Образцовый, 5",
    },
    {
      id: "3",
      name: "ИП «Восточный склад»",
      tin: "300000999",
      registration_number: "",
      country: "Узбекистан",
      country_id: "1",
      currency: "UZS",
      is_manufacturer: false,
      contact_person: "",
      phone: "",
      email: "",
      website: "",
      legal_address: "",
    },
  ];
}

function seedBrigades(): MockBrigade[] {
  return [
    {
      id: "1",
      name: "Бригада монтажа №1",
      kind: "brigade",
      specialization: "Монтаж насосного оборудования",
      headcount: 4,
      rate: { amount: "900000.00", currency: "UZS", unit: "day" },
      note: "",
      is_active: true,
    },
    {
      id: "2",
      name: "Группа ПНР",
      kind: "brigade",
      specialization: "Пусконаладка систем автоматики",
      headcount: 3,
      rate: { amount: "1200000.00", currency: "UZS", unit: "day" },
      note: "Выезд по области",
      is_active: true,
    },
    {
      id: "3",
      name: "Сергей Образцов (электромонтаж)",
      kind: "person",
      specialization: "Электромонтаж, подрядчик",
      headcount: 1,
      rate: { amount: "150000.00", currency: "UZS", unit: "hour" },
      note: "",
      is_active: true,
    },
  ];
}

function seedHs(): HsCode[] {
  const row = (
    id: number,
    code: string,
    name: string,
    unit: string,
    extra: Partial<HsCode> = {},
  ): HsCode => ({
    id: String(id),
    code,
    name,
    unit_name: unit,
    extra_unit_name: "",
    level: code.length as HsCode["level"],
    valid_from: null,
    valid_until: null,
    is_active: true,
    source: "справочник",
    ...extra,
  });
  return [
    row(1, "73", "Изделия из чёрных металлов", "кг"),
    row(2, "7302", "Материалы для профильных путей из чёрных металлов", "кг"),
    row(3, "8536", "Аппаратура для коммутации электрических цепей", "кг", {
      extra_unit_name: "шт",
    }),
    row(4, "8544", "Провода и кабели изолированные", "кг", { extra_unit_name: "м" }),
    row(5, "854449", "Провода на напряжение до 80 В", "кг", {
      valid_until: "2026-06-30",
      is_active: false,
    }),
  ];
}

function seedManufacturers(): Manufacturer[] {
  return [
    {
      id: "1",
      name: "Электрокабель-Тест",
      country_id: "1",
      country_name: "Узбекистан",
      website: "",
      is_active: true,
      company_id: null,
      company_name: null,
      company_roles: [],
      products_count: null,
    },
    {
      id: "2",
      name: "Ровно-Сталь",
      country_id: "2",
      country_name: "Россия",
      website: "https://metal-trade.example",
      is_active: true,
      // ADR-0028 п. 4: завод, с которым работаем — компания с ролью «Изготовитель»
      company_id: "2",
      company_name: null,
      company_roles: [],
      products_count: null,
    },
    {
      id: "3",
      name: "Brand Test GmbH",
      country_id: "3",
      country_name: "Германия",
      website: "",
      is_active: false,
      company_id: null,
      company_name: null,
      company_roles: [],
      products_count: null,
    },
  ];
}

function seedRates(): ExchangeRateRow[] {
  return [
    { id: "1", currency: "USD", rate_to_uzs: "12650.5", rate_date: "2026-10-28", source: "CBU" },
    { id: "2", currency: "EUR", rate_to_uzs: "13840.2", rate_date: "2026-10-28", source: "CBU" },
    { id: "3", currency: "USD", rate_to_uzs: "12640", rate_date: "2026-10-27", source: "MANUAL" },
    { id: "4", currency: "RUB", rate_to_uzs: "135.8", rate_date: "2026-10-28", source: "CBU" },
  ];
}

function seedDocs(items: readonly MockItem[]): MockDoc[] {
  const make = (
    id: number,
    kind: string,
    title: string,
    name: string,
    productId: string | null,
    dealId: string | null,
    by: string,
    at: string,
    passport: Partial<
      Pick<
        TechDoc,
        | "number"
        | "issued_by"
        | "issued_at"
        | "valid_until"
        | "client_visible"
        | "review_state"
        | "partner"
      >
    > = {},
  ): MockDoc => {
    const bytes = makePdf(`SAMPLE ${kind.toUpperCase()} (placeholder)`, [
      "Generated sample file. No real drawings or documents.",
      title.replace(/[^\x20-\x7e]/g, "?"),
    ]);
    return {
      bytes,
      doc: {
        id: String(id),
        kind,
        kind_name: kindName(kind),
        title,
        number: passport.number ?? "",
        issued_by: passport.issued_by ?? "",
        issued_at: passport.issued_at ?? null,
        valid_until: passport.valid_until ?? null,
        is_expired: (passport.valid_until ?? "9999") < MOCK_TODAY,
        client_visible:
          passport.client_visible ??
          DOC_KINDS.some((k) => k.code === kind && k.client_visible_default),
        review_state: passport.review_state ?? "approved",
        partner: passport.partner ?? null,
        original_name: name,
        content_type: "application/pdf",
        size_bytes: bytes.length,
        previewable: true,
        product: productId ? refOf(items, productId) : null,
        dealId,
        uploaded_by: by,
        created_at: at,
      },
    };
  };
  return [
    make(
      1,
      "tz",
      "ТЗ на насосные агрегаты",
      "tz-strelki.pdf",
      null,
      "905",
      "Гл. инженер",
      "2026-10-26T09:10:00Z",
    ),
    make(
      2,
      "drawing",
      "Чертёж насоса Н65",
      "drawing-r65.pdf",
      "3",
      "904",
      "Гл. инженер",
      "2026-10-25T14:00:00Z",
    ),
    make(
      3,
      "certificate",
      "Сертификат соответствия на кабель",
      "cert-vvg.pdf",
      "1",
      null,
      "Снабженец",
      "2026-10-24T11:30:00Z",
      {
        number: "RU-0042-2026",
        issued_by: "Орган по сертификации (демо)",
        issued_at: "2026-01-12",
        valid_until: "2027-01-11",
      },
    ),
    make(
      4,
      "pnr",
      "Регламент ПНР систем автоматики",
      "pnr-sctb.pdf",
      "5",
      null,
      "Гл. инженер",
      "2026-10-22T08:00:00Z",
    ),
    // Документ, присланный партнёром из кабинета: ждёт решения сотрудника, клиенту не виден (FX-2)
    make(
      5,
      "certificate",
      "Протокол испытаний профиля (партнёр)",
      "protocol-r65.pdf",
      "3",
      null,
      "Партнёр",
      "2026-10-27T10:00:00Z",
      {
        number: "ПИ-2026/14",
        issued_by: "Испытательная лаборатория (демо)",
        client_visible: false,
        review_state: "pending",
        partner: "Завод Север",
      },
    ),
  ];
}

// --- состояние -------------------------------------------------------------------------------

interface State {
  items: MockItem[];
  offers: MockOffer[];
  suppliers: MockSupplier[];
  brigades: MockBrigade[];
  hs: HsCode[];
  manufacturers: Manufacturer[];
  rates: ExchangeRateRow[];
  docs: MockDoc[];
  next: number;
}

function seed(): State {
  const items = seedItems();
  return {
    items,
    offers: seedOffers(),
    suppliers: seedSuppliers(),
    brigades: seedBrigades(),
    hs: seedHs(),
    manufacturers: seedManufacturers(),
    rates: seedRates(),
    docs: seedDocs(items),
    next: 100,
  };
}

let state: State = seed();

export const readErpCatalog = (): State => state;
export function resetErpCatalog(): void {
  state = seed();
}
export const nextId = (): string => String(state.next++);

function refOf(
  items: readonly MockItem[],
  itemId: string,
): { id: string; name: string; sku: string } | null {
  const item = items.find((i) => i.id === itemId);
  return item ? { id: item.id, name: item.name, sku: item.sku } : null;
}

export function productRef(itemId: string): { id: string; name: string; sku: string } | null {
  return refOf(state.items, itemId);
}

/** Срок цены на «сегодня» мока: действует, истекает в ближайшие 14 дней, истёк. */
export function validityOf(validUntil: string | null): CatalogOffer["validity"] {
  if (!validUntil) return "ok";
  if (validUntil < MOCK_TODAY) return "expired";
  const limit = new Date(`${MOCK_TODAY}T00:00:00Z`);
  limit.setUTCDate(limit.getUTCDate() + EXPIRING_DAYS);
  return validUntil <= limit.toISOString().slice(0, 10) ? "expiring" : "ok";
}
