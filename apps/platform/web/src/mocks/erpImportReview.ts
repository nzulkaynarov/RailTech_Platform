import { HttpResponse, http } from "msw";

import type {
  CardProvenance,
  ImportCardRef,
  ImportReview,
  ImportReviewRow,
  RequestContact,
  RequestTarget,
} from "../shared/api/generated/model";
import { writeDictionaryRows } from "./erpDictionaries";
import {
  applyReviewedImport,
  cancelReviewedImport,
  reopenImportForReview,
  setDictionaryUploadHook,
  clerkReviewer,
  settableTypes,
} from "./edsImports";
import { readCompanyMock } from "./fixtures/company";
import { readSession } from "./mockSession";

/**
 * Моки окна проверки импорта (ИМП-2Б; BFF `/erp/imports/{id}/…`, `/erp/catalog/items/{id}/provenance`). Правила — как у ERP:
 * строки правятся на месте, отметки считает «код» (пустое название, цена, количество × цена = сумма), «уже есть» — только
 * точная пара «изготовитель + артикул», похожие по названию — отдельно; применять можно только принятое; завершённый и
 * отменённый — только просмотр. Состояние держится в памяти страницы. Названия, артикулы и компании вымышленные.
 */
const AWAITING = "c0000000-0000-4000-8000-000000000144";
const REQUEST_DONE = "c0000000-0000-4000-8000-000000000141";
/** Заявка клиента, ещё «Ждёт проверки»: строки правятся, применения нет */
const REQUEST_PENDING = "c0000000-0000-4000-8000-000000000145";
/** Файл с неопределённым типом: после выбора «Прайс поставщика» ERP читает его и держит черновик проверки */
const TYPE_CHOSEN = "c0000000-0000-4000-8000-000000000142";
const PRICE_DONE = "c0000000-0000-4000-8000-000000000131";
/** Деловое письмо, загруженное «из каталога»: тип не подтверждён, строк нет (IMPORT-TRUE-1) */
const UNCONFIRMED = "c0000000-0000-4000-8000-000000000170";
/** Импорт, чей разбор закрыт для сотрудника (не автор, нет снабжения и расчёта): ERP отвечает 403 */
const NO_ACCESS = "c0000000-0000-4000-8000-000000000198";
/** Прайс на 1000 строк (окно открывается страницей, ход проверки и записи виден): для снимков и тестов */
export const BIG_PRICE = "c0000000-0000-4000-8000-000000000150";

/** Справочник файлом: вид не выбран, строки — как в файле (IMPORT-DICT-1) */
export const DICTIONARY_IMPORT = "c0000000-0000-4000-8000-000000000160";

const NAME = "Наименование";
const BRAND = "Бренд";
const MPN = "Артикул производителя";
const PRICE = "Цена";
const PRICE_FROM = "__price_from";
const QTY = "Количество";
const TOTAL = "Сумма";

const CATALOG: (ImportCardRef & { gost: string; description: string; hs: string })[] = [
  {
    id: 73,
    name: "Задвижка клиновая стальная DN100",
    brand: "Демо-насос",
    mpn: "GV100-16",
    gost: "",
    description: "Задвижка с выдвижным шпинделем",
    hs: "8481 80",
  },
  {
    id: 78,
    name: "Комплект торцевых уплотнений 45 мм",
    brand: "Демо-уплотнение",
    mpn: "MG1/45",
    gost: "",
    description: "",
    hs: "",
  },
];

/** Контрагенты и их люди для заявки из письма (вымышленные); единицы справочника — как в ERP (`core.units`) */
const CLIENTS: {
  id: number;
  name: string;
  inn: string;
  contacts: (RequestContact & { id: number })[];
}[] = [
  {
    id: 1,
    name: "ООО «Демо-Монтаж»",
    inn: "300000001",
    contacts: [
      {
        id: 11,
        name: "Анвар Демов",
        position: "Начальник снабжения",
        phone: "+998 90 000 00 11",
        email: "snab@demo-montazh.example",
      },
      { id: 12, name: "Мария Демова", position: "Инженер", phone: "", email: "" },
    ],
  },
  { id: 2, name: "ООО «Демо-Монтаж Плюс»", inn: "300000002", contacts: [] },
];
const UNITS: Record<string, { code: string; label: string }> = {
  шт: { code: "H87", label: "шт." },
  м: { code: "MTR", label: "м" },
  компл: { code: "SET", label: "компл." },
};
const UNIT_LIST = Object.values(UNITS);
/** Единица строки: код, который выбрал человек, иначе узнанное написание; нет кода — null (как в ERP) */
const unitOf = (values: Values) => {
  const picked = UNIT_LIST.find((u) => u.code === text(values, "unit_code"));
  if (picked) return picked;
  const key = text(values, "unit").toLowerCase().replace(/[.\s]/g, "");
  return key ? (UNITS[key] ?? null) : null;
};

type Values = Record<string, string | number>;
interface Draft {
  review: ImportReview;
  raw: {
    id: string;
    values: Values;
    origin: "document" | "proposed" | "manual";
    accepted: boolean;
    edited: string[];
  }[];
}

const text = (values: Values, key: string) => String(values[key] ?? "").trim();
const number = (value: string) => {
  const parsed = Number(value.replace(/\s/g, "").replace(",", "."));
  return value !== "" && Number.isFinite(parsed) ? parsed : null;
};

function problemsOf(type: string | null, values: Values): string[] {
  const found: string[] = [];
  if (type === "price_list") {
    if (!text(values, NAME)) found.push("name_missing");
    const price = text(values, PRICE);
    const parsed = price ? number(price) : null;
    if (price && (parsed === null || parsed <= 0)) found.push("price_invalid");
    const quantity = text(values, QTY);
    const total = text(values, TOTAL);
    if (price && parsed !== null && quantity && total) {
      const q = number(quantity);
      const t = number(total);
      if (q === null || t === null || Math.abs(q * parsed - t) > 0.01) found.push("sum_mismatch");
    }
  } else if (type === "request") {
    if (!text(values, "name")) found.push("name_missing");
    const quantity = text(values, "quantity");
    const parsed = quantity ? number(quantity) : null;
    if (quantity && (parsed === null || parsed <= 0)) found.push("quantity_invalid");
    if (!unitOf(values)) found.push("unit_unknown");
  }
  return found;
}

function matchOf(type: string | null, values: Values): ImportReviewRow["match"] {
  if (type !== "price_list") return { status: "new", product: null, similar: [] };
  const exact = CATALOG.find(
    (card) =>
      card.brand.toLowerCase() === text(values, BRAND).toLowerCase() &&
      card.mpn.toLowerCase() === text(values, MPN).toLowerCase() &&
      text(values, MPN) !== "",
  );
  if (exact) return { status: "exists", product: ref(exact), similar: [] };
  const words = text(values, NAME)
    .toLowerCase()
    .split(/\s+/)
    .filter((w) => w.length > 3);
  const similar = CATALOG.filter((card) => words.some((w) => card.name.toLowerCase().includes(w)));
  return { status: "new", product: null, similar: similar.slice(0, 3).map(ref) };
}

const ref = (card: ImportCardRef): ImportCardRef => ({
  id: card.id,
  name: card.name,
  brand: card.brand,
  mpn: card.mpn,
});

/** Отчёт движка прайса (как у ERP): создано, цены, предложения по чужим карточкам, замечания, «нельзя опубликовать» */
function priceReport(total: number, bad: number, dryRun: boolean) {
  const good = total - bad;
  // расхождения с чужими карточками: «карточка · поле · было → стало»; на большом прайсе их больше страницы окна
  const changed = total > 1 ? Math.min(total, 45) : 0;
  const fields = [
    ["name", "Реле РП-21", "Реле промежуточное РП-21"],
    ["uom", "шт", "комплект"],
    ["gost_drawing", "", "ГОСТ 2.101-2016"],
  ] as const;
  const proposals = Array.from({ length: changed }, (_, index) => {
    const [field, current, proposed] = fields[index % fields.length] ?? fields[0];
    return {
      row: index + 2,
      // первая — настоящая карточка мока каталога (переход из итога открывает её), остальные — вымышленные
      product_id: index === 0 ? 8 : 900 + index,
      product_name: index === 0 ? "Хомут кабельный 200 мм" : `Карточка ${String(index + 1)}`,
      product_mpn: index === 0 ? "HK-200" : `M-${String(index + 1)}`,
      field,
      current,
      proposed,
    };
  });
  return {
    status: "success",
    dry_run: dryRun,
    created: good,
    updated: 0,
    offers_created: good,
    offers_updated: 0,
    proposal_count: changed,
    proposals,
    skipped: bad,
    error_count: bad,
    warning_count: 0,
    unpublishable: good,
    missing_breakdown: good > 0 ? [{ code: "images", label: "Фото", count: good }] : [],
  };
}

const accepted = (row: Draft["raw"][number]) => row.origin !== "proposed" || row.accepted;

const PAGE = 100;

/** Метка изменения значений и принятия строк — как `revision` ERP (меняется вместе с правкой) */
function revisionOf(draft: Draft): string {
  let hash = 0;
  for (const row of draft.raw) {
    for (const char of `${row.id}${String(row.accepted)}${JSON.stringify(row.values)}`) {
      hash = (hash * 31 + char.charCodeAt(0)) | 0;
    }
  }
  return Math.abs(hash).toString(16).padStart(8, "0");
}

const DICTIONARY_NAMES: Record<string, { ru: string; uz: string; en: string }> = {
  countries: { ru: "Страны", uz: "Mamlakatlar", en: "Countries" },
  currencies: { ru: "Валюты", uz: "Valyutalar", en: "Currencies" },
  units: { ru: "Единицы измерения", uz: "Öçov birliklari", en: "Units" },
};
/** Значения справочника сейчас (те же данные, что показывает экран справочников): код → название */
function currentNames(kind: string | null | undefined): Map<string, string> {
  const rows = kind
    ? ((readCompanyMock().reference as Record<string, { code: string; name: string }[]>)[kind] ??
      [])
    : [];
  return new Map(rows.map((r) => [r.code.toUpperCase(), r.name]));
}
const DICTIONARY_COLUMNS = [
  { key: "code", name: null },
  { key: "name_ru", name: null },
  { key: "name_uz", name: null },
  { key: "name_en", name: null },
  { key: "active", name: null },
  { key: "vat_rate", name: { ru: "Ставка НДС, %", uz: "QQS stavkasi, %", en: "VAT rate, %" } },
];

function dictionaryOf(draft: Draft): ImportReview["dictionary"] {
  const kind = draft.review.header.dictionary_kind ?? null;
  return {
    kind,
    name: kind ? (DICTIONARY_NAMES[kind] ?? null) : null,
    columns: DICTIONARY_COLUMNS,
    kinds: Object.entries(DICTIONARY_NAMES).map(([key, name]) => ({ kind: key, name })),
  };
}

/** Проверка и запись справочника — одни числа (как ERP `dictionary_file.report`); ничего не пишет, пока `dry`. */
function dictionaryReport(draft: Draft): Record<string, unknown> {
  const rows: Record<string, unknown>[] = [];
  let added = 0;
  let updated = 0;
  let unchanged = 0;
  let failed = 0;
  const current = currentNames(draft.review.header.dictionary_kind);
  draft.raw.forEach((raw, index) => {
    const code = text(raw.values, "code").toUpperCase();
    const name = text(raw.values, "name_ru");
    const line = index + 2;
    const known = current.get(code);
    if (!name) {
      failed += 1;
      rows.push({
        line,
        code,
        name,
        action: "error",
        changes: [],
        errors: [{ field: "name_ru", reason: "required" }],
      });
    } else if (known === undefined) {
      added += 1;
      rows.push({
        line,
        code,
        name,
        action: "add",
        changes: [{ field: "name_ru", before: null, after: name }],
        errors: [],
      });
    } else if (known !== name) {
      updated += 1;
      rows.push({
        line,
        code,
        name,
        action: "update",
        changes: [{ field: "name_ru", before: known, after: name }],
        errors: [],
      });
    } else {
      unchanged += 1;
    }
  });
  return { kind: draft.review.header.dictionary_kind, added, updated, unchanged, failed, rows };
}

/** Как ERP: предлагаются только типы, которые спросивший может назвать (и текущий); некому — кто может. */
function typeFor(type: ImportReview["type"]): ImportReview["type"] {
  const allowed = settableTypes();
  if (allowed === null) return type;
  const options = type.options.filter((code) => code === type.code || allowed.includes(code));
  const nobody = type.code === null && !options.some((code) => code !== "dictionary");
  return {
    ...type,
    options,
    who_can: nobody ? [{ name: "Снабжение Демо", position: "Снабжение" }] : [],
  };
}

function render(draft: Draft, offset = 0, limit = PAGE): ImportReview {
  const type = draft.review.type.code;
  const all: ImportReviewRow[] = draft.raw.map((row, index) => ({
    id: row.id,
    position: index + 1,
    origin: row.origin,
    accepted: row.accepted,
    edited: row.edited,
    values: row.values,
    problems: problemsOf(type, row.values),
    match: matchOf(type, row.values),
    unit: type === "request" ? unitOf(row.values) : null,
  }));
  const rows = all.slice(offset, offset + limit);
  const open = draft.review.state === "awaiting_review";
  return {
    ...draft.review,
    type: typeFor(draft.review.type),
    rows,
    offset,
    revision: revisionOf(draft),
    counts: {
      rows: all.length,
      proposed: all.filter((r) => r.origin === "proposed" && !r.accepted).length,
      problems: all.filter((r) => r.problems.length > 0).length,
      exists: all.filter((r) => r.match?.status === "exists").length,
      similar: all.filter((r) => (r.match?.similar.length ?? 0) > 0).length,
      accepted: draft.raw.filter(accepted).length,
      units_missing:
        type === "request"
          ? draft.raw.filter((row) => accepted(row) && !unitOf(row.values)).length
          : 0,
      matched: type === "price_list" ? all.length : 0,
    },
    editable: open,
    can_apply:
      open &&
      draft.raw.some(accepted) &&
      (type === "price_list" ||
        (type === "request" &&
          // как в ERP: пока есть непринятые предложения модели, заявка закрыта
          rows.every((r) => r.origin !== "proposed" || r.accepted) &&
          targetOf(draft)?.company != null &&
          draft.raw.filter(accepted).every((row) => unitOf(row.values) != null))),
    request: type === "request" ? targetOf(draft) : null,
    dictionary: type === "dictionary" ? dictionaryOf(draft) : null,
  };
}

/** Для кого заявка: компания, которую выбрал человек (кандидат только показан), человек — выбранный или из подписи */
function targetOf(draft: Draft): RequestTarget | null {
  const header = draft.review.header;
  const party = draft.review.recognized_header["party"] as
    | {
        state?: string;
        company_id?: number;
        candidates?: { company_id: number; name: string; inn?: string; reason?: string }[];
      }
    | undefined;
  const company = CLIENTS.find((c) => c.id === header.company_id);
  const fields = (draft.review.recognized_header["fields"] ?? {}) as Record<
    string,
    { value?: string }
  >;
  const name = fields["contact_name"]?.value ?? "";
  const fromLetter = name
    ? {
        name,
        position: fields["contact_position"]?.value ?? "",
        phone: fields["contact_phone"]?.value ?? "",
        email: "",
      }
    : null;
  const summary =
    fields["summary"]?.value ?? draft.raw.map((r) => text(r.values, "name")).join("; ");
  const proposed = fields["document_due"]?.value ?? null;
  const neededBy = header.needed_by ?? null;
  const candidates = [...(party?.candidates ?? [])]
    .sort(
      (a, b) =>
        Number(b.company_id === party?.company_id && party.state === "matched") -
        Number(a.company_id === party?.company_id && party.state === "matched"),
    )
    .map((c) => ({
      company_id: c.company_id,
      name: c.name,
      inn: c.inn ?? "",
      reason: c.reason ?? "",
    }));
  const common = {
    candidates,
    units: UNIT_LIST,
    from_letter: fromLetter,
    summary,
    needed_by: neededBy,
    needed_by_proposed: proposed && proposed !== neededBy ? proposed : null,
    request_date: fields["sender_ref_date"]?.value ?? null,
    historical: false,
  };
  if (!company)
    return { company: null, contact: null, contact_hint: null, contacts: [], ...common };
  const picked = company.contacts.find((c) => c.id === header.contact_id);
  const same = fromLetter?.phone
    ? company.contacts.find(
        (c) => c.phone.replace(/\D/g, "") === fromLetter.phone.replace(/\D/g, ""),
      )
    : undefined;
  const contact: RequestContact | null = picked
    ? { ...picked, source: "chosen" }
    : same
      ? { ...same, source: "letter_match" }
      : fromLetter && (fromLetter.phone || fromLetter.email)
        ? { id: null, ...fromLetter, source: "from_letter" }
        : null;
  return {
    company: { id: company.id, name: company.name, inn: company.inn, source: "chosen" },
    contact,
    contact_hint: null,
    contacts: company.contacts,
    ...common,
  };
}

function base(
  id: string,
  number_: string,
  fileName: string,
  type: string | null,
  state: ImportReview["state"],
  header: ImportReview["header"],
  recognized: ImportReview["recognized_header"],
): ImportReview {
  return {
    import_id: id,
    number: number_,
    state,
    reason: null,
    file_name: fileName,
    type: {
      code: type,
      proposed: type,
      confirmed: state === "awaiting_review" ? null : type,
      options: ["price_list", "request"],
    },
    header,
    recognized_header: recognized,
    rows: [],
    offset: 0,
    revision: "00000000",
    counts: {
      rows: 0,
      proposed: 0,
      problems: 0,
      exists: 0,
      similar: 0,
      accepted: 0,
      units_missing: 0,
      matched: 0,
    },
    editable: false,
    can_apply: false,
    applied_at: state === "applied" ? new Date().toISOString() : null,
    request: null,
    dictionary: null,
    result: null,
  };
}

const year = new Date().getFullYear();
const num = (n: number) => `IMP-${String(year)}-${String(n).padStart(4, "0")}`;

function seed(): Map<string, Draft> {
  const row = (
    id: string,
    values: Values,
    origin: "document" | "proposed" | "manual" = "document",
    accepted = false,
  ) => ({ id, values, origin, accepted, edited: [] });
  const drafts = new Map<string, Draft>();
  drafts.set(AWAITING, {
    review: base(
      AWAITING,
      num(144),
      "КП Демо-насосы 28.11.pdf",
      "price_list",
      "awaiting_review",
      {
        supplier_company_id: null,
        valid_from: null,
        valid_until: null,
      },
      {},
    ),
    raw: [
      row(
        "r1",
        {
          [NAME]: "Задвижка клиновая DN100 PN16, сталь",
          [BRAND]: "Демо-насос",
          [MPN]: "GV-100-16",
          [QTY]: 8,
          [PRICE]: "412,00",
        },
        "proposed",
      ),
      row("r2", {
        [NAME]: "Агрегат насосный 45 м³/ч, 7,5 кВт",
        [BRAND]: "Демо-насос",
        [MPN]: "CP-45-75",
        [QTY]: 2,
        [PRICE]: "1860,00",
      }),
      row("r3", {
        [NAME]: "Комплект торцевых уплотнений 45 мм",
        [BRAND]: "Демо-уплотнение",
        [MPN]: "MG1/45",
        [QTY]: 10,
        [PRICE]: "118,00",
        [TOTAL]: "1800,00",
      }),
      row(
        "r4",
        {
          [NAME]: "Датчик давления 0–1,6 МПа, 4–20 мА",
          [BRAND]: "",
          [MPN]: "PS-16",
          [QTY]: 12,
          [PRICE]: "64,50",
        },
        "proposed",
      ),
    ],
  });
  const requestDraft = base(
    REQUEST_DONE,
    num(141),
    "Заявка кабель и муфты.docx",
    "request",
    "applied",
    { company_id: 1, contact_id: null, needed_by: "2026-12-20" },
    {
      fields: {
        sender_name: { value: "ООО «Демо-Монтаж»", origin: "document" },
        contact_name: { value: "Анвар Демов", origin: "document" },
        document_due: { value: "2026-12-20", origin: "proposed" },
        kind: { value: "request", origin: "proposed" },
        country: { value: "UZ", origin: "document" },
      },
      party: {
        state: "matched",
        company_id: 1,
        candidates: [
          { company_id: 1, name: "ООО «Демо-Монтаж»", inn: "", reason: "tax_id", score: 100 },
        ],
      },
      emails: ["snab@demo-montazh.example"],
    },
  );
  drafts.set(REQUEST_DONE, {
    review: requestDraft,
    raw: [
      row("q1", { name: "Кабель силовой 3×95", quantity: 300, unit: "м" }),
      row("q2", { name: "Муфта соединительная 70–120", quantity: 6, unit: "шт." }),
      row("q3", { name: "Лоток перфорированный 200×50", quantity: "50 (150 м)", unit: "шт." }),
    ],
  });
  const unconfirmed = base(
    UNCONFIRMED,
    num(101),
    "Письмо о переезде офиса.pdf",
    null,
    "awaiting_review",
    { supplier_company_id: null, valid_from: null, valid_until: null },
    {},
  );
  unconfirmed.reason = "type_unknown";
  unconfirmed.type.options = ["price_list", "request", "dictionary"];
  drafts.set(UNCONFIRMED, { review: unconfirmed, raw: [] });
  drafts.set(TYPE_CHOSEN, {
    review: base(
      TYPE_CHOSEN,
      num(142),
      "Тестовый файл.xlsx",
      "price_list",
      "awaiting_review",
      { supplier_company_id: null, valid_from: null, valid_until: null },
      {},
    ),
    raw: [
      row("t1", {
        [NAME]: "Комплект торцевых уплотнений 45 мм",
        [BRAND]: "Демо-уплотнение",
        [MPN]: "MG1/45",
        [QTY]: 10,
        [PRICE]: "118,00",
      }),
      row("t2", {
        [NAME]: "Агрегат насосный 45 м³/ч, 7,5 кВт",
        [BRAND]: "Демо-насос",
        [MPN]: "CP-45-75",
        [QTY]: 2,
        [PRICE]: "1860,00",
      }),
    ],
  });
  drafts.set(REQUEST_PENDING, {
    review: base(
      REQUEST_PENDING,
      num(145),
      "Заявка насосы и задвижки.docx",
      "request",
      "awaiting_review",
      {},
      {
        fields: {
          sender_name: { value: "ООО «Демо-Монтаж»", origin: "document" },
          contact_name: { value: "Анвар Демов", origin: "document" },
          contact_phone: { value: "+998 90 000 00 11", origin: "document" },
          document_due: { value: "2026-12-22", origin: "proposed" },
          kind: { value: "request", origin: "proposed" },
          country: { value: "UZ", origin: "document" },
        },
        party: {
          state: "ambiguous",
          candidates: [
            { company_id: 1, name: "ООО «Демо-Монтаж»", reason: "tax_id", score: 100 },
            { company_id: 2, name: "ООО «Демо-Монтаж Плюс»", reason: "name", score: 70 },
          ],
        },
        emails: ["snab@demo-montazh.example"],
      },
    ),
    raw: [
      row("w1", { name: "Насос консольный 45 м³/ч", quantity: 2, unit: "шт." }),
      row("w2", { name: "Задвижка клиновая DN100", quantity: 8, unit: "шт." }, "proposed"),
      row("w3", { name: "Фланец стальной DN100", quantity: 16, unit: "пар" }),
    ],
  });
  drafts.set(DICTIONARY_IMPORT, {
    review: base(
      DICTIONARY_IMPORT,
      num(100),
      "countries.xlsx",
      "dictionary",
      "awaiting_review",
      {},
      {},
    ),
    raw: [
      row("d1", { code: "UZ", name_ru: "Узбекистан", name_uz: "", name_en: "", active: "да" }),
      row("d2", { code: "KZ", name_ru: "Казахстан (РК)", name_uz: "", name_en: "", active: "" }),
      row("d3", { code: "KG", name_ru: "Киргизия", name_uz: "", name_en: "", active: "да" }),
    ],
  });
  drafts.set(PRICE_DONE, {
    review: base(
      PRICE_DONE,
      num(131),
      "КП Демо-насосы 14.11.pdf",
      "price_list",
      "applied",
      {
        supplier_company_id: 5,
        supplier_name: "Werk Nordlicht",
        valid_from: null,
        valid_until: "2026-12-31",
      },
      {
        party: {
          state: "matched",
          company_id: 5,
          candidates: [
            {
              company_id: 5,
              name: "Werk Nordlicht GmbH",
              reason: "registration_number",
              score: 100,
            },
          ],
        },
      },
    ),
    raw: [
      row("p1", {
        [NAME]: "Задвижка клиновая DN100 PN16, сталь",
        [BRAND]: "Демо-насос",
        [MPN]: "GV-100-16",
        [QTY]: 8,
        [PRICE]: "412,00",
      }),
    ],
  });
  drafts.set(BIG_PRICE, {
    review: base(
      BIG_PRICE,
      num(150),
      "Прайс Демо-поставщик 1000.xlsx",
      "price_list",
      "awaiting_review",
      {
        supplier_company_id: 5,
        supplier_name: "Werk Nordlicht",
        valid_from: null,
        valid_until: null,
      },
      {},
    ),
    // 1000 строк: каждая 40-я без цены, каждая 55-я — «договорная», каждая 90-я повторяет предыдущую
    raw: Array.from({ length: 1000 }, (_, index) => {
      const n = index + 1;
      const repeat = n % 90 === 0;
      return row(`b${String(n)}`, {
        [NAME]: `Деталь крепёжная тип ${String(repeat ? n - 1 : n)}`,
        [BRAND]: "Демо-бренд",
        [MPN]: `DB-${String(repeat ? n - 1 : n)}`,
        [QTY]: 1 + (n % 7),
        [PRICE]: n % 40 === 0 ? "" : n % 55 === 0 ? "договорная" : `${String(100 + n)},00`,
      });
    }),
  });
  return drafts;
}

let drafts = seed();

/** Загруженный в окне файл справочника (csv, как шаблон): черновик ждёт проверки с его строками. */
setDictionaryUploadHook((item, content) => {
  const lines = content
    .replace(/^\uFEFF/, "")
    .split(/\r?\n/)
    .filter((line) => line.trim())
    .map((line) => line.split(";").map((cell) => cell.trim()));
  const header = (lines[0] ?? []).map((h) => h.toLowerCase());
  const raw = lines.slice(1).map((cells, index) => ({
    id: `u${String(index + 1)}`,
    values: Object.fromEntries(header.map((key, i) => [key, cells[i] ?? ""])),
    origin: "document" as const,
    accepted: false,
    edited: [],
  }));
  drafts.set(item.id, {
    review: base(item.id, item.number, item.fileName, "dictionary", "awaiting_review", {}, {}),
    raw,
  });
});

export function resetImportReviewMock(): void {
  jobs.clear();
  jobSeq = 0;
  jobDelay = 0;
  jobRestarted = false;
  drafts = seed();
}

const failure = (
  status: number,
  code: string,
  message: string,
  details?: Record<string, unknown>,
) =>
  HttpResponse.json({ code, message, source: "erp", ...(details ? { details } : {}) }, { status });

function open(id: string): Draft | Response {
  if (!readSession()) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
  if (id === NO_ACCESS) return failure(403, "FORBIDDEN", "Нет доступа.");
  const draft = drafts.get(id);
  return (
    draft ??
    failure(404, "NOT_FOUND", "Импорт не найден.", {
      backend_status: 404,
      reason: "import_not_found",
    })
  );
}
function editable(id: string): Draft | Response {
  const found = open(id);
  if (found instanceof Response) return found;
  if (found.review.state !== "awaiting_review") {
    return failure(409, "CONFLICT", "Импорт закрыт.", { reason: "import_closed" });
  }
  return found;
}
function applyRequest(draft: Draft): Response {
  const target = targetOf(draft);
  if (!target?.company) {
    return failure(422, "VALIDATION", "Выберите компанию.", { reason: "counterparty_required" });
  }
  if (draft.raw.some((row) => !accepted(row))) {
    return failure(422, "VALIDATION", "Примите предложенные строки.", {
      reason: "proposals_unaccepted",
    });
  }
  if (draft.raw.filter(accepted).some((row) => unitOf(row.values) == null)) {
    return failure(422, "VALIDATION", "Нужна единица.", { reason: "unit_required" });
  }
  const lines = draft.raw.filter(accepted);
  if (lines.length === 0) return failure(422, "VALIDATION", "Нет строк.", { reason: "no_rows" });
  const number_ = `ZV-${String(year)}-${String(100 + lines.length)}`;
  const result = {
    created: lines.length,
    request: { id: 7, number: number_ },
    company_id: target.company.id,
    contact_id: target.contact?.id ?? null,
    contact_created: target.contact?.source === "from_letter",
  };
  draft.review = {
    ...draft.review,
    state: "applied",
    applied_at: new Date().toISOString(),
    result,
  };
  applyReviewedImport(
    draft.review.import_id,
    lines.map((row, index) => ({
      domain: "erp",
      record_type: "request_line",
      record_id: String(500 + index),
      count: 1,
      label: String(row.values["name"] ?? ""),
      parent_ref: number_,
    })),
  );
  return HttpResponse.json({ state: "applied", result });
}
const rowOf = (draft: Draft, id: string) => draft.raw.find((r) => r.id === id);
const bodyOf = async (request: Request): Promise<Values> =>
  ((await request.json()) as { values: Values }).values;

const jobs = new Map<string, { kind: "check" | "apply"; importId: string; polls: number }>();
let jobSeq = 0;
let jobDelay = 0;
let jobRestarted = false;

/** Пока работа «идёт», она потерялась и запущена снова один раз: ответ несёт `restarted` («Продолжаю…»). */
export function restartImportJobs(on: boolean): void {
  jobRestarted = on;
}

/** Сколько опросов работа остаётся «идёт» (для проверки состояния «идёт запись»); по умолчанию — итог сразу. */
export function delayImportJobs(polls: number): void {
  jobDelay = polls;
}

function jobIdFor(kind: "check" | "apply", importId: string): string {
  jobSeq += 1;
  return kind === "apply"
    ? `import-apply-${importId}`
    : `import-check-${importId}-${String(jobSeq).padStart(8, "0")}`;
}

type JobDone =
  | { error: string }
  | { checked: { report: Record<string, unknown>; rows: unknown[] } }
  | { applied: { state: "applied"; result: Record<string, unknown> } };

/** Разбор принятых строк, общий для «Проверить» и «Создать»: один путь — одни числа (как ERP). */
function analyze(draft: Draft, dryRun: boolean) {
  const taken = draft.raw.filter(accepted);
  // ошибка — цена не число или не больше нуля (строка пропускается), замечание — повтор строки и нет цены
  const seen = new Map<string, number>();
  const notes = taken.flatMap((row) => {
    const raw = text(row.values, PRICE);
    const price = number(raw);
    const key = `${text(row.values, BRAND)}|${text(row.values, MPN)}`.toLowerCase();
    const first = seen.get(key);
    const errors =
      raw !== "" && (price === null || price <= 0)
        ? [price === null ? `PRICE_NOT_A_NUMBER:${raw}` : "PRICE_NOT_POSITIVE"]
        : [];
    if (errors.length === 0) seen.set(key, first ?? draft.raw.indexOf(row) + 1);
    const warnings = [
      ...(errors.length === 0 && first !== undefined ? [`DUPLICATE_ROW:${String(first)}`] : []),
      ...(errors.length === 0 && raw === "" ? ["NO_PRICE"] : []),
      // цена из колонки с незнакомым названием — как ERP, строка просит проверить (CATALOG-INTL-1)
      ...(errors.length === 0 && raw !== "" && row.values[PRICE_FROM]
        ? [`PRICE_COLUMN_GUESSED:${text(row.values, PRICE_FROM)}`]
        : []),
    ];
    return errors.length + warnings.length > 0 ? [{ row_id: row.id, row, errors, warnings }] : [];
  });
  const bad = notes.filter((note) => note.errors.length > 0).length;
  const merged = notes.filter((note) =>
    note.warnings.some((w) => w.startsWith("DUPLICATE_ROW")),
  ).length;
  const noPrice = notes.filter((note) => note.warnings.includes("NO_PRICE")).length;
  const base = priceReport(taken.length, bad, dryRun);
  const report = {
    ...base,
    created: base.created - merged,
    updated: merged,
    offers_created: base.offers_created - merged - noPrice,
    offers_updated: merged,
    warning_count: notes.reduce((sum, note) => sum + note.warnings.length, 0),
  };
  return { taken, notes, report };
}

function dictionaryJob(draft: Draft, kind: "check" | "apply"): JobDone {
  if (!draft.review.header.dictionary_kind) return { error: "dictionary_kind_required" };
  const report = dictionaryReport(draft);
  if (kind === "check") return { checked: { report, rows: [] } };
  if (draft.review.state === "applied" && draft.review.result) {
    return { applied: { state: "applied", result: draft.review.result } };
  }
  if (report["failed"] !== 0) return { error: "dictionary_errors" };
  draft.review = {
    ...draft.review,
    state: "applied",
    applied_at: new Date().toISOString(),
    result: report,
  };
  writeDictionaryRows(
    String(draft.review.header.dictionary_kind),
    draft.raw
      .map((raw) => ({
        code: text(raw.values, "code").toUpperCase(),
        name: text(raw.values, "name_ru"),
      }))
      .filter((row) => row.code && row.name),
  );
  applyReviewedImport(draft.review.import_id, []);
  return { applied: { state: "applied", result: report } };
}

/** «Проверить» до записи: те же числа, что у записи, но ничего не создаётся (зеркало ERP `check`). */
function checkJob(draft: Draft): JobDone {
  if (!draft.review.header.supplier_company_id) return { error: "SUPPLIER_REQUIRED" };
  if (draft.raw.filter(accepted).length === 0) return { error: "no_rows" };
  const { notes, report } = analyze(draft, true);
  return {
    checked: {
      report,
      rows: notes.map(({ row_id, errors, warnings }) => ({ row_id, errors, warnings })),
    },
  };
}

/** «Создать»: повтор после применения отдаёт прежний итог, а не вторые карточки. */
function applyJob(draft: Draft): JobDone {
  if (draft.review.state === "applied" && draft.review.result) {
    return { applied: { state: "applied", result: draft.review.result } };
  }
  if (!draft.review.header.supplier_company_id) return { error: "SUPPLIER_REQUIRED" };
  if (draft.raw.filter(accepted).length === 0) return { error: "no_rows" };
  const { taken, notes, report } = analyze(draft, false);
  const errors = notes
    .filter((note) => note.errors.length > 0)
    .map((note) => ({ row: draft.raw.indexOf(note.row) + 1, message: note.errors[0] }));
  const result = { ...report, errors };
  draft.review = {
    ...draft.review,
    state: "applied",
    applied_at: new Date().toISOString(),
    result,
  };
  applyReviewedImport(
    draft.review.import_id,
    taken.map((row, index) => ({
      domain: "erp",
      record_type: "catalog_item",
      record_id: String(900 + index),
      count: 1,
      label: String(row.values[NAME] ?? ""),
    })),
  );
  return { applied: { state: "applied", result } };
}

export const erpImportReviewHandlers = [
  http.get("*/erp/imports/:id/review", ({ params, request }) => {
    if (clerkReviewer()) {
      return HttpResponse.json(
        { code: "FORBIDDEN", message: "x", source: "erp", details: {} },
        { status: 403 },
      );
    }
    const draft = open(String(params["id"]));
    if (draft instanceof Response) return draft;
    const query = new URL(request.url).searchParams;
    return HttpResponse.json(
      render(draft, Number(query.get("offset") ?? 0), Number(query.get("limit") ?? PAGE)),
    );
  }),

  http.post("*/erp/imports/:id/rows", async ({ params, request }) => {
    const draft = editable(String(params["id"]));
    if (draft instanceof Response) return draft;
    const values = await bodyOf(request);
    const id = `n${String(draft.raw.length + 1)}${String(Date.now() % 1000)}`;
    draft.raw.push({ id, values, origin: "manual", accepted: false, edited: [] });
    return HttpResponse.json(
      render(draft).rows.find((r) => r.id === id),
      { status: 201 },
    );
  }),

  http.patch("*/erp/imports/:id/rows/:row", async ({ params, request }) => {
    const draft = editable(String(params["id"]));
    if (draft instanceof Response) return draft;
    const row = rowOf(draft, String(params["row"]));
    if (!row) return failure(404, "NOT_FOUND", "Строка не найдена.");
    const values = await bodyOf(request);
    row.values = { ...row.values, ...values };
    row.edited = [...new Set([...row.edited, ...Object.keys(values)])];
    if (row.origin === "proposed") row.accepted = true; // правка человеком — принятое предложение
    return HttpResponse.json(render(draft).rows.find((r) => r.id === row.id));
  }),

  http.delete("*/erp/imports/:id/rows/:row", ({ params }) => {
    const draft = editable(String(params["id"]));
    if (draft instanceof Response) return draft;
    draft.raw = draft.raw.filter((r) => r.id !== params["row"]);
    return new HttpResponse(null, { status: 204 });
  }),

  http.get("*/erp/imports/:id/rows/:row/compare", ({ params, request }) => {
    const draft = open(String(params["id"]));
    if (draft instanceof Response) return draft;
    const row = rowOf(draft, String(params["row"]));
    const card = CATALOG.find(
      (c) => c.id === Number(new URL(request.url).searchParams.get("product_id")),
    );
    if (!row || !card)
      return failure(404, "NOT_FOUND", "Не найдено.", { reason: "product_not_found" });
    const mine: Record<string, string> = {
      name: text(row.values, NAME),
      brand: text(row.values, BRAND),
      mpn: text(row.values, MPN),
      gost: "",
      description: "",
      hs_code: "",
    };
    const theirs: Record<string, string> = {
      name: card.name,
      brand: card.brand,
      mpn: card.mpn,
      gost: card.gost,
      description: card.description,
      hs_code: card.hs,
    };
    return HttpResponse.json({
      product: ref(card),
      fields: Object.keys(theirs).map((field) => ({
        field,
        row: mine[field] ?? "",
        card: theirs[field] ?? "",
        differs: (mine[field] ?? "").toLowerCase() !== (theirs[field] ?? "").toLowerCase(),
      })),
    });
  }),

  http.post("*/erp/imports/:id/accept", async ({ params, request }) => {
    const draft = editable(String(params["id"]));
    if (draft instanceof Response) return draft;
    const body = (await request.json().catch(() => ({}))) as { row_ids?: string[] | null };
    for (const row of draft.raw) {
      if (row.origin === "proposed" && (!body.row_ids || body.row_ids.includes(row.id))) {
        row.accepted = true;
      }
    }
    return HttpResponse.json({ accepted: draft.raw.filter((r) => r.accepted).length });
  }),

  http.put("*/erp/imports/:id/type", async ({ params, request }) => {
    const draft = editable(String(params["id"]));
    if (draft instanceof Response) return draft;
    const body = (await request.json()) as { type_code: string };
    const allowed = settableTypes();
    if (allowed !== null && !allowed.includes(body.type_code)) {
      return failure(403, "FORBIDDEN", "Нет доступа.");
    }
    draft.review = {
      ...draft.review,
      reason: null,
      type: { ...draft.review.type, code: body.type_code, confirmed: body.type_code },
    };
    return HttpResponse.json(render(draft));
  }),

  // «Не прочитан» → пустая таблица выбранного типа; повтор по открытому окну ничего не меняет
  http.post("*/erp/imports/:id/manual", async ({ params, request }) => {
    if (!readSession()) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
    const id = String(params["id"]);
    const body = (await request.json()) as { type_code: string };
    let draft = drafts.get(id);
    if (!draft) {
      draft = {
        review: base(
          id,
          num(140),
          "Спецификация насосной станции.pdf",
          body.type_code,
          "awaiting_review",
          {
            supplier_company_id: null,
            valid_from: null,
            valid_until: null,
          },
          {},
        ),
        raw: [],
      };
      drafts.set(id, draft);
    }
    if (draft.review.state !== "awaiting_review") {
      return failure(409, "CONFLICT", "Импорт завершён или отменён.", { reason: "import_closed" });
    }
    reopenImportForReview(id, body.type_code);
    return HttpResponse.json(render(draft));
  }),

  http.put("*/erp/imports/:id/header", async ({ params, request }) => {
    const draft = editable(String(params["id"]));
    if (draft instanceof Response) return draft;
    const body = (await request.json()) as ImportReview["header"];
    if (draft.review.type.code === "request") {
      // ключи, которых нет в теле, остаются прежними (срок принимается отдельно от выбора компании)
      if ("company_id" in body) {
        const owner = CLIENTS.find((c) => c.id === body.company_id);
        if (body.contact_id != null && !owner?.contacts.some((c) => c.id === body.contact_id)) {
          return failure(404, "NOT_FOUND", "Нет такого человека.", {
            reason: "contact_not_found",
          });
        }
      }
      draft.review = { ...draft.review, header: { ...draft.review.header, ...body } };
      return HttpResponse.json(render(draft));
    }
    if (draft.review.type.code === "dictionary") {
      const kind = body.dictionary_kind ?? "";
      if (!(kind in DICTIONARY_NAMES)) {
        return failure(422, "VALIDATION", "Такого справочника нет.", {
          reason: "dictionary_kind_invalid",
        });
      }
      draft.review = { ...draft.review, header: { dictionary_kind: kind } };
      return HttpResponse.json(render(draft));
    }
    draft.review = { ...draft.review, header: body };
    return HttpResponse.json(render(draft));
  }),

  // Проверка и создание прайса идут фоном (ERP `ai/imports/{id}/jobs`): ответ сразу, первый опрос — «идёт», второй — итог.
  http.post("*/erp/imports/:id/jobs", async ({ params, request }) => {
    const draft = editable(String(params["id"]));
    if (draft instanceof Response) return draft;
    const { kind } = (await request.json()) as { kind: "check" | "apply" };
    if (draft.review.type.code !== "price_list" && draft.review.type.code !== "dictionary") {
      return failure(422, "VALIDATION", "Для этого типа недоступно.", {
        reason: kind === "check" ? "check_not_supported" : "apply_not_supported",
      });
    }
    // одно применение на импорт: повтор, пока идёт, возвращает ту же работу
    const id = String(params["id"]);
    const existing = kind === "apply" ? jobs.get(`import-apply-${id}`) : undefined;
    const jobId = existing ? `import-apply-${id}` : jobIdFor(kind, id);
    if (!existing) jobs.set(jobId, { kind, importId: id, polls: 0 });
    return HttpResponse.json(
      { job_id: jobId, kind, joined: existing !== undefined && existing.polls <= jobDelay },
      { status: 202 },
    );
  }),

  http.get("*/erp/imports/:id/jobs/:job", ({ params }) => {
    const job = jobs.get(String(params["job"]));
    if (!job) return failure(403, "FORBIDDEN", "Нет доступа.");
    job.polls += 1;
    if (job.polls <= jobDelay) {
      const total = drafts.get(job.importId)?.raw.length ?? 0;
      return HttpResponse.json({
        state: "running",
        kind: null,
        checked: null,
        applied: null,
        error: null,
        done: Math.min(total, Math.round((total * job.polls) / (jobDelay + 1))),
        total,
        restarted: jobRestarted,
      });
    }
    const draft = editable(job.importId);
    if (draft instanceof Response) return draft;
    const done =
      draft.review.type.code === "dictionary"
        ? dictionaryJob(draft, job.kind)
        : job.kind === "check"
          ? checkJob(draft)
          : applyJob(draft);
    return HttpResponse.json({
      state: "error" in done ? "failed" : "done",
      kind: job.kind,
      checked: "checked" in done ? done.checked : null,
      applied: "applied" in done ? done.applied : null,
      error: "error" in done ? done.error : null,
    });
  }),

  http.post("*/erp/imports/:id/apply", ({ params }) => {
    const draft = editable(String(params["id"]));
    if (draft instanceof Response) return draft;
    if (draft.review.type.code === "request") return applyRequest(draft);
    if (draft.review.type.code !== "price_list") {
      return failure(409, "CONFLICT", "Применение недоступно.", { reason: "apply_not_supported" });
    }
    if (!draft.review.header.supplier_company_id) {
      return failure(422, "VALIDATION", "Выберите поставщика.", { reason: "SUPPLIER_REQUIRED" });
    }
    const taken = draft.raw.filter(accepted);
    if (taken.length === 0) return failure(422, "VALIDATION", "Нет строк.", { reason: "no_rows" });
    // как ERP: строка с ценой не больше нуля пропускается, причина — в `errors` (номер строки и код)
    const errors = taken.flatMap((row, index) => {
      const price = number(text(row.values, PRICE));
      return price !== null && price > 0
        ? []
        : [
            {
              row: index + 1,
              message: price === null ? "PRICE_NOT_A_NUMBER" : "PRICE_NOT_POSITIVE",
            },
          ];
    });
    const result = {
      ...priceReport(taken.length, errors.length, false),
      errors,
    };
    draft.review = {
      ...draft.review,
      state: "applied",
      applied_at: new Date().toISOString(),
      result,
    };
    applyReviewedImport(
      draft.review.import_id,
      draft.raw.filter(accepted).map((row, index) => ({
        domain: "erp",
        record_type: "catalog_item",
        record_id: String(900 + index),
        count: 1,
        label: String(row.values[NAME] ?? ""),
      })),
    );
    return HttpResponse.json({ state: "applied", result });
  }),

  http.post("*/erp/imports/:id/cancel-created", ({ params }) => {
    const draft = open(String(params["id"]));
    if (draft instanceof Response) return draft;
    if (draft.review.state === "applied" && draft.review.type.code === "request") {
      return failure(409, "CONFLICT", "Заявку отменой не убрать.", {
        reason: "cancel_not_supported",
      });
    }
    if (draft.review.state === "applied" && draft.review.import_id === PRICE_DONE) {
      return failure(409, "CONFLICT", "Созданное уже используется.", {
        reason: "import_in_use",
        used: [{ kind: "published_card", product_id: 73, count: 1 }],
      });
    }
    draft.review = { ...draft.review, state: "cancelled" };
    cancelReviewedImport(draft.review.import_id);
    return HttpResponse.json(render(draft));
  }),

  http.get("*/erp/catalog/items/:id/provenance", ({ params }) => {
    if (!readSession()) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
    const entry = (
      how: string,
      value: unknown,
      previous: unknown,
      origin: Record<string, unknown>,
      approved: string | null,
      at: string,
    ) => {
      const employee = origin["kind"] !== "before_provenance";
      return {
        value,
        previous_value: previous,
        how,
        origin,
        // как отвечает ERP: у сотрудника-автора имя приходит в `author.name`, а без отметки об утверждении «кто утвердил» — он же
        author: employee
          ? { kind: "employee", ref: "30", name: "Анна Каримова" }
          : { kind: "system_rule", ref: null, name: null },
        approved_by: approved ?? (employee ? "Анна Каримова" : null),
        approved_at: approved ? at : null,
        at,
      };
    };
    const fromImport = { kind: "import", ref: { import_id: PRICE_DONE } };
    const body: CardProvenance = {
      record: { type: "catalog.product", id: Number(params["id"]) },
      beginning: {
        kind: "import",
        ref: { import_id: PRICE_DONE },
        author: { kind: "employee", ref: "30", name: "Анна Каримова" },
        created_at: "2026-11-14T15:40:00Z",
      },
      fields: [
        {
          field: "name",
          current: entry(
            "suggested_accepted",
            "Кабель силовой ВВГнг 3×2,5",
            null,
            fromImport,
            "Анна Каримова",
            "2026-11-14T15:40:00Z",
          ),
          history: [],
        },
        {
          field: "uom",
          current: entry("document", "шт", null, fromImport, null, "2026-11-14T15:40:00Z"),
          history: [],
        },
        {
          field: "brand",
          current: entry("document", "Демо-Кабель", null, fromImport, null, "2026-11-14T15:40:00Z"),
          history: [],
        },
        {
          field: "base_price",
          current: entry(
            "document",
            "412,00",
            null,
            fromImport,
            "Анна Каримова",
            "2026-11-14T15:40:00Z",
          ),
          history: [],
        },
        {
          field: "source",
          current: entry("document", "price_list", null, fromImport, null, "2026-11-14T15:40:00Z"),
          history: [],
        },
        {
          field: "is_active",
          current: entry("document", true, null, fromImport, null, "2026-11-14T15:40:00Z"),
          history: [],
        },
        {
          field: "manufacturer_part_number",
          current: entry("document", "ВВГ-3-2.5", null, fromImport, null, "2026-11-14T15:40:00Z"),
          history: [],
        },
        {
          field: "description",
          current: entry(
            "manual",
            "Кабель медный с ПВХ-изоляцией, негорючий",
            null,
            { kind: "manual", ref: {} },
            "Анна Каримова",
            "2026-11-20T09:10:00Z",
          ),
          history: [],
        },
        {
          field: "supplier_sku",
          current: entry("document", "WK-2150", null, fromImport, null, "2026-11-14T15:40:00Z"),
          history: [],
        },
        {
          // значение без происхождения: только «Заведено до учёта происхождения», без способа ввода
          field: "hs_code",
          current: entry(
            "before_provenance",
            "854449",
            null,
            { kind: "before_provenance", ref: {} },
            null,
            "2026-11-01T00:00:00Z",
          ),
          history: [],
        },
      ],
      prices: null,
    };
    return HttpResponse.json(body);
  }),
];
