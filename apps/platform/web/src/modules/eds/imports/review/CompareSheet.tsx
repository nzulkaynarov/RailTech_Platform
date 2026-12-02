import { useTranslation } from "react-i18next";

import type { ImportCompareField } from "../../../../shared/api/generated/model";
import { DataTable, type DataColumn } from "../../../../shared/ui/DataTable/DataTable";

import { useCompareImportRow } from "../../../../shared/api/generated/platform-bff";
import { QueryState } from "../../../../shared/ui/FormParts";
import { FormSheet } from "../../../../shared/ui/FormSheet";

/**
 * «Сравнить» (ADR-0034 §3, доска 151): значения строки и похожей карточки по полям, расходящиеся помечены словом.
 * Решения здесь нет — «та же или новая» не хранится (следующий срез); окно только показывает различия.
 */
export function CompareSheet({
  importId,
  rowId,
  productId,
  onClose,
}: {
  importId: string;
  rowId: string;
  productId: number;
  onClose: () => void;
}) {
  const { t } = useTranslation("imports");
  const query = useCompareImportRow(importId, rowId, { product_id: productId });
  const columns: DataColumn<ImportCompareField>[] = [
    {
      id: "field",
      header: t("review.compare.field"),
      width: 150,
      rowHeader: true,
      cell: (field) => t(`review.compare.fields.${field.field}`, { defaultValue: field.field }),
    },
    { id: "row", header: t("review.compare.row"), width: null, cell: (field) => field.row || "—" },
    {
      id: "card",
      header: t("review.compare.card"),
      width: null,
      cell: (field) => (
        <>
          {field.card || "—"}
          <span className="pf-rv-note">
            {field.differs ? t("review.compare.differs") : t("review.compare.same")}
          </span>
        </>
      ),
    },
  ];
  const labels = {
    retry: t("retry"),
    loadError: { title: t("review.compare.loadError"), text: t("loadError.text") },
    unavailable: { title: t("unavailable.title"), text: t("unavailable.text") },
    forbidden: { title: t("forbidden.title"), text: t("forbidden.text") },
  };
  return (
    <FormSheet title={t("review.compare.title")} readOnly onCancel={onClose}>
      <QueryState query={query} labels={labels} level={3} compact>
        {(data) => (
          <>
            <p className="pf-hint">
              {data.product.brand} {data.product.mpn} · {data.product.name}
            </p>
            <DataTable
              tableId="eds.import.compare"
              caption={t("review.compare.caption")}
              scrollLabel={t("review.compare.caption")}
              columns={columns}
              rows={data.fields}
              rowKey={(field) => field.field}
            />
          </>
        )}
      </QueryState>
    </FormSheet>
  );
}
