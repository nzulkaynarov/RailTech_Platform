import type { LeadCard } from "../../../shared/api/generated/model";

/** Вкладки карточки лида в боковом окне (ЛИД-3): `?tab=` адреса, названия — `modules:tabs.<ключ>`. */
export const LEAD_TABS = ["dialog", "lead", "similar"] as const;
export type LeadTabKey = (typeof LEAD_TABS)[number];
/** Вкладка по умолчанию — переписка: лид открывают, чтобы ответить */
export const DEFAULT_LEAD_TAB: LeadTabKey = "dialog";

/** Вкладка из адреса; незнакомое значение (старое `card`) и его отсутствие — «Переписка». */
export function parseLeadTab(value: string | null): LeadTabKey {
  return LEAD_TABS.find((tab) => tab === value) ?? DEFAULT_LEAD_TAB;
}

/** Есть ли что показать на вкладке «Похожие» */
export function hasSimilar(card: LeadCard): boolean {
  return Boolean(card.duplicate_of);
}
