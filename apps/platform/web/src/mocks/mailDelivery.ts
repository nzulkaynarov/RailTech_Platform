import type { AccessMail, Notification, ThreadMail } from "../shared/api/generated/model";
import { mockFlag } from "./fixtures/messages";

/**
 * Состояние писем в моках (SEND-TRUE-1). `localStorage[MOCK_MAIL_REFUSED_KEY] = "1"` — почтовый сервер письма не принимает:
 * ответ письмом и приглашение «не доставлено», в колокольчике — уведомления об этом. Без флага письмо поставлено в
 * отправку. Повтор переводит письмо в отправку.
 */
export const MOCK_MAIL_REFUSED_KEY = "rt-pf-mock-mail-refused";

const resentAccess = new Set<string>();

export const replyMail = (id: number): ThreadMail =>
  mockFlag(MOCK_MAIL_REFUSED_KEY)
    ? { id: String(id), state: "failed", reason: "mailbox_not_found", can_resend: true }
    : { id: String(id), state: "queued", reason: null, can_resend: false };

export function accessMail(userId: string, status: string): { access_mail?: AccessMail } {
  if (status !== "invited" || !mockFlag(MOCK_MAIL_REFUSED_KEY)) return {};
  const queued = resentAccess.has(userId);
  return {
    access_mail: {
      kind: "invite",
      state: queued ? "queued" : "failed",
      reason: queued ? null : "refused",
    },
  };
}

export function accessResent(userId: string): void {
  resentAccess.add(userId);
}

export function refusedNotes(): Notification[] {
  if (!mockFlag(MOCK_MAIL_REFUSED_KEY)) return [];
  const note = { tab: "decisions" as const, created_at: new Date().toISOString(), read: false };
  return [
    {
      ...note,
      id: "crm:990001",
      title: "Приглашение не доставлено: Демо Новичков",
      subtitle: "Почтовый сервер не принял письмо. Отправьте ещё раз из карточки",
      link: "/admin/org/u-demo-new",
    },
    {
      ...note,
      id: "crm:990002",
      title: "Письмо лиду L-2081 не доставлено",
      subtitle: "Такого почтового ящика нет. Откройте переписку",
      object: {
        kind: "lead",
        number: "L-2081",
        path: "/crm/leads?lead=L-2081&panel=open&tab=dialog",
      },
    },
  ];
}
