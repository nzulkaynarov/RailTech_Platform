import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import type { QuoteApprovalCard, QuoteSendChannel } from "../../../shared/api/generated/model";
import { partnerPath } from "../../crm/common/params";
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
  const info = quote.channels;
  // Никаких подстановок: нет контакта сделки (и «главного», и покупателя) — «Получатель не выбран», отправки нет.
  const noRecipient = info != null && info.contact_name == null;
  // Контакт заявки удалён: «главный контакт» его не заменяет, ссылка «Отметить главный» здесь не помогла бы
  const archived = noRecipient && info.contact_archived === true;
  const names = channels.map((channel) =>
    channel === "telegram"
      ? t("card.sendDialog.telegram", { channel: t("form.channels.telegram.name") })
      : t(`form.channels.${channel}.name`),
  );
  return (
    <Dialog
      open={open}
      title={t("card.sendDialog.title", { number: quote.number })}
      okLabel={t("card.sendDialog.ok")}
      loading={loading}
      okDisabled={noRecipient}
      onOk={onConfirm}
      onCancel={onCancel}
    >
      <DefinitionList
        items={[
          ...(info
            ? [
                {
                  label: t("card.sendDialog.to"),
                  value: noRecipient ? (
                    <>
                      {archived ? t("card.sendDialog.toArchived") : t("card.sendDialog.toNone")}
                      {!archived && info.company_id != null ? (
                        <>
                          {" · "}
                          <Link
                            className="pf-focusable"
                            to={partnerPath(info.company_id)}
                            onClick={onCancel}
                          >
                            {t("card.sendDialog.markPrimary")}
                          </Link>
                        </>
                      ) : null}
                    </>
                  ) : (
                    (info.contact_name ?? "")
                  ),
                },
              ]
            : []),
          { label: t("card.sendDialog.channels"), value: names.join(", ") },
          {
            label: t("card.sendDialog.file"),
            value: <QuotePdfLink quoteId={quote.id} number={quote.number} />,
          },
        ]}
      />
    </Dialog>
  );
}
