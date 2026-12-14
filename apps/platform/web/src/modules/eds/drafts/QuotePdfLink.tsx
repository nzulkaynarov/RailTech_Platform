import { useTranslation } from "react-i18next";

import { FileLinks } from "../projects/FileLinks";
import { quotePdfUrl } from "./api";

/** «Открыть PDF» КП: отправленное — файл, ушедший клиенту; неотправленное — текущая отрисовка с пометкой «Проект». Файл и «ещё готовится» — как у счёта проекта (`FileLinks`). */
export function QuotePdfLink({ quoteId, number }: { quoteId: string; number: string }) {
  const { t } = useTranslation("quotes");
  return (
    <FileLinks
      items={[{ url: quotePdfUrl(quoteId), label: t("card.pdf.open"), name: `${number}.pdf` }]}
    />
  );
}
