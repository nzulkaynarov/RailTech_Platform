import { useMutation, useQueryClient } from "@tanstack/react-query";
import { App, Button } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { statusReason, whoCanSentence } from "../../../shared/api/actionError";
import { isDocumentChanged } from "../../../shared/api/documentChanged";
import { ApiError } from "../../../shared/api/errors";
import type { PaymentCard } from "../../../shared/api/generated/model";
import {
  getGetPaymentQueryKey,
  getGetPaymentSendWindowQueryKey,
  getPaymentSendWindow,
  issuePayment,
} from "../../../shared/api/generated/platform-bff";
import { DocumentOutbox } from "../../../shared/ui/DocumentOutbox";
import { ActionRow, ErrorNote } from "../../../shared/ui/FormParts";
import { errorReason, useRefreshPayments } from "./api";
import { BankDetailsNotice } from "./BankDetailsNotice";
import { MissingRequisites } from "./MissingRequisites";
import { type Requisite, missingRequisites } from "./requisites";
import { useInvoiceFact } from "./SentState";

/** Причины отказа «Выставить счёт» словарным ключом (`payments:issue.reasons.*`). */
type IssueReason =
  | "already_issued"
  | "bank_details_required"
  | "send_confirmation_required"
  | "send_window_stale"
  | "send_not_available"
  | "send_no_recipients"
  | "send_link_failed"
  | "forbidden"
  | "not_found"
  | "unavailable"
  | "unknown";

function issueReason(error: unknown): IssueReason {
  if (error instanceof ApiError) {
    const reason = errorReason(error);
    if (
      reason === "already_issued" ||
      reason === "bank_details_required" ||
      reason === "send_confirmation_required" ||
      reason === "send_window_stale" ||
      reason === "send_not_available" ||
      reason === "send_no_recipients" ||
      reason === "send_link_failed"
    )
      return reason;
  }
  const status = statusReason(error);
  return status === "forbidden" || status === "not_found" || status === "unavailable"
    ? status
    : "unknown";
}

/**
 * «Выставить счёт» (B-D24-4, SPEC-v3 §3.1 шаг 7): черновик счёта → «Выставлен» и отправка клиенту одним подтверждением
 * в общем окне «Отправка» (OUTBOX): кому, как, от кого, язык, PDF; клиенту ничего не уходит без него. Право решает ERP
 * (`finance.invoice`); без реквизитов компании ERP откажет — это видно заранее (`bank_details_ready`, D26G-6): плашка
 * «кто и где заполняет» и неактивная кнопка; отказ ERP после клика (реквизиты стёрли между чтением и кликом) — словами.
 */
export function IssueForm({
  card,
  variant = "panel",
  onDone,
  onOpenChange,
}: {
  card: PaymentCard;
  variant?: "panel" | "sheet";
  onDone?: (() => void) | undefined;
  /** Окно открыто: держать форму, даже если счёт уже не черновик (иначе окно исчезнет вместе с ней) */
  onOpenChange?: ((open: boolean) => void) | undefined;
}) {
  const { t } = useTranslation("payments");
  const { t: tui } = useTranslation("ui");
  const { message } = App.useApp();
  const client = useQueryClient();
  const refresh = useRefreshPayments();
  const [failure, setFailure] = useState<IssueReason | null>(null);
  const [missing, setMissing] = useState<Requisite[]>([]);
  const { t: tc } = useTranslation("capabilities");
  const [confirming, setOpen] = useState(false);
  const [stale, setStale] = useState(false);
  const [who, setWho] = useState<string | null>(null);
  // Ответ не получен на «выставить и отправить»: письмо могло уйти
  const [lost, setLost] = useState(false);
  const invoiceFact = useInvoiceFact()(card);
  // Счёт выставили из другого места: говорим это и, если он ушёл, когда
  const fact =
    card.status === "draft"
      ? undefined
      : card.status === "cancelled"
        ? invoiceFact
        : [t("issue.alreadyIssued"), invoiceFact].filter(Boolean).join(" ");
  const setConfirming = (open: boolean) => {
    setStale(false);
    setOpen(open);
    onOpenChange?.(open);
  };
  const issue = useMutation({
    // `null` — «Только выставить»: отправлять некому, счёт выставляется без отправки (клиент его не видит)
    mutationFn: (token: string | null) =>
      issuePayment(card.id, token === null ? undefined : { send_token: token }),
    onSuccess: (next) => {
      setConfirming(false);
      setFailure(null);
      setMissing([]);
      client.setQueryData(getGetPaymentQueryKey(card.id), next);
      void refresh();
      void message.success(
        t(next.sent_to_client ? "issue.done" : "issue.doneNotSent", { number: next.number }),
      );
      onDone?.();
    },
    onError: async (error, token) => {
      if (isDocumentChanged(error)) {
        await refresh();
        setStale(true);
        return;
      }
      // 409 или потерянный ответ: счёт мог выставиться — карточка показывает, что есть на самом деле
      if (error instanceof ApiError) void refresh();
      setConfirming(false);
      const reason = issueReason(error);
      setFailure(reason);
      setLost(token !== null && statusReason(error) === "unavailable");
      setWho(reason === "forbidden" ? whoCanSentence(tc, error) : null);
      setMissing(reason === "bank_details_required" ? missingRequisites(error) : []);
    },
  });
  const noBank = !card.bank_details_ready;
  const window = confirming ? (
    <DocumentOutbox
      reference={`invoice:${String(card.id)}`}
      queryKey={getGetPaymentSendWindowQueryKey(card.id)}
      load={() => getPaymentSendWindow(card.id)}
      title={(data) =>
        tui(
          data && !data.reaches_nobody
            ? "outbox.title.invoiceDraft"
            : "outbox.title.invoiceIssueOnly",
        )
      }
      pdf={tui("outbox.pdfOnIssue")}
      loading={issue.isPending}
      stale={stale}
      fact={fact}
      onStale={() => {
        void refresh();
      }}
      onReopen={
        card.status === "draft"
          ? () => {
              setStale(false);
            }
          : undefined
      }
      onOk={(token) => {
        issue.mutate(token);
      }}
      onIssueOnly={() => {
        issue.mutate(null);
      }}
      onCancel={() => {
        setConfirming(false);
      }}
    />
  ) : null;
  if (card.status !== "draft") return window;
  return (
    <form
      className={`pf-dec pf-dec--${variant} pf-fp-column`}
      aria-label={t("issue.name")}
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        if (!issue.isPending && !noBank) setConfirming(true);
      }}
    >
      <p className="pf-hint">{t("issue.lead", { number: card.number })}</p>
      {/* D26G-6: реквизитов нет — сказано до клика, кнопка неактивна (ERP всё равно откажет) */}
      {noBank ? <BankDetailsNotice /> : null}
      {failure === "bank_details_required" && missing.length > 0 ? (
        <MissingRequisites missing={missing} />
      ) : (
        <ErrorNote
          message={
            failure
              ? lost
                ? t("send.answerLost")
                : [t(`issue.reasons.${failure}`), who].filter(Boolean).join(" ")
              : null
          }
        />
      )}
      <div className="pf-dec-actions">
        <ActionRow>
          <Button type="primary" htmlType="submit" loading={issue.isPending} disabled={noBank}>
            {t("issue.submit")}
          </Button>
        </ActionRow>
      </div>
      {window}
    </form>
  );
}
