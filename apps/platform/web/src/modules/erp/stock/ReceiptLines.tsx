import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { useFormat } from "../../../shared/lib/useFormat";
import type { ItemRef, PersonRef } from "../../../shared/api/generated/model";
import { DataTable, type DataColumn } from "../../../shared/ui/DataTable/DataTable";
import { PersonRefCell } from "../../PersonRefCell";
import { ItemRefCell } from "../../ItemRefCell";
import { withUnit } from "./api";

interface ReceiptLine {
  order_line_id?: string;
  name: string;
  item: ItemRef | null;
  quantity: number;
  unit?: string;
  cell: string | null;
}

interface Receipt {
  id: string;
  received_at: string;
  received_by?: Pick<PersonRef, "id" | "name"> | null;
  supplier_doc?: string | null;
  /** Заказ и партнёр — в журнале склада, где приёмки разных заказов; на карточке заказа их нет */
  order_number?: string;
  order_path?: string;
  supplier?: string;
  lines: readonly ReceiptLine[];
}

/**
 * Приёмки таблицей (ЕД-4): позиция с миниатюрой и артикулом, количество с ячейкой в одной колонке; заказ, когда и кто
 * принял — один раз на приёмку. Общая для карточки заказа и вкладки «Приёмка».
 */
export function ReceiptTable({
  tableId,
  caption,
  scrollLabel,
  receipts,
  unitOf,
}: {
  tableId: string;
  caption: string;
  scrollLabel: string;
  receipts: readonly Receipt[];
  unitOf?: (line: ReceiptLine) => string | null | undefined;
}) {
  const { t } = useTranslation("stock");
  const { qty, activity } = useFormat();
  type Row = { key: string; receipt: Receipt; line: ReceiptLine };
  const rows: Row[] = receipts.flatMap((receipt) =>
    receipt.lines.map((line, index) => ({
      key: `${receipt.id}:${String(index)}`,
      receipt,
      line,
    })),
  );
  const ofOrders = receipts.some((receipt) => receipt.order_number !== undefined);
  const columns: DataColumn<Row>[] = [
    ...(ofOrders
      ? [
          {
            id: "order",
            header: t("receipts.columns.order"),
            width: 200,
            group: true,
            cell: ({ receipt }: Row) => (
              <>
                <Link className="pf-focusable pf-calc-number" to={receipt.order_path ?? ""}>
                  {receipt.order_number}
                </Link>
                <div className="pf-hint">{receipt.supplier}</div>
              </>
            ),
          },
        ]
      : []),
    {
      id: "position",
      header: t("order.lines.position"),
      width: null,
      wrap: true,
      cell: ({ line }) => <ItemRefCell item={line.item} name={line.name} />,
    },
    {
      id: "quantity",
      header: t("order.lines.received"),
      width: 152,
      numeric: true,
      cell: ({ line }) => (
        <span className="pf-cell-break">
          {withUnit(qty(line.quantity), line.unit || unitOf?.(line))}
          {line.cell ? ` (${line.cell})` : ""}
        </span>
      ),
    },
    {
      id: "date",
      header: t("order.receipts.columns.date"),
      width: 148,
      group: true,
      // в журнале склада колонок больше: при открытой боковой панели дата уходит под заказ вслед за «Кто принял»
      priority: ofOrders ? 1 : 0,
      fold: true,
      cell: ({ receipt }) => (
        <>
          <span className="pf-num">{activity(receipt.received_at)}</span>
          {receipt.supplier_doc ? (
            <div className="pf-hint">{t("order.receipts.doc", { doc: receipt.supplier_doc })}</div>
          ) : null}
        </>
      ),
    },
    {
      id: "who",
      header: t("order.receipts.columns.who"),
      width: 212,
      group: true,
      person: true,
      priority: 2,
      fold: true,
      cell: ({ receipt }) =>
        receipt.received_by ? (
          <PersonRefCell person={receipt.received_by} caption={null} />
        ) : (
          <span className="pf-hint">—</span>
        ),
    },
  ];
  return (
    <DataTable<Row>
      tableId={tableId}
      caption={caption}
      scrollLabel={scrollLabel}
      flexMin={240}
      columns={columns}
      rows={rows}
      rowKey={(row) => row.key}
      groupBy={(row) => row.receipt.id}
      toolsTarget={null}
      cards
    />
  );
}
