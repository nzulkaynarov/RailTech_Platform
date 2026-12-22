import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Button } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { statusReason } from "../../../shared/api/actionError";
import { ApiError } from "../../../shared/api/errors";
import type { PaymentCard } from "../../../shared/api/generated/model";
import {
  getGetPaymentQueryKey,
  getGetPaymentSendWindowQueryKey,
  getPaymentSendWindow,
  sendPayment,
} from "../../../shared/api/generated/platform-bff";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { DocumentOutbox } from "../../../shared/ui/DocumentOutbox";
import { ErrorNote } from "../../../shared/ui/FormParts";
import { canSee } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { fileUrl } from "../projects/api";
import { FileLinks } from "../projects/FileLinks";
import { errorReason, useRefreshPayments } from "./api";

/**
 * «Отправить клиенту» выставленного счёта (OUTBOX): письмо, ссылка и PDF уходят только из общего окна «Отправка», кнопка
 * открывает его. Выставленный счёт можно отправить повторно — тем же окном.
 */
export function SendInvoiceForm({ card }: { card: PaymentCard }) {
  const { t } = useTranslation("payments");
  const { t: tui } = useTranslation("ui");
  const notify = useNotify();
  const client = useQueryClient();
  const { me } = useAuth();
  const refresh = useRefreshPayments();
  const [confirming, setConfirming] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const send = useMutation({
    mutationFn: (token: string) => sendPayment(card.id, { send_token: token }),
    onSuccess: (next) => {
      setConfirming(false);
      setFailure(null);
      client.setQueryData(getGetPaymentQueryKey(card.id), next);
      void refresh();
      notify.success(t("send.done", { number: next.number }));
    },
    onError: (error) => {
      const reason = error instanceof ApiError ? errorReason(error) : null;
      setFailure(
        reason === "send_window_stale" ||
          reason === "send_confirmation_required" ||
          reason === "send_not_available"
          ? t(`issue.reasons.${reason}`)
          : statusReason(error) === "forbidden"
            ? t("issue.reasons.forbidden")
            : t("send.failed"),
      );
    },
  });
  return (
    <form
      className="pf-dec pf-dec--panel"
      aria-label={t("send.name")}
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        setFailure(null);
        setConfirming(true);
      }}
    >
      <p className="pf-hint">{t("send.lead", { number: card.number })}</p>
      <ErrorNote message={confirming ? null : failure} />
      <div className="pf-dec-actions">
        <Button type="default" htmlType="submit" block>
          {t("send.submit")}
        </Button>
      </div>
      {confirming ? (
        <DocumentOutbox
          queryKey={getGetPaymentSendWindowQueryKey(card.id)}
          load={() => getPaymentSendWindow(card.id)}
          title={(window) => tui("outbox.title.invoice", { number: window?.number ?? card.number })}
          pdf={
            card.has_pdf && canSee(me, { resource: "eds.projects" }) ? (
              <FileLinks
                items={[
                  {
                    url: fileUrl(card.project_number, "invoice", card.id, "pdf"),
                    label: t("send.openPdf"),
                    name: `${card.number}.pdf`,
                  },
                ]}
              />
            ) : card.has_pdf ? (
              tui("outbox.pdfAttached")
            ) : (
              tui("outbox.pdfOnIssue")
            )
          }
          loading={send.isPending}
          error={failure}
          onOk={(token) => {
            setFailure(null);
            send.mutate(token);
          }}
          onCancel={() => {
            setConfirming(false);
            setFailure(null);
          }}
        />
      ) : null}
    </form>
  );
}
