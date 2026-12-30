import { Button, Checkbox } from "antd";
import { useId, useState } from "react";
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import type { QuoteApprovalCard, QuoteSendChannel } from "../../../shared/api/generated/model";
import { useGetDocumentSignature } from "../../../shared/api/generated/platform-bff";
import { partnerPath } from "../../crm/common/params";
import { OutboxPeople, OutboxWindow, useReplyToText } from "../../../shared/ui/Outbox";
import { SignatureLine } from "../../../shared/ui/SignatureLine";
import { useSignatureSaving } from "../../../shared/ui/useSignatureSaving";
import { RequestContactPicker } from "../../erp/calc/RequestContact";
import { QuotePdfLink } from "./QuotePdfLink";

/**
 * Предел письма для документов товаров — зеркало ERP (`crm.services.quotes.mail_documents`: вложений в письме не больше 10, одно —
 * PDF КП; все вложения вместе не больше 20 МБ, 5 МБ оставлено под PDF). Окно говорит об этом до отправки; решает сервер.
 */
export const MAIL_DOCUMENTS_MAX = 9;
export const MAIL_DOCUMENTS_MAX_BYTES = 15 * 1024 * 1024;

export interface QuoteOutboxProps {
  /** КП, которое уйдёт: номер, получатель (`channels.contact_name`) и PDF берутся из карточки */
  quote: Pick<QuoteApprovalCard, "id" | "number" | "version" | "channels" | "mail_documents"> &
    Partial<Pick<QuoteApprovalCard, "request">>;
  /** Каналы, по которым уйдёт КП */
  channels: readonly QuoteSendChannel[];
  open: boolean;
  /** Запрос отправки идёт: «Отправить» занята */
  loading?: boolean;
  /** `documentIds` — документы товаров, оставшиеся отмеченными (пусто, если блока нет или письмо не уходит) */
  onConfirm: (documentIds: number[]) => void;
  onCancel: () => void;
}

/**
 * КП в общем окне «Отправка» (`OutboxWindow`) — единственный путь отправки КП клиенту из карточки (одобрение с каналами,
 * «Отправить» и «Отправить повторно» в отчёте): кому, как, от кого, язык, «Открыть PDF», документы товаров. Письмо
 * необратимо, поэтому запрос отправки уходит только из `onConfirm`.
 */
export function QuoteOutbox({
  quote,
  channels,
  open,
  loading = false,
  onConfirm,
  onCancel,
}: QuoteOutboxProps) {
  const { t } = useTranslation("quotes");
  const { t: tui } = useTranslation("ui");
  const info = quote.channels;
  // Документы товаров — только вложениями в письмо: блок есть, когда уходит почта и у позиций есть документы для клиента
  const documents = channels.includes("email") ? (quote.mail_documents ?? []) : [];
  const [unchecked, setUnchecked] = useState<number[]>([]);
  const chosen = documents.filter((doc) => !unchecked.includes(doc.id));
  const chosenBytes = chosen.reduce((sum, doc) => sum + doc.size_bytes, 0);
  const documentsError =
    chosen.length > MAIL_DOCUMENTS_MAX
      ? t("card.sendDialog.documentsTooMany", { max: MAIL_DOCUMENTS_MAX })
      : chosenBytes > MAIL_DOCUMENTS_MAX_BYTES
        ? t("card.sendDialog.documentsTooLarge", {
            max: Math.round(MAIL_DOCUMENTS_MAX_BYTES / (1024 * 1024)),
          })
        : null;
  const [changing, setChanging] = useState(false);
  const pickerId = useId();
  const close = () => {
    setUnchecked([]);
    setChanging(false);
    onCancel();
  };
  // Никаких подстановок: нет контакта сделки (и «главного», и покупателя) — «Получатель не выбран», отправки нет.
  const noRecipient = info != null && info.contact_name == null;
  // Контакт заявки удалён: «главный контакт» его не заменяет, ссылка «Отметить главный» здесь не помогла бы
  const archived = noRecipient && info.contact_archived === true;
  const names = channels.map((channel) =>
    channel === "telegram"
      ? t("card.sendDialog.telegram", { channel: t("form.channels.telegram.name") })
      : t(`form.channels.${channel}.name`),
  );
  const recipient = !info ? null : noRecipient ? (
    <>
      {archived ? t("card.sendDialog.toArchived") : t("card.sendDialog.toNone")}
      {archived && info.company_id != null && quote.request ? (
        <div className="pf-send-change-contact">
          {changing ? (
            <RequestContactPicker
              id={pickerId}
              number={quote.request.number}
              companyId={String(info.company_id)}
              contactId=""
              onChanged={() => {
                setChanging(false);
              }}
            />
          ) : (
            <Button
              type="link"
              className="pf-focusable pf-send-change-contact__btn"
              data-testid="send-change-contact"
              onClick={() => {
                setChanging(true);
              }}
            >
              {t("card.sendDialog.changeContact")}
            </Button>
          )}
        </div>
      ) : null}
      {!archived && info.company_id != null ? (
        <>
          {" · "}
          <Link className="pf-focusable" to={partnerPath(info.company_id)} onClick={close}>
            {t("card.sendDialog.markPrimary")}
          </Link>
        </>
      ) : null}
    </>
  ) : (
    <OutboxPeople people={[{ name: info.contact_name ?? "", address: info.contact_email }]} />
  );
  const replyTo = useReplyToText(info?.reply_to ?? [], info?.reply_to_company_mailbox ?? false);
  // Подпись — только когда КП уходит письмом и есть кому
  const mailed = channels.includes("email") && info?.contact_email ? [info.contact_email] : [];
  const signature = useGetDocumentSignature(
    {
      to: mailed,
      language: info?.language ?? "ru",
      ...(info?.signature_executor_id != null ? { executor_id: info.signature_executor_id } : {}),
    },
    { query: { enabled: open && mailed.length > 0 } },
  );
  const signatureSaving = useSignatureSaving();
  const language = info?.language ? tui(`outbox.languages.${info.language}`, info.language) : null;
  return (
    <OutboxWindow
      open={open}
      title={t("card.sendDialog.titleVersion", { number: quote.number, version: quote.version })}
      okLabel={t("card.sendDialog.ok")}
      loading={loading}
      okDisabled={noRecipient || documentsError !== null || signatureSaving}
      recipient={recipient}
      channel={names.join(", ")}
      from={info ? (info.from_name ?? tui("outbox.fromCompany")) : undefined}
      replyTo={info ? replyTo : undefined}
      signature={
        mailed.length > 0 ? (
          <span className="pf-sigline">
            <SignatureLine
              preview={signature.data}
              failed={signature.isError}
              to={mailed}
              label={false}
            />
            {signature.data ? <span>{tui("signatureLine.inLetter")}</span> : null}
          </span>
        ) : undefined
      }
      language={language}
      file={<QuotePdfLink quoteId={quote.id} number={quote.number} />}
      extraRows={
        documents.length > 0
          ? [
              {
                label: t("card.sendDialog.documents"),
                value: (
                  <div className="pf-send-docs">
                    {documents.map((doc) => (
                      <Checkbox
                        key={doc.id}
                        checked={!unchecked.includes(doc.id)}
                        onChange={(event) => {
                          setUnchecked((prev) =>
                            event.target.checked
                              ? prev.filter((id) => id !== doc.id)
                              : [...prev, doc.id],
                          );
                        }}
                      >
                        {doc.title}
                        <span className="pf-hint">
                          {" · "}
                          {doc.kind_name}
                          {doc.number ? ` ${doc.number}` : ""}
                          {" · "}
                          {formatSize(doc.size_bytes, t)}
                        </span>
                      </Checkbox>
                    ))}
                    {documentsError ? (
                      <p className="pf-field-error" role="alert">
                        {documentsError}
                      </p>
                    ) : null}
                  </div>
                ),
              },
            ]
          : []
      }
      onOk={() => {
        const ids = chosen.map((doc) => doc.id);
        setUnchecked([]);
        onConfirm(ids);
      }}
      onCancel={close}
    />
  );
}

/** Размер вложения: КБ до мегабайта, дальше МБ с одним знаком. */
function formatSize(bytes: number, t: TFunction<"quotes">): string {
  return bytes < 1024 * 1024
    ? t("card.sendDialog.sizeKb", { n: Math.max(1, Math.round(bytes / 1024)) })
    : t("card.sendDialog.sizeMb", { n: (bytes / (1024 * 1024)).toFixed(1) });
}
