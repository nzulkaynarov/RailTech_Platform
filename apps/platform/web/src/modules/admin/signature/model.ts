/** Подпись письма как настройка (SIG-2): ключ `mail_signature` настроек CRM — строки двух наборов и правило «кому какой набор». */

export const SIG_SETS = ["company", "direct"] as const;
export type SigSet = (typeof SIG_SETS)[number];

/** Строки набора в порядке экрана; как в CRM (`domain/signature_sets.py`). */
export const ROWS = [
  "name",
  "position",
  "company",
  "company_phone",
  "staff_phone",
  "company_email",
  "staff_email",
  "site",
  "country",
  "cabinet",
] as const;
export type Row = (typeof ROWS)[number];

/** Личные контакты сотрудника: в «Лицо компании» их нет (сервер отвечает 422). */
export const PERSONAL_ROWS: readonly Row[] = ["staff_phone", "staff_email"];

export const CASES = ["lead_plain", "lead_active", "document", "inbound_known", "other"] as const;
export type Case = (typeof CASES)[number];
/** Случаи, которые можно собрать в строки правила; `other` — последняя строка, её удалить нельзя. */
export type NamedCase = Exclude<Case, "other">;
export const NAMED_CASES: readonly NamedCase[] = CASES.filter((c): c is NamedCase => c !== "other");

/** Начальная раскладка правила на экране: «письмо с документом» стоит рядом с «клиентом с заявкой» (макет). */
const LAYOUT: readonly (readonly NamedCase[])[] = [
  ["lead_plain"],
  ["lead_active", "document"],
  ["inbound_known"],
];

export interface RuleRow {
  id: number;
  cases: NamedCase[];
  set: SigSet;
}

export interface SignatureValues {
  company_rows: Row[];
  direct_rows: Row[];
  rules: Record<Case, SigSet>;
}

export interface Draft {
  company: Row[];
  direct: Row[];
  rows: RuleRow[];
  other: SigSet;
}

export const DEFAULT_VALUES: SignatureValues = {
  company_rows: [
    "name",
    "position",
    "company",
    "company_phone",
    "company_email",
    "site",
    "country",
  ],
  direct_rows: [
    "name",
    "position",
    "company",
    "staff_phone",
    "staff_email",
    "site",
    "country",
    "cabinet",
  ],
  rules: {
    lead_plain: "company",
    lead_active: "direct",
    document: "direct",
    inbound_known: "direct",
    other: "company",
  },
};

const isRow = (x: unknown): x is Row => ROWS.some((r) => r === x);
const isSet = (x: unknown): x is SigSet => SIG_SETS.some((s) => s === x);

/** Значения раздела из ответа CRM; чего нет — по умолчанию. */
export function readValues(raw: unknown): SignatureValues {
  const src = (typeof raw === "object" && raw !== null ? raw : {}) as Record<string, unknown>;
  const rows = (key: "company_rows" | "direct_rows"): Row[] => {
    const v = src[key];
    return Array.isArray(v) ? v.filter(isRow) : [...DEFAULT_VALUES[key]];
  };
  const rawRules = (
    typeof src["rules"] === "object" && src["rules"] !== null ? src["rules"] : {}
  ) as Record<string, unknown>;
  const rules = { ...DEFAULT_VALUES.rules };
  for (const c of CASES) {
    const v = rawRules[c];
    if (isSet(v)) rules[c] = v;
  }
  return { company_rows: rows("company_rows"), direct_rows: rows("direct_rows"), rules };
}

export function toDraft(values: SignatureValues): Draft {
  const rows: RuleRow[] = [];
  let id = 1;
  for (const group of LAYOUT) {
    const bySet = new Map<SigSet, NamedCase[]>();
    for (const c of group) {
      const set = values.rules[c];
      bySet.set(set, [...(bySet.get(set) ?? []), c]);
    }
    for (const [set, cases] of bySet) rows.push({ id: id++, cases, set });
  }
  return {
    company: values.company_rows,
    direct: values.direct_rows,
    rows,
    other: values.rules.other,
  };
}

/** Что уходит на сервер: случаи, не названные ни в одной строке, получают набор строки «Остальные письма». */
export function toValues(draft: Draft): SignatureValues {
  const rules: Record<Case, SigSet> = {
    lead_plain: draft.other,
    lead_active: draft.other,
    document: draft.other,
    inbound_known: draft.other,
    other: draft.other,
  };
  for (const row of draft.rows) for (const c of row.cases) rules[c] = row.set;
  const order = (rows: Row[]) => ROWS.filter((r) => rows.includes(r));
  return { company_rows: order(draft.company), direct_rows: order(draft.direct), rules };
}

export function sameValues(a: SignatureValues, b: SignatureValues): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

export type PreviewLang = "ru" | "uz" | "en";

export interface Sample {
  name: string;
  position: string;
  company: string;
  companyPhone: string;
  staffPhone: string;
  companyEmail: string;
  staffEmail: string;
  site: string;
  country: string;
  cabinet: string;
}

export interface PreviewCell {
  label: string;
  value: string;
  link: boolean;
}
export interface Preview {
  name: string;
  title: string[];
  lines: PreviewCell[][];
}

const LABELS: Record<PreviewLang, Record<"phone" | "email" | "site" | "cabinet", string>> = {
  ru: { phone: "T", email: "E", site: "W", cabinet: "Кабинет клиента" },
  uz: { phone: "T", email: "E", site: "W", cabinet: "Mijoz kabineti" },
  en: { phone: "T", email: "E", site: "W", cabinet: "Client portal" },
};

/** Подпись набора — те же строки и склейка, что у сборщика в CRM (`domain/mail_signature.py`). */
export function buildPreview(rows: readonly Row[], lang: PreviewLang, s: Sample): Preview {
  const on = new Set<Row>(rows);
  const lab = LABELS[lang];
  const cells: Partial<Record<Row, PreviewCell>> = {
    company_phone: { label: lab.phone, value: s.companyPhone, link: false },
    staff_phone: { label: lab.phone, value: s.staffPhone || s.companyPhone, link: false },
    company_email: { label: lab.email, value: s.companyEmail, link: true },
    staff_email: { label: lab.email, value: s.staffEmail, link: true },
    site: { label: lab.site, value: s.site, link: true },
    country: { label: "", value: s.country, link: false },
    cabinet: { label: lab.cabinet, value: s.cabinet, link: true },
  };
  const layout: Row[][] = [
    ["company_phone", "staff_phone", "company_email", "staff_email"],
    ["site", "country"],
    ["cabinet"],
  ];
  const lines: PreviewCell[][] = [];
  for (const line of layout) {
    const seen = new Set<string>();
    const cols: PreviewCell[] = [];
    for (const row of line) {
      const cell = cells[row];
      if (!on.has(row) || !cell || !cell.value) continue;
      const key = `${cell.label}|${cell.value}`;
      if (seen.has(key)) continue;
      seen.add(key);
      cols.push(cell);
    }
    if (cols.length > 0) lines.push(cols);
  }
  const title = [on.has("position") ? s.position : "", on.has("company") ? s.company : ""].filter(
    (x) => x !== "",
  );
  return { name: on.has("name") ? s.name : "", title, lines };
}
