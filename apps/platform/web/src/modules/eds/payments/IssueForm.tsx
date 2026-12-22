import { useMutation, useQueryClient } from "@tanstack/react-query";
import { App, Button } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { statusReason } from "../../../shared/api/actionError";
import { ApiError } from "../../../shared/api/errors";
import type { PaymentCard } from "../../../shared/api/generated/model";
import {
  getGetPaymentQueryKey,
  getGetPaymentSendWindowQueryKey,
  getPaymentSendWindow,
  issuePayment,
} from "../../../shared/api/generated/platform-bff";
import { DocumentOutbox } from "../../../shared/ui/DocumentOutbox";
import { ErrorNote } from "../../../shared/ui/FormParts";
import { errorReason, useRefreshPayments } from "./api";
import { BankDetailsNotice } from "./BankDetailsNotice";
import { MissingRequisites } from "./MissingRequisites";
import { type Requisite, missingRequisites } from "./requisites";

/** Причины отказа «Выставить счёт» словарным ключом (`payments:issue.reasons.*`). */
type IssueReason =
  | "already_issued"
  | "bank_details_required"
  | "send_confirmation_required"
  | "send_window_stale"
  | "send_not_available"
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
      reason === "send_not_available"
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
}: {
  card: PaymentCard;
  variant?: "panel" | "sheet";
  onDone?: (() => void) | undefined;
}) {
  const { t } = useTranslation("payments");
  const { t: tui } = useTranslation("ui");
  const { message } = App.useApp();
  const client = useQueryClient();
  const refresh = useRefreshPayments();
  const [failure, setFailure] = useState<IssueReason | null>(null);
  const [missing, setMissing] = useState<Requisite[]>([]);
  const [confirming, setConfirming] = useState(false);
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
      void message.success(t("issue.done", { number: next.number }));
      onDone?.();
    },
    onError: (error) => {
      setConfirming(false);
      const reason = issueReason(error);
      // 409: счёт мог выставиться, а отправка отказать, — карточка перечитывается и показывает, что есть на самом деле
      if (reason === "already_issued" || error instanceof ApiError) void refresh();
      setFailure(reason);
      setMissing(reason === "bank_details_required" ? missingRequisites(error) : []);
    },
  });
  const noBank = !card.bank_details_ready;
  return (
    <form
      className={`pf-dec pf-dec--${variant}`}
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
        <ErrorNote message={failure ? t(`issue.reasons.${failure}`) : null} />
      )}
      <div className="pf-dec-actions">
        <Button type="primary" htmlType="submit" block loading={issue.isPending} disabled={noBank}>
          {t("issue.submit")}
        </Button>
      </div>
      {confirming ? (
        <DocumentOutbox
          queryKey={getGetPaymentSendWindowQueryKey(card.id)}
          load={() => getPaymentSendWindow(card.id)}
          title={() => tui("outbox.title.invoiceDraft")}
          pdf={tui("outbox.pdfOnIssue")}
          loading={issue.isPending}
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
      ) : null}
    </form>
  );
}
