import { useTranslation } from "react-i18next";

import { ApiError } from "../../../shared/api/errors";
import { FileLinks } from "../projects/FileLinks";
import { quotePdfUrl } from "./api";

const REASONS = ["below_cost", "fx_missing", "not_claimed"] as const;

/** «Открыть PDF» КП: отправленное — файл, ушедший клиенту; неотправленное — текущая отрисовка с пометкой «Проект». Файл и «ещё готовится» — как у счёта проекта (`FileLinks`); ERP не собирает PDF — причина словами. */
export function QuotePdfLink({ quoteId, number }: { quoteId: string; number: string }) {
  const { t } = useTranslation("quotes");
  const errorText = (error: unknown): string | undefined => {
    if (!(error instanceof ApiError) || error.status !== 409) return undefined;
    const reason = REASONS.find((r) => r === error.details["reason"]);
    return t(`card.pdf.reason.${reason ?? "other"}`);
  };
  return (
    <FileLinks
      items={[{ url: quotePdfUrl(quoteId), label: t("card.pdf.open"), name: `${number}.pdf` }]}
      errorText={errorText}
    />
  );
}
