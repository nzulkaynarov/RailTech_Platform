import { canSee } from "../../../app/access";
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
 * Окно проверки открывает снабжение (`erp.stock`, в BFF и ERP); без права «Открыть проверку» не показывается — иначе
 * кнопка ведёт на «Нет доступа к разбору этого импорта».
 */
export function canOpenReview(me: Me): boolean {
  return canSee(me, { resource: "erp.stock" });
}
