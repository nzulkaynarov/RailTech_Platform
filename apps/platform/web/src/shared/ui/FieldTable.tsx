import type { ReactNode } from "react";

import "./field-table.css";

export interface FieldColumn<Row> {
  id: string;
  header: string;
  cell: (row: Row) => ReactNode;
}

/**
 * Таблица «поле — значения» без усечения и без горизонтальной прокрутки: на широком месте — таблица с переносом текста,
 * в узком (боковое окно, телефон, ≤ 720 px по ширине самого блока) каждое поле — стопкой: название, под ним значения с подписями.
 * Первая колонка — название поля.
 */
export function FieldTable<Row>({
  caption,
  columns,
  rows,
  rowKey,
  testId,
}: {
  caption: string;
  columns: FieldColumn<Row>[];
  rows: readonly Row[];
  rowKey: (row: Row) => string;
  testId?: string;
}) {
  const [first, ...rest] = columns;
  if (!first) return null;
  return (
    <div className="pf-ft" data-testid={testId}>
      <table className="pf-ft-table">
        <caption className="pf-ft-caption">{caption}</caption>
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column.id} scope="col">
                {column.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={rowKey(row)}>
              <th scope="row">{first.cell(row)}</th>
              {rest.map((column) => (
                <td key={column.id} data-label={column.header}>
                  {column.cell(row)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
