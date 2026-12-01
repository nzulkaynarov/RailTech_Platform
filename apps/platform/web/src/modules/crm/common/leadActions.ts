import { canEdit } from "../../../app/access";
import type {
  LeadAccess,
  LeadPlatformStatus,
  Me,
  PersonRef,
} from "../../../shared/api/generated/model";

/** Что сотрудник видит в меню лида (LH-1). Право на действие решает CRM; здесь — что не показывать зря. */
export interface LeadActionRules {
  /** «Заключено» и «Отказ»: лид взят этим сотрудником (или администратором) */
  close: boolean;
  /** «Спам», «Тест», «Дубль»: лид закрыт не клиентом и не у другого сотрудника */
  discard: boolean;
  /** Правка контактов: лид ничей или у этого сотрудника */
  edit: boolean;
  /** «Открыть заново»: лид закрыт отказом или стал клиентом */
  reopen: boolean;
  /** «Забрать» в карточке: лид без ведущего (решает CRM) */
  take: boolean;
  /** Кто ведёт лида, когда закрыть его позволено другому (держатель зоны, администратор): строка-пояснение у «Закрыть» */
  ledBy: string | null;
}

/** Закрытые исходы: клиент, отказ, «Передан партнёру» (LEAD-CLOSE-2) */
export const CLOSED: readonly LeadPlatformStatus[] = ["client", "lost", "handed_partner"];

/**
 * Правила для карточки лида «Клиенты · Лиды» по статусу Платформы и ведущему. «Закрыть» и «Спам/Тест/Дубль» показываются
 * ровно как разрешила CRM (`my`: владелец, заместитель, держатель зоны, администратор, лид без владельца); без ответа
 * CRM — прежнее правило «свой лид».
 */
export function leadActionRules(
  me: Me,
  assigned: PersonRef | null,
  status: LeadPlatformStatus,
  my?: LeadAccess | null,
): LeadActionRules {
  const works = canEdit(me, "crm.leads");
  const isAdmin = canEdit(me, "admin");
  const mine = assigned !== null && (assigned.id === me.id || isAdmin);
  const free = assigned === null || mine;
  const active = !CLOSED.includes(status);
  return {
    close: works && active && (my ? my.close : mine),
    discard: works && active && (my ? my.discard : free),
    edit: works && free,
    reopen: works && CLOSED.includes(status),
    take: works && active && my?.take === true,
    ledBy: my?.close === true && my.led_by ? my.led_by.name : null,
  };
}

/** Правила для диалога «Ждут ответа»: режим `manager` — лид взят, `assigned` — кто ведёт; `my` — решение CRM. */
export function dialogActionRules(
  me: Me,
  mode: "bot" | "waiting" | "manager",
  assigned: PersonRef | null,
  my?: LeadAccess | null,
): Pick<LeadActionRules, "close" | "discard" | "ledBy"> & { reassign: boolean } {
  const works = canEdit(me, "crm.leads");
  const mine =
    mode === "manager" && assigned !== null && (assigned.id === me.id || canEdit(me, "admin"));
  return {
    close: works && (my ? my.close : mine),
    discard: works && (my ? my.discard : mode !== "manager" || mine),
    reassign: works && mine,
    ledBy: my?.close === true && my.led_by ? my.led_by.name : null,
  };
}
