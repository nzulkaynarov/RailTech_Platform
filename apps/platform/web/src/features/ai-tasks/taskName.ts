import type { TFunction } from "i18next";

/**
 * Названия задач ИИ — по кодам единого перечня функций (`packages/contracts/ai/call-passport.schema.json`, ADR-0035),
 * словарь `integrations:spend.task`. Учёт расходов бота CRM пишет свои коды назначений: где они расходятся с кодами
 * перечня, соответствие здесь (то же, что `FEATURE_BY_PURPOSE` CRM; сверяет тест).
 */
export const PURPOSE_FUNCTION: Readonly<Record<string, string>> = {
  assist_draft: "assist-draft",
  assist_improve: "assist-improve",
  mail_assist: "mail-assist",
  embed_query: "kb-search",
  embed_ingest: "kb-ingest",
};

/** Код задачи (функция шлюза или назначение CRM) словами; незнакомый — «Другая задача», не код. */
export function aiTaskName(t: TFunction, code: string): string {
  const key = PURPOSE_FUNCTION[code] ?? code;
  // пустой запасной текст — «названия может не быть»: тогда нейтральные слова
  return (
    t(`integrations:spend.task.${key}`, { defaultValue: "" }) || t("integrations:spend.task.other")
  );
}
