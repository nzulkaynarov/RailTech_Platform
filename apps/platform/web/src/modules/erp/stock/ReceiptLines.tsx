import { useTranslation } from "react-i18next";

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
  cell: string | null;
}

/**
 * Строки принятой поставки (ЕД-4): позиция — миниатюра, название, наш артикул (`ItemRefCell`), справа количество и ячейка.
 * Общий вид для журнала приёмок склада и приёмок на экране заказа.
 */
export function ReceiptLines<L extends ReceiptLine>({
  lines,
  unitOf,
}: {
  lines: readonly L[];
  /** Единица измерения строки заказа, если известна */
  unitOf?: (line: L) => string | null | undefined;
}) {
  const { qty } = useFormat();
  return (
    <ul className="pf-stock-receipt-lines">
      {lines.map((l, index) => (
        <li key={`${l.name}:${String(index)}`}>
          <ItemRefCell item={l.item} name={l.name} />
          <span className="pf-hint pf-num">
            {withUnit(qty(l.quantity), unitOf?.(l))}
            {l.cell ? ` (${l.cell})` : ""}
          </span>
        </li>
      ))}
    </ul>
  );
}

interface Receipt {
  id: string;
  received_at: string;
  received_by?: Pick<PersonRef, "id" | "name"> | null;
  supplier_doc?: string | null;
  lines: readonly ReceiptLine[];
}

/**
 * Приёмки таблицей: позиция, количество в одной колонке, когда и кто принял — один раз на приёмку. Общая для карточки
 * заказа и вкладки «Приёмка».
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
  const columns: DataColumn<Row>[] = [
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
          {withUnit(qty(line.quantity), unitOf?.(line))}
          {line.cell ? ` (${line.cell})` : ""}
        </span>
      ),
    },
    {
      id: "date",
      header: t("order.receipts.columns.date"),
      width: 148,
      group: true,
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
      wrap: true,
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
      flexMin={168}
      columns={columns}
      rows={rows}
      rowKey={(row) => row.key}
      groupBy={(row) => row.receipt.id}
      toolsTarget={null}
      cards
    />
  );
}
