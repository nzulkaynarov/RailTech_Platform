import { canEdit, canSee } from "../../../app/access";
import type { Me } from "../../../shared/api/generated/model";

/** Ссылка на строку архива: панель импорта открыта (`?import=<id>&panel=open`). */
export function importPath(id: string): string {
  return `/eds/imports?import=${encodeURIComponent(id)}&panel=open`;
}

/** Окно проверки импорта (`?review=<id>`): незаконченный — правка, завершённый и отменённый — только просмотр. */
export function reviewPath(id: string): string {
  return `/eds/imports?review=${encodeURIComponent(id)}`;
}

/**
 * Кому «Открыть проверку» ведёт в окно, а не в отказ. Зеркало ERP (`_gate`) и BFF: чтение снабжения или расчёта открывает
 * любой импорт, автору с правом регистрации (`eds.inbox.register` full) — свой импорт без права снабжения.
 */
export function canOpenReview(me: Me, mine: boolean): boolean {
  return (
    canSee(me, { resource: "erp.stock" }) ||
    canSee(me, { resource: "erp.calc" }) ||
    (mine && canEdit(me, "eds.inbox.register"))
  );
}
