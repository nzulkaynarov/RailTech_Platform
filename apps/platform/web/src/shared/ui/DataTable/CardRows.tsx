import { Fragment, type ReactNode, useLayoutEffect, useRef } from "react";

import type { DataColumn } from "./DataTable";

/** Итоги таблицы: подпись и значения по `id` столбца. */
export interface TableTotals {
  label: ReactNode;
  cells: Readonly<Record<string, ReactNode>>;
}

/**
 * Строки таблицы на телефоне: карточка на строку (или на группу строк `groupBy`), у каждого значения — заголовок его
 * столбца. Первый столбец позиции стоит без подписи и на всю ширину; общие столбцы группы — один раз, сверху.
 */
export function CardRows<Row>({
  caption,
  columns,
  rows,
  rowKey,
  groupBy,
  totals,
}: {
  caption: string;
  columns: readonly DataColumn<Row>[];
  rows: readonly Row[];
  rowKey: (row: Row) => string;
  groupBy: ((row: Row) => string) | undefined;
  totals: TableTotals | undefined;
}) {
  // Значение «—» в карточке не строка: подпись без значения только удлиняет её (UI-LAYOUT-4)
  const list = useRef<HTMLUListElement>(null);
  useLayoutEffect(() => {
    for (const value of list.current?.querySelectorAll<HTMLElement>(
      "li:not(.pf-dt-card-totals) dd",
    ) ?? []) {
      const empty = value.textContent.trim() === "—";
      value.hidden = empty;
      const label = value.previousElementSibling;
      if (label instanceof HTMLElement) label.hidden = empty;
    }
  });
  const groups: { key: string; first: Row; rows: Row[] }[] = [];
  for (const row of rows) {
    const key = groupBy ? groupBy(row) : rowKey(row);
    const last = groups.at(-1);
    if (last?.key === key) last.rows.push(row);
    else groups.push({ key, first: row, rows: [row] });
  }
  const pairs = (row: Row, list: readonly DataColumn<Row>[], lead: boolean) => (
    <dl className="pf-dt-card-fields">
      {list.map((column, index) => {
        const value = column.cell(row);
        if (value === null) return null;
        const head = lead && index === 0;
        const label = head || column.headerHidden || column.cardPlain ? "pf-sr-only" : "pf-hint";
        // Первая строка карточки: название слева, статус и действие-значок справа
        const action = column.headerHidden === true && !head;
        const aside = lead && column.id === "status" && !head;
        const wide = head || column.headerHidden || column.cardWide || column.cardPlain;
        const value_ = [
          wide && !action ? "pf-dt-card-wide" : null,
          head ? "pf-dt-card-title" : null,
          aside ? "pf-dt-card-status" : null,
          action ? "pf-dt-card-action" : null,
        ]
          .filter(Boolean)
          .join(" ");
        return (
          <Fragment key={column.id}>
            <dt
              className={
                column.cardWide ? `${label} pf-dt-card-wide` : aside ? "pf-sr-only" : label
              }
            >
              {column.header}
            </dt>
            <dd className={value_ || undefined}>{value}</dd>
          </Fragment>
        );
      })}
    </dl>
  );
  const shared = columns.filter((column) => column.group);
  const own = columns
    .filter((column) => !column.group)
    .sort((a, b) => Number(b.lead ?? false) - Number(a.lead ?? false));
  return (
    <ul ref={list} className="pf-dt-cards" aria-label={caption}>
      {groups.map((group) => (
        <li key={group.key}>
          {shared.length > 0 ? pairs(group.first, shared, false) : null}
          {group.rows.map((row) => (
            <Fragment key={rowKey(row)}>{pairs(row, own, true)}</Fragment>
          ))}
        </li>
      ))}
      {totals ? (
        <li className="pf-dt-card-totals">
          <span>{totals.label}</span>
          <dl className="pf-dt-card-fields">
            {columns
              .filter((column) => column.id in totals.cells)
              .map((column) => (
                <Fragment key={column.id}>
                  <dt className="pf-hint">{column.header}</dt>
                  <dd>{totals.cells[column.id]}</dd>
                </Fragment>
              ))}
          </dl>
        </li>
      ) : null}
    </ul>
  );
}
