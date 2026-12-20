import { useReasonOf } from "../../../shared/api/actionError";
import { Alert, App, Button } from "antd";
import { useTranslation } from "react-i18next";

import type { CalcSheet } from "../../../shared/api/generated/model";
import { useNewCalcQuoteVersion } from "../../../shared/api/generated/platform-bff";
import { holderNames } from "../../../features/capabilities/holders";
import { calcRef, useApplySheet } from "./api";
import { CloseRequestButton } from "./CloseRequest";

/**
 * Клиент отклонил КП (SPEC-v3 §3.3, D26G-3): причина клиента и решение менеджера — «Новая версия КП» (расчёт снова
 * открывается черновиком версии +1) или «Отказ по заявке» с причиной. Действия — только при `quote.can_revise`.
 */
export function ClientRejection({ sheet }: { sheet: CalcSheet }) {
  const { t } = useTranslation("calc");
  const { t: tc } = useTranslation("capabilities");
  const { message } = App.useApp();
  const apply = useApplySheet();
  const errorText = useReasonOf("calc");
  const revise = useNewCalcQuoteVersion({
    mutation: {
      onSuccess: (next) => {
        apply(next);
        void message.success(
          t("rejection.newVersion.done", { version: next.quote?.version ?? "" }),
        );
      },
      onError: (error) => {
        void message.error(errorText(error));
      },
    },
  });
  const quote = sheet.quote;
  if (!quote) return null;
  const closed = sheet.step === "LOST";
  const reason = quote.reject_reason;
  return (
    <Alert
      type="info"
      showIcon
      message={
        reason
          ? t("rejection.client", { number: quote.number ?? "", version: quote.version, reason })
          : t("rejection.clientNoReason", { number: quote.number ?? "", version: quote.version })
      }
      description={
        closed ? (
          t("rejection.closed")
        ) : quote.can_revise ? (
          <div className="pf-calc-stack">
            <p>{t("rejection.choose")}</p>
            <div className="pf-calc-row">
              <Button
                type="primary"
                loading={revise.isPending}
                onClick={() => {
                  revise.mutate({ number: calcRef(sheet.number) });
                }}
              >
                {t("rejection.newVersion.button")}
              </Button>
              <CloseRequestButton target={sheet} afterClientRejection />
            </div>
          </div>
        ) : quote.who_can_revise?.length ? (
          tc("denied.holders", { names: holderNames(t, quote.who_can_revise) })
        ) : (
          t("rejection.noRights")
        )
      }
    />
  );
}
