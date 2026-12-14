import { Button, Input } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router";

import { useNotify } from "../../../shared/notify/NotifyProvider";
import type { QuoteApprovalCard } from "../../../shared/api/generated/model";
import { useWithdrawCalcQuote } from "../../../shared/api/generated/platform-bff";
import { ApiError } from "../../../shared/api/errors";
import { Dialog } from "../../../shared/ui/Dialog";
import { ErrorNote, FormField } from "../../../shared/ui/FormParts";
import { useRefreshApprovals } from "../decision/errors";

/** Текст отказа BFF: сообщение словами (`message`), иначе — общий сбой. */
function failureText(error: unknown): string | null {
  return error instanceof ApiError ? error.message : null;
}

/**
 * «Отозвать и исправить» (QUOTE-WITHDRAW-REVISE): отправленное КП, которое ждёт решения клиента, отзываем мы сами.
 * Причина обязательна; после успеха — расчёт заявки с черновиком новой версии. Право и состояние решает ERP.
 */
export function WithdrawQuote({ quote }: { quote: QuoteApprovalCard }) {
  const { t } = useTranslation("quotes");
  const [open, setOpen] = useState(false);
  if (!quote.client_decision?.can_withdraw || !quote.request) return null;
  const quoteId = quote.client_decision.erp_quote_id;
  return (
    <>
      <Button
        // без id КП ERP не сверит версию: отозвать можно только то, что видит карточка
        disabled={quoteId == null}
        onClick={() => {
          setOpen(true);
        }}
      >
        {t("card.withdraw.button")}
      </Button>
      {open && quoteId != null ? (
        <WithdrawDialog
          number={quote.request.number}
          quoteId={quoteId}
          onClose={() => {
            setOpen(false);
          }}
        />
      ) : null}
    </>
  );
}

function WithdrawDialog({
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
  const [touched, setTouched] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const withdraw = useWithdrawCalcQuote({
    mutation: {
      onSuccess: (sheet) => {
        void refresh();
        notify.success(t("card.withdraw.done", { version: sheet.quote?.version ?? "" }));
        onClose();
        void navigate(`/erp/calc/${encodeURIComponent(number)}`);
      },
      onError: (error) => {
        void refresh();
        setFailure(
          t("card.withdraw.failed", {
            reason: failureText(error) ?? t("card.delivery.reason.send_failed"),
          }),
        );
      },
    },
  });
  const empty = !reason.trim();
  const submit = () => {
    setTouched(true);
    if (empty) return;
    setFailure(null);
    withdraw.mutate({
      number: encodeURIComponent(number),
      data: { reason: reason.trim(), quote_id: quoteId },
    });
  };
  return (
    <Dialog
      open
      title={t("card.withdraw.title")}
      onCancel={onClose}
      footer={[
        <Button key="cancel" onClick={onClose}>
          {t("card.withdraw.cancel")}
        </Button>,
        <Button key="submit" type="primary" danger loading={withdraw.isPending} onClick={submit}>
          {t("card.withdraw.submit")}
        </Button>,
      ]}
    >
      <form
        className="pf-fp-form"
        aria-label={t("card.withdraw.title")}
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        <p className="pf-hint">{t("card.withdraw.consequence")}</p>
        <FormField
          id={reasonId}
          label={t("card.withdraw.reason")}
          hint={touched && empty ? t("card.withdraw.reasonRequired") : undefined}
        >
          <Input.TextArea
            id={reasonId}
            aria-required
            rows={3}
            maxLength={2000}
            status={touched && empty ? "error" : undefined}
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
