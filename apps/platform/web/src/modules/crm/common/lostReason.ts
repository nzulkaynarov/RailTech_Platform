import { useTranslation } from "react-i18next";

import type { LostReasonNames } from "../../../shared/api/generated/model";

type Lang = "ru" | "uz" | "en";

/** Язык интерфейса из трёх, на которых ведётся справочник; иначе русский. */
function useLang(): Lang {
  const { i18n } = useTranslation();
  return (["ru", "uz", "en"] as const).find((l) => i18n.language.startsWith(l)) ?? "ru";
}

/** Подпись причины на языке интерфейса; нет перевода — русская. */
export function useReasonName(): (name: LostReasonNames) => string {
  const lang = useLang();
  return (name) => name[lang] || name.ru;
}

/**
 * Причина отказа лида для показа: подпись значения общего справочника на языке интерфейса; у прежних записей без кода
 * и когда справочник недоступен — текст записи как есть.
 */
export function useLostReasonText(): (reason: {
  lost_reason?: string | null;
  lost_reason_names?: LostReasonNames | null;
}) => string | null {
  const nameOf = useReasonName();
  return (reason) =>
    reason.lost_reason_names ? nameOf(reason.lost_reason_names) : (reason.lost_reason ?? null);
}
