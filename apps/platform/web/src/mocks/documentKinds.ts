import type {
  CatalogDocumentKind,
  Dictionary,
  DictionaryItem,
} from "../shared/api/generated/model";
import { DOC_KINDS } from "./fixtures/erpCatalog";

/**
 * Виды документов товара (CATALOG-CARD-STD): справочник ERP на общем ресурсе `/dictionaries/document-kinds`
 * и тот же список в «Справочниках для форм» (`/erp/catalog/lookups`). Одно состояние в `localStorage`: вид, который
 * добавили или скрыли на экране «Справочники», сразу виден (или не виден) в форме загрузки документа. Названия вымышленные.
 */
const KEY = "rt-pf-mock-document-kinds";
export const DOCUMENT_KINDS = "document-kinds";

export interface KindRow {
  code: string;
  name: { ru: string; uz: string; en: string };
  has_validity: boolean;
  client_visible_default: boolean;
  active: boolean;
  position: number;
}

const TRANSLATED: Record<string, { uz: string; en: string }> = {
  certificate: { uz: "Muvofiqlik sertifikati", en: "Certificate of conformity" },
  passport: { uz: "Mahsulot pasporti", en: "Product passport" },
  manual: { uz: "Qo‘llanma", en: "Manual" },
};

const SEED: readonly KindRow[] = DOC_KINDS.map((kind, index) => ({
  code: kind.code,
  name: { ru: kind.name, uz: TRANSLATED[kind.code]?.uz ?? "", en: TRANSLATED[kind.code]?.en ?? "" },
  has_validity: kind.has_validity,
  client_visible_default: kind.client_visible_default,
  active: true,
  position: (index + 1) * 10,
}));

let memory: KindRow[] | null = null;

export function readKinds(): KindRow[] {
  try {
    const raw = window.localStorage.getItem(KEY);
    return raw
      ? (JSON.parse(raw) as KindRow[])
      : SEED.map((row) => ({ ...row, name: { ...row.name } }));
  } catch {
    memory ??= SEED.map((row) => ({ ...row, name: { ...row.name } }));
    return memory;
  }
}

export function writeKinds(rows: KindRow[]): void {
  memory = rows;
  try {
    window.localStorage.setItem(KEY, JSON.stringify(rows));
  } catch {
    // Остаётся копия в памяти.
  }
}

/** Действующие виды для формы загрузки: скрытый вид в списке нет, у старых документов он остаётся. */
export function activeKindRefs(): CatalogDocumentKind[] {
  return [...readKinds()]
    .filter((row) => row.active)
    .sort((a, b) => a.position - b.position)
    .map((row) => ({
      code: row.code,
      name: row.name.ru,
      names: row.name,
      has_validity: row.has_validity,
      client_visible_default: row.client_visible_default,
    }));
}

/** Название вида по коду — и у скрытого вида (старые документы его показывают). */
export function kindTitle(code: string): string {
  return readKinds().find((row) => row.code === code)?.name.ru ?? code;
}

const names = (ru: string, uz: string, en: string) => ({ ru, uz, en });
const flag = (key: string, ru: string, uz: string, en: string) => ({
  key,
  type: "boolean" as const,
  name: names(ru, uz, en),
  required: false,
});

export const DOCUMENT_KINDS_DICTIONARY: Dictionary = {
  kind: DOCUMENT_KINDS,
  owner: "erp",
  area: "calc",
  codes: "given",
  closed: false,
  name: names("Виды документов товара", "Mahsulot hujjatlari turlari", "Product document kinds"),
  attrs: [
    flag("has_validity", "Имеет срок действия", "Amal qilish muddati bor", "Has validity period"),
    flag(
      "client_visible_default",
      "По умолчанию видно клиенту",
      "Standart böyiça mijozga körinadi",
      "Visible to client by default",
    ),
  ],
};

export const presentKind = (row: KindRow): DictionaryItem => ({
  code: row.code,
  name: row.name,
  attrs: { has_validity: row.has_validity, client_visible_default: row.client_visible_default },
  active: row.active,
  position: row.position,
  used: null,
  source: null,
});

/** Начальные виды для теста и стенда: сид миграции ERP. */
export function resetDocumentKinds(): void {
  memory = null;
  try {
    window.localStorage.removeItem(KEY);
  } catch {
    // Нет хранилища — нечего сбрасывать.
  }
}
