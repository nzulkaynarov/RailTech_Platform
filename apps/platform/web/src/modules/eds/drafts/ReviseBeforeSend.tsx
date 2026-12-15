import { Button, Input } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router";

import type { QuoteApprovalCard } from "../../../shared/api/generated/model";
import { useReviseCalcQuote } from "../../../shared/api/generated/platform-bff";
import { ApiError } from "../../../shared/api/errors";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { Dialog } from "../../../shared/ui/Dialog";
import { ErrorNote, FormField } from "../../../shared/ui/FormParts";
import { useRefreshApprovals } from "../decision/errors";

/** Текст отказа BFF словами (`message`), иначе — общий сбой. */
function failureText(error: unknown): string | null {
  return error instanceof ApiError ? error.message : null;
}

/**
 * «Исправить» (REVISE-BEFORE-SEND): КП одобрено директором и клиенту ещё не уходило — открываем черновик версии +1.
 * Причина необязательна (внутренняя правка). Право и состояние решает ERP; отправленное КП правится через
 * «Отозвать и исправить».
 */
export function ReviseBeforeSend({ quote }: { quote: QuoteApprovalCard }) {
  const { t } = useTranslation("quotes");
  const [open, setOpen] = useState(false);
  if (!quote.can_revise_before_send || !quote.request) return null;
  const quoteId = quote.erp_quote_id;
  return (
    <div className="pf-dec-actions">
      <Button
        // без id КП ERP не сверит версию: править можно только то, что видит карточка
        disabled={quoteId == null}
        onClick={() => {
          setOpen(true);
        }}
      >
        {t("card.revise.button")}
      </Button>
      {open && quoteId != null ? (
        <ReviseDialog
          number={quote.request.number}
          quoteId={quoteId}
          onClose={() => {
            setOpen(false);
          }}
        />
      ) : null}
    </div>
  );
}

function ReviseDialog({
  number,
  quoteId,
  onClose,
}: {
  number: string;
  quoteId: number;
  onClose: () => void;
}) {
  const { t } = useTranslation("quotes");
  const notify = useNotify();
  const navigate = useNavigate();
  const refresh = useRefreshApprovals();
  const reasonId = useId();
  const [reason, setReason] = useState("");
  const [failure, setFailure] = useState<string | null>(null);
  const revise = useReviseCalcQuote({
    mutation: {
      onSuccess: (sheet) => {
        void refresh();
        notify.success(t("card.revise.done", { version: sheet.quote?.version ?? "" }));
        onClose();
        void navigate(`/erp/calc/${encodeURIComponent(number)}`);
      },
      onError: (error) => {
        void refresh();
        setFailure(
          t("card.revise.failed", {
            reason: failureText(error) ?? t("card.delivery.reason.send_failed"),
          }),
        );
      },
    },
  });
  const submit = () => {
    setFailure(null);
    const text = reason.trim();
    revise.mutate({
      number: encodeURIComponent(number),
      data: { quote_id: quoteId, ...(text ? { reason: text } : {}) },
    });
  };
  return (
    <Dialog
      open
      title={t("card.revise.title")}
      onCancel={onClose}
      footer={[
        <Button key="cancel" onClick={onClose}>
          {t("card.revise.cancel")}
        </Button>,
        <Button key="submit" type="primary" loading={revise.isPending} onClick={submit}>
          {t("card.revise.submit")}
        </Button>,
      ]}
    >
      <form
        className="pf-fp-form"
        aria-label={t("card.revise.title")}
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        <p className="pf-hint">{t("card.revise.consequence")}</p>
        <FormField id={reasonId} label={t("card.revise.reason")}>
          <Input.TextArea
            id={reasonId}
            rows={3}
            maxLength={2000}
            value={reason}
            onChange={(event) => {
              setReason(event.target.value);
            }}
          />
        </FormField>
        <ErrorNote message={failure} />
      </form>
    </Dialog>
  );
}
