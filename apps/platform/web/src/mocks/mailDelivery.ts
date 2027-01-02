import type {
  AccessMail,
  LetterMail,
  Notification,
  ThreadMail,
} from "../shared/api/generated/model";
import { mockFlag } from "./fixtures/messages";

/**
 * Состояние писем в моках (SEND-TRUE-1). `localStorage[MOCK_MAIL_REFUSED_KEY] = "1"` — почтовый сервер письма не принимает:
 * ответ письмом и приглашение «не доставлено», в колокольчике — уведомления об этом. Без флага письмо поставлено в
 * отправку. Повтор переводит письмо в отправку.
 */
export const MOCK_MAIL_REFUSED_KEY = "rt-pf-mock-mail-refused";

/** Письмо принято, но срок ссылки из него прошёл. */
export const MOCK_LINK_EXPIRED_KEY = "rt-pf-mock-link-expired";

const resentAccess = new Set<string>();

export const replyMail = (id: number): ThreadMail =>
  mockFlag(MOCK_MAIL_REFUSED_KEY)
    ? { id: String(id), state: "failed", reason: "mailbox_not_found", can_resend: true }
    : { id: String(id), state: "queued", reason: null, can_resend: false };

/** `localStorage[MOCK_LETTER_STATE_KEY] = "queued" | "sent"` — письмо на объекте поставлено в отправку или принято. */
export const MOCK_LETTER_STATE_KEY = "rt-pf-mock-letter-state";

/** SEND-TRUE-2: письмо на объекте (счёт, акт, решение по карточке); без флагов строки нет. */
export const letterMail = (queuedOn: string | null = null): LetterMail | null => {
  if (mockFlag(MOCK_MAIL_REFUSED_KEY)) {
    return { state: "failed", reason: "mailbox_not_found", queued_on: queuedOn };
  }
  const state = window.localStorage.getItem(MOCK_LETTER_STATE_KEY);
  return state === "queued" || state === "sent"
    ? { state, reason: null, queued_on: queuedOn }
    : null;
};

export function accessMail(userId: string, status: string): { access_mail?: AccessMail } {
  if (status !== "invited") return {};
  const queued = resentAccess.has(userId);
  if (mockFlag(MOCK_LINK_EXPIRED_KEY) && !queued) {
    return { access_mail: { kind: "invite", state: "sent", reason: null, link_expired: true } };
  }
  if (!mockFlag(MOCK_MAIL_REFUSED_KEY)) return {};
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
      title: "Приглашение не дошло: Демо Новичков",
      subtitle: "Почтовый сервер не принял письмо. Отправьте ещё раз из карточки",
      link: "/admin/org/u-demo-new",
    },
    {
      ...note,
      id: "crm:990002",
      title: "Письмо лиду L-2081 не дошло",
      subtitle: "Такого почтового ящика нет. Откройте переписку",
      object: {
        kind: "lead",
        number: "L-2081",
        path: "/crm/leads?lead=L-2081&panel=open&tab=dialog",
      },
    },
  ];
}
