import { useTranslation } from "react-i18next";

import { useFormat } from "../../../shared/lib/useFormat";

/** Счёт в том виде, в каком его сейчас отдаёт карточка (лист счёта или проект). */
export interface InvoiceNow {
  status: string;
  sent_to_client: boolean;
  sent_to_client_on: string | null;
}

/** Получил ли клиент выставленный счёт и когда (`Invoice.sent_to_client_at`); даты нет — точная не записана. */
export function useSentText(): (
  invoice: Pick<InvoiceNow, "sent_to_client" | "sent_to_client_on">,
) => string {
  const { t } = useTranslation("payments");
  const { date } = useFormat();
  return (invoice) => {
    if (!invoice.sent_to_client) return t("send.notSent");
    return invoice.sent_to_client_on
      ? t("send.sentOn", { date: date(invoice.sent_to_client_on) })
      : t("send.sent");
  };
}

/** Название письма со счётом в строке его состояния: с днём отправки, когда он известен. */
export function useLetterName(): (mail: { queued_on?: string | null } | null) => string {
  const { t } = useTranslation("payments");
  const { date } = useFormat();
  return (mail) =>
    mail?.queued_on ? t("send.letterOn", { date: date(mail.queued_on) }) : t("send.letter");
}

/**
 * Что сказать в окне «Документ изменился» о счёте: отменён (или его больше нет), уже у клиента. `undefined` — счёт на
 * месте и клиенту не уходил: тогда окно можно открыть заново.
 */
export function useInvoiceFact(): (invoice: InvoiceNow | null) => string | undefined {
  const { t } = useTranslation("payments");
  const { date } = useFormat();
  return (invoice) => {
    if (invoice === null || invoice.status === "cancelled") return t("send.cancelledFact");
    if (!invoice.sent_to_client) return undefined;
    return invoice.sent_to_client_on
      ? t("send.alreadySentOn", { date: date(invoice.sent_to_client_on) })
      : t("send.alreadySent");
  };
}
