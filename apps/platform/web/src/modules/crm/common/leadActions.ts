import { canEdit } from "../../../app/access";
import type {
  LeadAccess,
  LeadPlatformStatus,
  LeadRow,
  Me,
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

/** Работает с лидами: `crm.leads: full` либо возможность «распоряжаться чужими лидами» (RESP-1). Остальное решает CRM. */
export function canWorkLeads(me: Me): boolean {
  return canEdit(me, "crm.leads") || canEdit(me, "crm.leads.override");
}

/**
 * Правила для карточки лида «Клиенты · Лиды» по статусу Платформы и ответу CRM. Экран ничего не решает сам (RESP-1):
 * «Закрыть», «Спам/Тест/Дубль», «Взять», «Передать» и правка контактов показываются ровно как разрешила CRM (`my`) —
 * ответ того же правила, что и само действие. Без ответа CRM не предлагается ничего.
 */
export function leadActionRules(
  me: Me,
  status: LeadPlatformStatus,
  my?: LeadAccess | null,
): LeadActionRules {
  const works = canWorkLeads(me);
  const active = !FINAL.includes(status);
  return {
    close: works && active && my?.close === true,
    discard: works && active && my?.discard === true,
    edit: works && my?.edit === true,
    reopen: works && CLOSED.includes(status),
    take: works && active && my?.take === true,
    reassign: works && active && my?.reassign === true,
    ledBy: my?.close === true && my.led_by ? my.led_by.name : null,
  };
}

/** Правила для диалога «Ждут ответа»: то же, что у карточки, — по ответу CRM (`my`). */
export function dialogActionRules(
  me: Me,
  my: LeadAccess | null | undefined,
  closed = false,
): Pick<LeadActionRules, "close" | "discard" | "ledBy" | "reopen"> & { reassign: boolean } {
  const works = canWorkLeads(me);
  return {
    close: works && !closed && my?.close === true,
    discard: works && !closed && my?.discard === true,
    reassign: works && !closed && my?.reassign === true,
    reopen: works && closed,
    ledBy: my?.close === true && my.led_by ? my.led_by.name : null,
  };
}

/** «Взять» в карточке — только ответ CRM (`my.take`): первая линия, чужой лид без права и закрытый лид его не видят. */
export function canTakeLead(me: Me, my: LeadAccess | null | undefined, closed: boolean): boolean {
  return canWorkLeads(me) && !closed && my?.take === true;
}

/** «Взять» в строке списка — ответ CRM на тот же вопрос (`row.take`), что и в карточке. */
export function canTakeRow(me: Me, row: Pick<LeadRow, "take">): boolean {
  return canWorkLeads(me) && row.take === true;
}
