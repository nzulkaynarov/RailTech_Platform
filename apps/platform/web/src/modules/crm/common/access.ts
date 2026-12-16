import { canEdit, canSee } from "../../../app/access";
import type { LeadAccess, Me, PersonRef } from "../../../shared/api/generated/model";

/**
 * «Создать заявку» из лида: право на клиентов (`crm.clients: full`) и ответ CRM `my.create_request` (одно правило на экран и
 * на сервер, RESP-1). В строке списка ответа ещё нет — там по ведущему; CRM откажет, если лид чужой. Кнопки нет, чтобы не
 * заполнять форму впустую.
 */
export function canCreateFromLead(
  me: Me,
  assigned: PersonRef | null,
  my?: LeadAccess | null,
): boolean {
  if (!canEdit(me, "crm.clients")) return false;
  if (my) return my.create_request === true; // ответ CRM (RESP-1): одно правило на экран и на сервер
  return assigned === null || assigned.id === me.id; // строка списка: CRM откажет, если лид чужой
}

/** Раздел «Клиенты» открыт (клиент или партнёр каталога, как у меню): без него ссылка на карточку клиента ведёт на «Нет доступа». */
export function canOpenClient(me: Me): boolean {
  return canSee(me, { anyOf: ["crm.clients", "erp.stock"] });
}
