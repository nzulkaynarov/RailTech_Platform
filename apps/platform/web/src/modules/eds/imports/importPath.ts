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
 * Запасной ответ на «Открыть проверку», пока нет `can_review` из BFF (его даёт ERP по своему `_gate`: прайс — ещё и право
 * на цены поставщиков). Правил ERP здесь не повторяем: это грубая догадка по правам раздела, на экране главный — `can_review`.
 */
export function canOpenReview(me: Me, mine: boolean): boolean {
  return (
    canSee(me, { resource: "erp.stock" }) ||
    canSee(me, { resource: "erp.calc" }) ||
    (mine && canEdit(me, "eds.inbox.register"))
  );
}
