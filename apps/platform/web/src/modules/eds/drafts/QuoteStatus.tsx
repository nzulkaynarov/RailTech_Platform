import { useTranslation } from "react-i18next";

import type { QuoteApprovalCard } from "../../../shared/api/generated/model";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { DocumentStatusTag } from "../documents/status";

/**
 * Тег КП: то же слово, что в реестре и карточке проекта (LIST 80) — «На одобрении», «Одобрено», «Отправлено клиенту»….
 * Версию заменила более новая (D26G-2) — «Заменена версией N»: это история, решать по ней нечего.
 */
export function QuoteStatusTag({
  quote,
}: {
  quote: Pick<QuoteApprovalCard, "status" | "quote_state"> & { superseded_by?: number | null };
}) {
  if (quote.superseded_by) return <SupersededTag version={quote.superseded_by} />;
  return (
    <DocumentStatusTag kind="quote" status={quote.status} quoteState={quote.quote_state ?? null} />
  );
}

/** «Заменена версией N»: версия КП в истории, решать по ней нечего (D26G-2). */
export function SupersededTag({ version }: { version: number }) {
  const { t } = useTranslation("quotes");
  return <StatusTag tone="default">{t("superseded", { version })}</StatusTag>;
}
