import { useTranslation } from "react-i18next";

import { useFormat } from "../../../shared/lib/useFormat";

/** Получил ли клиент выставленный счёт и когда (`Invoice.sent_to_client_at`); даты нет — точная не записана. */
export function useSentText(): (invoice: {
  sent_to_client: boolean;
  sent_to_client_on: string | null;
}) => string {
  const { t } = useTranslation("payments");
  const { date } = useFormat();
  return (invoice) => {
    if (!invoice.sent_to_client) return t("send.notSent");
    return invoice.sent_to_client_on
      ? t("send.sentOn", { date: date(invoice.sent_to_client_on) })
      : t("send.sent");
  };
}
