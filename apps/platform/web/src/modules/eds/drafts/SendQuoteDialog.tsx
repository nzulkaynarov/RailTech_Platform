import { useTranslation } from "react-i18next";

import type { QuoteApprovalCard, QuoteSendChannel } from "../../../shared/api/generated/model";
import { DefinitionList } from "../../../shared/ui/DefinitionList";
import { Dialog } from "../../../shared/ui/Dialog";
import { QuotePdfLink } from "./QuotePdfLink";

export interface SendQuoteDialogProps {
  /** КП, которое уйдёт: номер, получатель (`channels.contact_name`) и PDF берутся из карточки */
  quote: Pick<QuoteApprovalCard, "id" | "number" | "channels">;
  /** Каналы, по которым уйдёт КП */
  channels: readonly QuoteSendChannel[];
  open: boolean;
  /** Запрос отправки идёт: «Отправить» занята */
  loading?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

/**
 * Окно «Отправить клиенту?» — единственный путь отправки КП клиенту из карточки (одобрение с каналами, «Отправить» и
 * «Отправить повторно» в отчёте): кому, по каким каналам, «Открыть PDF», «Отправить» / «Отмена». Письмо необратимо,
 * поэтому запрос отправки уходит только из `onConfirm`.
 */
export function SendQuoteDialog({
  quote,
  channels,
  open,
  loading = false,
  onConfirm,
  onCancel,
}: SendQuoteDialogProps) {
  const { t } = useTranslation("quotes");
  const recipient = quote.channels?.contact_name ?? t("card.sendDialog.toUnknown");
  return (
    <Dialog
      open={open}
      title={t("card.sendDialog.title", { number: quote.number })}
      okLabel={t("card.sendDialog.ok")}
      loading={loading}
      onOk={onConfirm}
      onCancel={onCancel}
    >
      <DefinitionList
        items={[
          { label: t("card.sendDialog.to"), value: recipient },
          {
            label: t("card.sendDialog.channels"),
            value: channels.map((channel) => t(`form.channels.${channel}.name`)).join(", "),
          },
        ]}
      />
      <div className="pf-dec-row">
        <QuotePdfLink quoteId={quote.id} number={quote.number} />
      </div>
    </Dialog>
  );
}
