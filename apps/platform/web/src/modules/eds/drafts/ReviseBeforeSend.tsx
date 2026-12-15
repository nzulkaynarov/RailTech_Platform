import { Button } from "antd";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router";

import type { QuoteApprovalCard } from "../../../shared/api/generated/model";
import { useReviseCalcQuote } from "../../../shared/api/generated/platform-bff";
import { ApiError } from "../../../shared/api/errors";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { useRefreshApprovals } from "../decision/errors";

/** Текст отказа BFF словами (`message`), иначе — общий сбой. */
function failureText(error: unknown): string | null {
  return error instanceof ApiError ? error.message : null;
}

/**
 * «Исправить» (REVISE-BEFORE-SEND): КП одобрено директором и клиенту ещё не уходило — одно нажатие открывает
 * черновик версии +1 в расчёте заявки, без окна подтверждения: КП ещё наше, одобренная версия остаётся в истории.
 * Право и состояние решает ERP; отправленное КП правится через «Отозвать и исправить».
 */
export function ReviseBeforeSend({ quote }: { quote: QuoteApprovalCard }) {
  const { t } = useTranslation("quotes");
  const notify = useNotify();
  const navigate = useNavigate();
  const refresh = useRefreshApprovals();
  const number = quote.request?.number;
  const quoteId = quote.erp_quote_id;
  const revise = useReviseCalcQuote({
    mutation: {
      onSuccess: (sheet) => {
        void refresh();
        notify.success(t("card.revise.done", { version: sheet.quote?.version ?? "" }));
        if (number) void navigate(`/erp/calc/${encodeURIComponent(number)}`);
      },
      onError: (error) => {
        void refresh();
        notify.error(
          t("card.revise.failed", {
            reason: failureText(error) ?? t("card.delivery.reason.send_failed"),
          }),
        );
      },
    },
  });
  if (!quote.can_revise_before_send || !number) return null;
  return (
    <div className="pf-dec-actions">
      <Button
        // без id КП ERP не сверит версию: править можно только то, что видит карточка
        disabled={quoteId == null}
        loading={revise.isPending}
        onClick={() => {
          if (quoteId == null) return;
          revise.mutate({ number: encodeURIComponent(number), data: { quote_id: quoteId } });
        }}
      >
        {t("card.revise.button")}
      </Button>
    </div>
  );
}
