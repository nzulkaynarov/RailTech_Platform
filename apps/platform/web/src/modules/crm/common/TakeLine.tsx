import type { TFunction } from "i18next";

/**
 * Строка «Клиенту уйдёт…» у «Взять» (OUT-A1, RESP-1): что получит клиент после нажатия. Текст и просьбу о номере считает
 * сервер по правилу самого «Взять»; экран только показывает — в карточке, в строке списка и в «Главной» одинаково.
 */
export function takeLineText(
  t: TFunction,
  notice: string | null | undefined,
  asksPhone: boolean | null | undefined,
): string | null {
  if (notice) {
    return asksPhone
      ? `${t("leads:actions.clientGets", { text: notice })} ${t("leads:actions.clientGetsPhone")}`
      : t("leads:actions.clientGets", { text: notice });
  }
  return asksPhone ? t("leads:actions.clientAsksPhone") : null;
}
