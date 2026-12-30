import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import { statusReason } from "../../../shared/api/actionError";
import { isDocumentChanged } from "../../../shared/api/documentChanged";
import { ApiError } from "../../../shared/api/errors";
import type {
  QuoteApprovalCard,
  QuoteDeliveryReason,
  QuoteSendInChannel,
} from "../../../shared/api/generated/model";
import { useSendQuoteByChannel } from "../../../shared/api/generated/platform-bff";
import { DocumentChanged } from "../../../shared/ui/DocumentChanged";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { documentsFailure, useRefreshApprovals } from "../decision/errors";
import { QuoteOutbox } from "./QuoteOutbox";

/** Причина отказа «Отправить» из 409 BFF (`details.reason`), иначе — по статусу ответа. */
function sendFailure(
  error: unknown,
): QuoteDeliveryReason | "invalid_status" | "documents_unavailable" | "documents_limit" | null {
  if (!(error instanceof ApiError)) return null;
  const documents = documentsFailure(error);
  if (documents) return documents;
  const reason = error.details["reason"];
  return typeof reason === "string" ? (reason as QuoteDeliveryReason | "invalid_status") : null;
}

export interface QuoteSend {
  /** Opens «Отправка» for the channel; nothing leaves until it is confirmed there. */
  open: (channel: QuoteSendInChannel) => void;
  pendingChannel: QuoteSendInChannel | null;
  failure: string | null;
  /** The «Отправка» window and the «changed meanwhile» window. */
  windows: ReactNode;
}

/** «Отправить» КП по каналу — one flow for the delivery report and the client link block. */
export function useQuoteSend(quote: QuoteApprovalCard): QuoteSend {
  const { t } = useTranslation("quotes");
  const notify = useNotify();
  const refresh = useRefreshApprovals();
  const [failure, setFailure] = useState<string | null>(null);
  // Канал, по которому сотрудник нажал «Отправить»: запрос уходит только после подтверждения в окне
  // и ключ повтора: он создаётся при открытии окна, повтор запроса с ним не даёт второго письма
  const [confirming, setConfirming] = useState<{
    channel: QuoteSendInChannel;
    key: string;
  } | null>(null);
  // OUT-B-2: КП отозвали или заменили, пока окно было открыто, — канал отправки, которая не прошла
  const [changed, setChanged] = useState<QuoteSendInChannel | null>(null);
  const send = useSendQuoteByChannel({
    mutation: {
      onSuccess: (_card, variables) => {
        setFailure(null);
        void refresh();
        const channel = variables.data.channel;
        notify.success(
          channel === "email"
            ? t("card.delivery.doneEmail")
            : t("card.delivery.done", { channel: t(`form.channels.${channel}.name`) }),
        );
      },
      onError: async (error, variables) => {
        if (isDocumentChanged(error)) {
          await refresh();
          setChanged(variables.data.channel);
          return;
        }
        void refresh();
        const reason = sendFailure(error);
        if (statusReason(error) === "unavailable") {
          setFailure(t("card.delivery.answerLost"));
          return;
        }
        setFailure(
          reason === "invalid_status"
            ? t("card.delivery.invalid")
            : t("card.delivery.failed", {
                reason: t(`card.delivery.reason.${reason ?? "send_failed"}`),
              }),
        );
      },
    },
  });
  const delivery = quote.delivery;
  const open = (channel: QuoteSendInChannel) => {
    setConfirming({ channel, key: crypto.randomUUID() });
  };
  let fact = t("card.delivery.invalid");
  if (quote.superseded_by) fact = t("decided.superseded", { version: quote.superseded_by });
  else if (quote.quote_state === "withdrawn") fact = t("decided.withdrawn");
  else if (delivery?.state === "sent") fact = t("decided.sentToClient");
  const changedWindow =
    changed === null ? null : (
      <DocumentChanged
        fact={fact}
        {...(delivery?.lines.some(
          (line) =>
            line.channel === changed &&
            line.can_send &&
            line.status !== "sent" &&
            line.status !== "pending",
        )
          ? {
              onReopen: () => {
                setChanged(null);
                open(changed);
              },
            }
          : {})}
        onClose={() => {
          setChanged(null);
        }}
      />
    );
  return {
    open,
    pendingChannel: send.isPending ? send.variables.data.channel : null,
    failure,
    windows: (
      <>
        {changedWindow}
        <QuoteOutbox
          key={quote.id}
          quote={quote}
          channels={confirming ? [confirming.channel] : []}
          loading={send.isPending}
          open={confirming !== null}
          onCancel={() => {
            setConfirming(null);
          }}
          onConfirm={(documentIds) => {
            if (!confirming || send.isPending) return;
            setFailure(null);
            send.mutate({
              id: quote.id,
              data: {
                channel: confirming.channel,
                idempotency_key: confirming.key,
                ...(confirming.channel === "email" ? { document_ids: documentIds } : {}),
              },
            });
            setConfirming(null);
          }}
        />
      </>
    ),
  };
}
