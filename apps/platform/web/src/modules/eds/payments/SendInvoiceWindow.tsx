import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { canSee } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { statusReason, whoCanSentence } from "../../../shared/api/actionError";
import { isDocumentChanged } from "../../../shared/api/documentChanged";
import { ApiError } from "../../../shared/api/errors";
import {
  getGetPaymentQueryKey,
  getGetPaymentSendWindowQueryKey,
  getPaymentSendWindow,
  sendPayment,
} from "../../../shared/api/generated/platform-bff";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { DocumentOutbox } from "../../../shared/ui/DocumentOutbox";
import { fileUrl } from "../projects/api";
import { FileLinks } from "../projects/FileLinks";
import { refreshClientLinks } from "../projects/useProjectMutations";
import { errorReason, useRefreshPayments } from "./api";
import { type InvoiceNow, useInvoiceFact } from "./SentState";

/**
 * Окно «Отправка» выставленного счёта — одно для листа счёта и карточки проекта. Держать его выше строки и формы: после
 * обновления карточки (счёт отменили) оно должно остаться и сказать об этом.
 */
export function SendInvoiceWindow({
  invoiceId,
  number,
  projectRef,
  hasPdf,
  invoice,
  onClose,
}: {
  invoiceId: number;
  number: string;
  /** Проект для ссылки на PDF */
  projectRef: string;
  hasPdf: boolean;
  /** Счёт из нынешней карточки; `null` — его там больше нет (отменён) */
  invoice: InvoiceNow | null;
  onClose: () => void;
}) {
  const { t } = useTranslation("payments");
  const { t: tui } = useTranslation("ui");
  const { t: tc } = useTranslation("capabilities");
  const notify = useNotify();
  const client = useQueryClient();
  const { me } = useAuth();
  const refresh = useRefreshPayments();
  const [failure, setFailure] = useState<string | null>(null);
  const [stale, setStale] = useState(false);
  const fact = useInvoiceFact()(invoice);
  const send = useMutation({
    mutationFn: (token: string) => sendPayment(invoiceId, { send_token: token }),
    onSuccess: (next) => {
      client.setQueryData(getGetPaymentQueryKey(invoiceId), next);
      void refresh();
      if (projectRef) refreshClientLinks(client, projectRef);
      notify.success(t("send.done", { number: next.number }));
      onClose();
    },
    // промис: пока карточка перечитывается, окно занято — и факт в нём уже нынешний
    onError: async (error) => {
      if (isDocumentChanged(error)) {
        await refresh();
        setStale(true);
        return;
      }
      // ответ мог потеряться после отправки: карточка за окном должна это показать
      void refresh();
      const reason = error instanceof ApiError ? errorReason(error) : null;
      setFailure(
        reason === "send_confirmation_required" ||
          reason === "send_no_recipients" ||
          reason === "send_link_failed"
          ? t(`issue.reasons.${reason}`)
          : statusReason(error) === "forbidden"
            ? [t("issue.reasons.forbidden"), whoCanSentence(tc, error)].filter(Boolean).join(" ")
            : statusReason(error) === "unavailable"
              ? t("send.answerLost")
              : t("send.failed"),
      );
    },
  });
  return (
    <DocumentOutbox
      reference={`invoice:${String(invoiceId)}`}
      queryKey={getGetPaymentSendWindowQueryKey(invoiceId)}
      load={() => getPaymentSendWindow(invoiceId)}
      title={(window) => tui("outbox.title.invoice", { number: window?.number ?? number })}
      pdf={
        hasPdf && canSee(me, { resource: "eds.projects" }) ? (
          <FileLinks
            items={[
              {
                url: fileUrl(projectRef, "invoice", invoiceId, "pdf"),
                label: t("send.openPdf"),
                name: `${number}.pdf`,
              },
            ]}
          />
        ) : hasPdf ? (
          tui("outbox.pdfAttached")
        ) : (
          tui("outbox.pdfOnIssue")
        )
      }
      loading={send.isPending}
      error={failure}
      stale={stale}
      fact={fact}
      onStale={() => {
        void refresh();
      }}
      onReopen={
        // уже у клиента или отменён — повторная отправка только кнопкой карточки, осознанно
        fact === undefined
          ? () => {
              setStale(false);
              setFailure(null);
            }
          : undefined
      }
      onOk={(token) => {
        setFailure(null);
        send.mutate(token);
      }}
      onCancel={onClose}
    />
  );
}
