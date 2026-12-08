import { canEdit } from "../../../app/access";
import type {
  ConversationCard,
  LeadAccess,
  LeadPlatformStatus,
  LeadRow,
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
  /** «Открыть заново»: только закрытый лид (отказ, передан партнёру) */
  reopen: boolean;
  /** «Взять» в карточке: лид без ведущего (решает CRM) */
  take: boolean;
  /** «Передать коллеге» держателем зоны владельца лида (ЛИД-4, решает CRM) */
  reassign: boolean;
  /** Кто ведёт лида, когда закрыть его позволено другому (держатель зоны, администратор): строка-пояснение у «Закрыть» */
  ledBy: string | null;
}

/** Закрытые лиды: «Отказ» и «Передан партнёру» (LEAD-CLOSE-2). «Клиент» — не закрытый лид: его не «открывают заново». */
const CLOSED: readonly LeadPlatformStatus[] = ["lost", "handed_partner"];
/** Итог поставлен: закрыть или отбросить такой лид уже нельзя (и «Клиент» тоже) */
const FINAL: readonly LeadPlatformStatus[] = ["client", ...CLOSED];

/** Лид закрыт: отказ или передан партнёру — диалог и карточка показывают «Закрыт · итог» */
export function isClosedLead(status: LeadPlatformStatus | undefined): boolean {
  return status !== undefined && CLOSED.includes(status);
}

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
  const active = !FINAL.includes(status);
  return {
    close: works && active && (my ? my.close : mine),
    discard: works && active && (my ? my.discard : free),
    edit: works && free,
    reopen: works && CLOSED.includes(status),
    take: works && active && my?.take === true,
    reassign: works && active && my?.reassign === true,
    ledBy: my?.close === true && my.led_by ? my.led_by.name : null,
  };
}

/** Правила для диалога «Ждут ответа»: режим `manager` — лид взят, `assigned` — кто ведёт; `my` — решение CRM. */
export function dialogActionRules(
  me: Me,
  mode: "bot" | "waiting" | "manager",
  assigned: PersonRef | null,
  my?: LeadAccess | null,
  closed = false,
): Pick<LeadActionRules, "close" | "discard" | "ledBy" | "reopen"> & { reassign: boolean } {
  const works = canEdit(me, "crm.leads");
  const mine =
    mode === "manager" && assigned !== null && (assigned.id === me.id || canEdit(me, "admin"));
  return {
    close: works && !closed && (my ? my.close : mine),
    discard: works && !closed && (my ? my.discard : mode !== "manager" || mine),
    reassign: works && !closed && mine,
    reopen: works && closed,
    ledBy: my?.close === true && my.led_by ? my.led_by.name : null,
  };
}

/**
 * «Взять» — одно правило для строки списка и карточки (ЛИД-3): CRM разрешила (`my.take`: лид без ведущего) или первая линия
 * передала лид именно этому сотруднику, но он ещё не взят. Без ответа CRM о правах — по режиму диалога. Решает CRM: кнопка
 * лишь не показывается там, где сервер откажет.
 */
export function canTakeLead(
  me: Me,
  my: LeadAccess | null | undefined,
  conversation: Pick<ConversationCard, "owner_mode" | "assigned"> | undefined,
  closed: boolean,
): boolean {
  if (!canEdit(me, "crm.leads") || closed) return false;
  const handedToMe =
    conversation !== undefined &&
    conversation.owner_mode !== "manager" &&
    conversation.assigned?.id === me.id;
  if (my) return my.take || handedToMe;
  return (
    conversation !== undefined &&
    conversation.owner_mode !== "manager" &&
    (!conversation.assigned || handedToMe)
  );
}

/**
 * «Взять» в строке списка — то же правило, что `canTakeLead` в карточке, на данных строки (ЛИД-3): лид никто не ведёт или
 * передан именно этому сотруднику и передача открыта. Лид, переданный коллеге, и лид у коллеги — «Ответить», не «Взять»
 * (сервер на «Взять» ответил бы 409 `LEAD_TAKEN`).
 */
export function canTakeRow(me: Me, row: Pick<LeadRow, "assigned" | "handoff_open">): boolean {
  if (!canEdit(me, "crm.leads")) return false;
  if (!row.assigned) return true;
  return row.handoff_open && row.assigned.id === me.id;
}
