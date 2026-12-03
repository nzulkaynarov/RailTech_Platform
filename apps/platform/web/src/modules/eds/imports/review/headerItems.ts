import type { TFunction } from "i18next";

type HeaderField = { value?: unknown; origin?: unknown };
type Candidate = { company_id?: number; name?: string; reason?: string };

const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/;
const asText = (value: unknown): string =>
  typeof value === "string" || typeof value === "number" ? String(value) : "";
const asList = (value: unknown): string[] =>
  Array.isArray(value) ? value.map(asText).filter((item) => item !== "") : [];

/** Что показать из шапки, прочитанной разбором: поле, значение и пояснение (предложено, как нашли контрагента) */
export interface HeaderItem {
  key: string;
  label: string;
  value: string;
  note?: string;
  proposed?: boolean;
  /** Кандидаты контрагента: у каждого своя причина совпадения; выбрать из них в API нельзя, только показать */
  candidates?: { name: string; reason: string }[];
}

/**
 * Прочитанная шапка письма или заявки → строки блока. Шапка общая для любого типа: тип не знает своих полей,
 * блок показывает то, что нашёл разбор (поля, контрагент и его кандидаты, адреса, телефоны, даты).
 */
export function headerItems(
  header: Record<string, unknown>,
  t: TFunction,
  day: (iso: string) => string = (iso) => iso,
): HeaderItem[] {
  const items: HeaderItem[] = [];
  const fields = header["fields"];
  if (fields && typeof fields === "object") {
    for (const [key, raw] of Object.entries(fields as Record<string, HeaderField>)) {
      const text = asText(raw.value);
      if (!text) continue;
      const value = ISO_DAY.test(text) ? day(text) : text;
      const proposed = raw.origin === "proposed";
      items.push({
        key,
        label: t(`review.header.fields.${key}`, { defaultValue: key.replace(/_/g, " ") }),
        value,
        ...(proposed ? { note: t("review.marks.proposed"), proposed } : {}),
      });
    }
  }
  const party = header["party"] as { state?: string; candidates?: Candidate[] } | undefined;
  const candidates = party?.candidates ?? [];
  if (candidates.length > 0) {
    items.push({
      key: "party",
      label: t("review.header.party"),
      value: "",
      candidates: candidates
        .filter((c) => c.name)
        .map((c) => ({
          name: c.name ?? "",
          reason: t(`review.header.candidateReason.${c.reason ?? ""}`, { defaultValue: "" }),
        })),
      note: t(`review.header.partyState.${party?.state ?? "none"}`, { defaultValue: "" }),
    });
  } else if (party) {
    items.push({
      key: "party",
      label: t("review.header.party"),
      value: t("review.header.partyNone"),
    });
  }
  for (const [key, list] of [
    ["emails", asList(header["emails"])],
    ["phones", asList(header["phones"])],
    ["dates", asList(header["dates"])],
  ] as const) {
    if (list.length > 0) {
      items.push({
        key,
        label: t(`review.header.${key}`),
        value: list.map((item) => (ISO_DAY.test(item) ? day(item) : item)).join(", "),
      });
    }
  }
  return items;
}
