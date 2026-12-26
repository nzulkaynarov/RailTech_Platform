import { App, Button, Card } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../../shared/api/errors";
import type {
  QuoteApprovalCard,
  QuoteDeliveryLine,
  QuoteDeliveryReason,
  QuoteSendInChannel,
} from "../../../shared/api/generated/model";
import { useSendQuoteByChannel } from "../../../shared/api/generated/platform-bff";
import { doersSentence } from "../../../features/capabilities/holders";
import { useFormat } from "../../../shared/lib/useFormat";
import { type CheckState, Checklist, type ChecklistItem } from "../../../shared/ui/Checklist";
import { ErrorNote } from "../../../shared/ui/FormParts";
import { documentsFailure, useRefreshApprovals } from "../decision/errors";
import { AddEmailLink } from "./AddEmailLink";
import { InviteToCabinetLink } from "./InviteToCabinetLink";
import { HandOverButton } from "./HandOver";
import { QuoteOutbox } from "./QuoteOutbox";
import { statusReason } from "../../../shared/api/actionError";
import { isDocumentChanged } from "../../../shared/api/documentChanged";
import { DocumentChanged } from "../../../shared/ui/DocumentChanged";

const STATE: Record<QuoteDeliveryLine["status"], CheckState> = {
  sent: "ok",
  published: "ok",
  pending: "pending",
  // Не выбран и неизвестно — канал никто не пробовал: нейтрально, как «недоступен»
  not_selected: "skipped",
  unknown: "skipped",
  failed: "fail",
  // Канал недоступен и не пробовался (нет контакта, Кабинета, почты): нейтрально, красное — только настоящий сбой (БЕЗ-КАНАЛА-1).
  skipped: "skipped",
};

/** «Отправить», если по каналу ещё не отправляли; «Отправить повторно», если не сработало. */
function actionKey(line: QuoteDeliveryLine): "send" | "resend" {
  return line.status === "failed" || line.status === "skipped" ? "resend" : "send";
}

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

/**
 * Отчёт «Отправка клиенту» в карточке КП после одобрения (D17G-2, ERP-11): по строке на канал — Telegram, Кабинет, Почта —
 * со словом статуса и причиной, если не ушло. У того, кто отправляет КП (менеджер заявки, директор), — «Отправить» по
 * невыбранному каналу и «Отправить повторно» по не сработавшему, если канал сейчас доступен. Отправляет ERP; почта — через
 * почтовый сервис CRM, итог письма приходит в отчёт позже.
 */
export function DeliveryReport({ quote }: { quote: QuoteApprovalCard }) {
  const { t } = useTranslation("quotes");
  const { t: tc } = useTranslation("capabilities");
  const { message } = App.useApp();
  const { date } = useFormat();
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
        void message.success(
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
  if (!delivery) return changedWindow;

  // «Not reached» only when every line is a definite negative outcome; `unknown` is absence of data, not a fact.
  const sentNowhere = delivery.lines.every(
    (line) =>
      line.status === "failed" || line.status === "skipped" || line.status === "not_selected",
  );
  const handedOver = delivery.handed_over;
  const stateKey = delivery.state === "sent" && sentNowhere ? "sentNowhere" : delivery.state;
  // Клиент недостижим ни одним способом: «Передано клиенту» — первый способ, а не запасной.
  const ch = quote.channels;
  const unreachable = ch !== null && !ch.telegram && !ch.cabinet && !ch.email;
  // Отправку не пробовали: «нет канала» — не провал, красных строк нет, вместо них одна заметка (БЕЗ-КАНАЛА-1).
  const noChannels =
    unreachable &&
    delivery.state === "ready" &&
    !delivery.error &&
    !delivery.lines.some(
      (line) => line.status === "sent" || line.status === "pending" || line.status === "published",
    );
  const showLines =
    !noChannels &&
    (!handedOver ||
      delivery.lines.some(
        (line) =>
          line.can_send ||
          line.status === "sent" ||
          line.status === "pending" ||
          line.status === "published",
      ));

  const items: ChecklistItem[] = delivery.lines.map((line) => {
    const channel = t(`form.channels.${line.channel}.name`);
    const status = t(`card.delivery.status.${line.status}`);
    const label = line.reason
      ? t("card.delivery.lineReason", {
          channel,
          label: status,
          reason: t(`card.delivery.reason.${line.reason}`),
        })
      : t("card.delivery.line", { channel, label: status });
    const action = actionKey(line);
    const addEmail =
      line.reason === "no_email" ? (
        <AddEmailLink channels={quote.channels} />
      ) : line.reason === "no_cabinet" ? (
        <InviteToCabinetLink channels={quote.channels} />
      ) : null;
    return {
      state: STATE[line.status],
      label,
      ...(line.can_send
        ? {
            meta: (
              <>
                {addEmail}
                <Button
                  size="small"
                  loading={send.isPending && send.variables.data.channel === line.channel}
                  disabled={send.isPending}
                  aria-label={t("card.delivery.sendLabel", {
                    action: t(`card.delivery.${action}`),
                    channel,
                  })}
                  onClick={() => {
                    open(line.channel as QuoteSendInChannel);
                  }}
                >
                  {t(`card.delivery.${action}`)}
                </Button>
              </>
            ),
          }
        : addEmail
          ? { meta: addEmail }
          : {}),
    };
  });

  return (
    <Card size="small" title={<h2 className="pf-dec-title">{t("card.delivery.title")}</h2>}>
      {handedOver ? null : <p className="pf-hint">{t(`card.delivery.state.${stateKey}`)}</p>}
      {handedOver ? (
        <div className="pf-onbehalf-block">
          <p className="pf-dec-note">
            {t("card.delivery.handOver.line", {
              how: t(`card.delivery.handOver.options.${handedOver.how}`).toLocaleLowerCase(),
              to: handedOver.to_name,
              date: handedOver.occurred_on ? date(handedOver.occurred_on) : "—",
            })}
          </p>
          {handedOver.note ? <p className="pf-hint">{handedOver.note}</p> : null}
          {handedOver.staff_name ? (
            <p className="pf-hint">
              {t("card.delivery.handOver.by", { name: handedOver.staff_name })}
            </p>
          ) : null}
          {handedOver.file_url ? (
            <a className="pf-focusable" href={handedOver.file_url} download>
              {t("card.delivery.handOver.fileLink", { name: handedOver.file_name ?? "" })}
            </a>
          ) : null}
        </div>
      ) : null}
      {delivery.can_hand_over && unreachable ? (
        <div className="pf-dec-row">
          <HandOverButton quote={quote} primary />
        </div>
      ) : null}
      {delivery.error ? (
        <p className="pf-dec-warn" role="note">
          {t("card.delivery.error", { reason: t(`card.delivery.reason.${delivery.error}`) })}
        </p>
      ) : null}
      {noChannels ? (
        <p className="pf-hint">
          {t("card.delivery.noChannels")} <AddEmailLink channels={quote.channels} />
        </p>
      ) : null}
      {showLines ? <Checklist items={items} label={t("card.delivery.list")} /> : null}
      {/* WAY-TAILS-1: the buttons are hidden by the server's answer — say who sends */}
      {delivery.state !== "closed" && (delivery.send_who_can?.length ?? 0) > 0 ? (
        <p className="pf-hint" data-testid="quote-send-who">
          {doersSentence(tc, delivery.send_who_can ?? [], "quotes:card.delivery.sendBy")}
        </p>
      ) : null}
      {delivery.can_hand_over && !unreachable ? (
        <div className="pf-dec-row">
          <HandOverButton quote={quote} primary={false} />
        </div>
      ) : null}
      <ErrorNote message={failure} />
      {changedWindow}
      <QuoteOutbox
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
    </Card>
  );
}
