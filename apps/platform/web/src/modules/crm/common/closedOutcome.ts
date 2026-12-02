import type { TFunction } from "i18next";

import type { LeadPlatformStatus } from "../../../shared/api/generated/model";

/** Итог закрытого лида словами: спам/тест/дубль, «Передан как партнёр», «Передан партнёру» или «Отказ» */
export function closedOutcome(
  t: TFunction<"leads">,
  {
    status,
    discarded,
    partnerApplication,
  }: {
    status: LeadPlatformStatus;
    discarded?: "spam" | "test" | "duplicate" | null;
    partnerApplication?: number | null;
  },
): string {
  if (discarded) return t(`discarded.${discarded}`);
  if (partnerApplication != null) return t("card.partner");
  return t(`closed.${status === "handed_partner" ? "handed_partner" : "lost"}`);
}
