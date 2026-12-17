import { canEdit, canSee } from "../../../app/access";
import type { Me } from "../../../shared/api/generated/model";

/**
 * «Создать заявку» из лида: право на клиентов (`crm.clients: full`) и ответ CRM — `my.create_request` в карточке,
 * `create_request` в строке списка (одно правило `decide` на экран и на сервер, RESP-1). Экран ведущего не сравнивает.
 */
export function canCreateFromLead(me: Me, createRequest: boolean | undefined): boolean {
  return canEdit(me, "crm.clients") && createRequest === true;
}

/** Раздел «Клиенты» открыт (клиент или партнёр каталога, как у меню): без него ссылка на карточку клиента ведёт на «Нет доступа». */
export function canOpenClient(me: Me): boolean {
  return canSee(me, { anyOf: ["crm.clients", "erp.stock"] });
}
