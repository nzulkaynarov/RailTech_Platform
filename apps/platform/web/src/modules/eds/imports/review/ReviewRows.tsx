import { useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Input, Select } from "antd";
import { useContext, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { actionReason } from "../../../../shared/api/actionError";
import type {
  ImportCheckRow,
  ImportReview,
  ImportReviewRow,
} from "../../../../shared/api/generated/model";
import {
  getGetImportReviewQueryKey,
  useAcceptImportProposals,
  useAddImportRow,
  useDeleteImportRow,
  useEditImportRow,
} from "../../../../shared/api/generated/platform-bff";
import { DataTable, type DataColumn } from "../../../../shared/ui/DataTable/DataTable";
import { CrossIcon } from "../../../../shared/ui/icons";
import { StatusTag } from "../../../../shared/ui/StatusTag";
import { CheckNotes, useCheckNote, useReasonText } from "./CheckNotes";
import {
  COLUMNS,
  PRICE_LIST,
  REQUEST,
  type ReviewColumn,
  cellText,
  newRowValues,
  problemField,
} from "./reviewModel";

/** Сколько строк добавляет «Ещё N»: ERP отдаёт строки страницами (в импорте их до 5000) */
const PAGE = 100;

/**
 * Поле значения строки: правится на месте и сохраняется при уходе из поля или Enter, если значение изменилось.
 * Отметка ячейки — класс и слово рядом (цвет сам не несёт смысла): из документа, предложено, проверка не сошлась.
 */
function CellInput({
  review,
  row,
  field,
  label,
  mark,
  numeric,
  multiline,
  onSaved,
  onProblem,
}: {
  review: ImportReview;
  row: ImportReviewRow;
  field: string;
  label: string;
  mark: "document" | "proposed" | "doubt";
  numeric?: boolean;
  multiline?: boolean;
  onSaved: () => void;
  onProblem: (text: string) => void;
}) {
  const { t } = useTranslation("imports");
  const edit = useEditImportRow();
  const text = cellText(row, field);
  if (!review.editable) return <span className={`pf-rv-cell pf-rv-${mark}`}>{text || "—"}</span>;
  const commit = (next: string) => {
    if (next.trim() === text.trim()) return;
    edit.mutate(
      { id: review.import_id, row: row.id, data: { values: { [field]: next } } },
      {
        onSuccess: onSaved,
        onError: (error) => {
          onProblem(actionReason(t, error, "imports"));
        },
      },
    );
  };
  const common = {
    key: `${row.id}:${field}:${text}`,
    className: `pf-rv-input pf-rv-${mark}`,
    defaultValue: text,
    title: text, // длинное значение читается целиком, не только в пределах поля
    "aria-label": `${label}, ${t("review.rowN", { n: row.position })}`,
  };
  const onBlur = (event: { target: { value: string } }) => {
    commit(event.target.value);
  };
  return multiline ? (
    <Input.TextArea
      {...common}
      autoSize={{ minRows: 1, maxRows: 4 }}
      onBlur={onBlur}
      onPressEnter={(event) => {
        event.preventDefault();
        event.currentTarget.blur();
      }}
    />
  ) : (
    <Input
      {...common}
      inputMode={numeric ? "decimal" : "text"}
      onBlur={onBlur}
      onPressEnter={(event) => {
        event.currentTarget.blur();
      }}
    />
  );
}

/**
 * Единица строки заявки: код справочника, выбранный из списка (не вписанный). Под выбором — как написано в документе;
 * пока кода нет, строка «не сошлась» и заявка не создаётся.
 */
function UnitCell({
  review,
  row,
  mark,
  onSaved,
  onProblem,
}: {
  review: ImportReview;
  row: ImportReviewRow;
  mark: "document" | "proposed" | "doubt";
  onSaved: () => void;
  onProblem: (text: string) => void;
}) {
  const { t } = useTranslation("imports");
  const edit = useEditImportRow();
  const written = cellText(row, "unit");
  const options = (review.request?.units ?? []).map((unit) => ({
    value: unit.code,
    label: unit.label,
  }));
  return (
    <>
      {review.editable ? (
        <Select
          className="pf-rv-unit"
          {...(mark === "doubt" ? { status: "warning" as const } : {})}
          showSearch
          optionFilterProp="label"
          placeholder={t("review.unitPick")}
          aria-label={`${t("review.columns.request.unit")}, ${t("review.rowN", { n: row.position })}`}
          value={row.unit?.code}
          options={options}
          loading={edit.isPending}
          onChange={(code: string) => {
            edit.mutate(
              { id: review.import_id, row: row.id, data: { values: { unit_code: code } } },
              {
                onSuccess: onSaved,
                onError: (error) => {
                  onProblem(actionReason(t, error, "imports"));
                },
              },
            );
          }}
        />
      ) : (
        <span className={`pf-rv-cell pf-rv-${mark}`}>{row.unit?.label ?? "—"}</span>
      )}
      {written ? (
        <span className="pf-rv-note">{t("review.unitInDocument", { text: written })}</span>
      ) : null}
    </>
  );
}

/** Причина строки, которую проверка до записи уже назвала своими словами, второй раз не повторяется. */
const COVERED_BY: Record<string, string> = {
  price_invalid: "PRICE_",
  quantity_invalid: "QUANTITY_",
  name_missing: "NAME_",
};
function coveredByCheck(code: string, errors: readonly string[]): boolean {
  const prefix = COVERED_BY[code];
  return prefix !== undefined && errors.some((message) => message.startsWith(prefix));
}

function Marks({
  row,
  onAccept,
}: {
  row: ImportReviewRow;
  /** Принять предложение этой строки; нет — только слово (просмотр) */
  onAccept?: (row: ImportReviewRow) => void;
}) {
  const { t } = useTranslation("imports");
  const note = useCheckNote(row.id);
  const reason = useReasonText();
  return (
    <>
      {note?.errors.map((message) => (
        <span className="pf-rv-note pf-rv-problem" key={`e-${message}`} data-check="error">
          {t("review.rowErrorLabel")}: {reason(message)}
        </span>
      ))}
      {note?.warnings.map((message) => (
        <span className="pf-rv-note" key={`w-${message}`} data-check="warning">
          {t("review.rowWarningLabel")}: {reason(message)}
        </span>
      ))}
      {row.origin === "proposed" && onAccept ? (
        <span className="pf-rv-note">
          <span>
            {row.accepted ? t("review.marks.proposedAccepted") : t("review.marks.proposed")}
          </span>
          {!row.accepted ? (
            <>
              {" · "}
              <Button
                type="link"
                className="pf-rv-link"
                aria-label={t("review.acceptOneRow", { n: row.position })}
                onClick={() => {
                  onAccept(row);
                }}
              >
                {t("review.acceptOne")}
              </Button>
            </>
          ) : null}
        </span>
      ) : null}
      {row.origin === "manual" ? (
        <span className="pf-rv-note">{t("review.marks.manual")}</span>
      ) : null}
      {row.problems
        .filter((code) => !coveredByCheck(code, note?.errors ?? []))
        .map((code) => (
          <span className="pf-rv-note pf-rv-problem" key={code} data-problem={code}>
            {t(`review.problems.${code}`, { defaultValue: t("review.problems.unknown") })}
          </span>
        ))}
    </>
  );
}

/** Whether `Marks` has anything to say about the row: an empty remark row is not drawn. */
function hasMarks(
  row: ImportReviewRow,
  note: ImportCheckRow | undefined,
  editable: boolean,
): boolean {
  return (
    (note?.errors.length ?? 0) + (note?.warnings.length ?? 0) > 0 ||
    (row.origin === "proposed" && editable) ||
    row.origin === "manual" ||
    row.problems.some((code) => !coveredByCheck(code, note?.errors ?? []))
  );
}

function MatchCell({
  row,
  editable,
  onCompare,
}: {
  row: ImportReviewRow;
  editable: boolean;
  onCompare: (row: ImportReviewRow, productId: number) => void;
}) {
  const { t } = useTranslation("imports");
  const match = row.match;
  if (!match) return null;
  if (match.status === "exists" && match.product) {
    return (
      <>
        <StatusTag tone="green">{t("review.match.exists")}</StatusTag>
        <span className="pf-rv-note">
          <Link className="pf-focusable" to={`/erp/catalog?item=${String(match.product.id)}`}>
            {match.product.name}
          </Link>
          {" · "}
          {t("review.match.priceToCard")}
        </span>
      </>
    );
  }
  // завершённый и отменённый импорт: «Новая» и «Похоже» уже ничего не значат, остаётся только «Уже есть» со ссылкой
  if (!editable) return null;
  const similar = match.similar[0];
  if (similar) {
    return (
      <>
        <StatusTag tone="blue">{t("review.match.similar")}</StatusTag>
        <span className="pf-rv-note">
          {similar.name}
          {" · "}
          <Button
            type="link"
            className="pf-rv-link"
            onClick={() => {
              onCompare(row, similar.id);
            }}
          >
            {t("review.match.compare")}
          </Button>
        </span>
      </>
    );
  }
  return <StatusTag tone="default">{t("review.match.new")}</StatusTag>;
}

/**
 * Строки проверки (доска 151, 153): столбцы по типу (`COLUMNS`), правка на месте, «В каталоге» у прайса, удаление
 * строки, «Добавить строку» и «Ещё N». Таблицу даёт `DataTable`, отметки — слова и подчёркивание ячейки.
 */
export function ReviewRows({
  review,
  onCompare,
  onMore,
}: {
  review: ImportReview;
  onCompare: (row: ImportReviewRow, productId: number) => void;
  /** Попросить у ERP больше строк: `count` — сколько всего показать */
  onMore: (count: number) => void;
}) {
  const { t } = useTranslation("imports");
  const queryClient = useQueryClient();
  const notes = useContext(CheckNotes);
  const add = useAddImportRow();
  const accept = useAcceptImportProposals();
  const remove = useDeleteImportRow();
  const [problem, setProblem] = useState<string | null>(null);
  const type = review.type.code;
  const columns = COLUMNS[type ?? ""];
  if (!columns) return <p className="pf-hint">{t("review.pickType")}</p>;

  const refresh = () => {
    setProblem(null);
    void queryClient.invalidateQueries({ queryKey: getGetImportReviewQueryKey(review.import_id) });
  };
  const markOf = (row: ImportReviewRow, field: string): "document" | "proposed" | "doubt" =>
    row.problems.some((code) => problemField(type, code) === field)
      ? "doubt"
      : row.origin === "proposed" && review.editable
        ? "proposed"
        : "document";

  const acceptRow = (row: ImportReviewRow) => {
    accept.mutate(
      { id: review.import_id, data: { row_ids: [row.id] } },
      {
        onSuccess: refresh,
        onError: (error) => {
          setProblem(actionReason(t, error, "imports"));
        },
      },
    );
  };

  const fieldCell = (row: ImportReviewRow, column: ReviewColumn, field: string, label: string) => (
    <CellInput
      review={review}
      row={row}
      field={field}
      label={label}
      mark={markOf(row, field)}
      {...(column.numeric ? { numeric: true } : {})}
      {...(column.key === "name" ? { multiline: true } : {})}
      onSaved={refresh}
      onProblem={setProblem}
    />
  );

  const dataColumns: DataColumn<ImportReviewRow>[] = columns.map((column) => ({
    id: column.key,
    // A two-field column (manufacturer + article) names both fields in its header; the inputs keep their own labels.
    header: t([
      `review.columns.${type ?? ""}.${column.key}Header`,
      `review.columns.${type ?? ""}.${column.key}`,
    ]),
    width: column.key === "name" ? null : column.key === "price" ? 150 : column.numeric ? 110 : 190,
    ...(column.key === "name" ? { minWidth: 220 } : {}),
    ...(column.numeric ? { numeric: true } : {}),
    cell: (row: ImportReviewRow) => (
      <>
        {column.key === "unit" && type === REQUEST ? (
          <UnitCell
            review={review}
            row={row}
            mark={markOf(row, "unit")}
            onSaved={refresh}
            onProblem={setProblem}
          />
        ) : (
          column.fields.map((field, index) => (
            <div key={field} className={index > 0 ? "pf-rv-second" : undefined}>
              {fieldCell(
                row,
                column,
                field,
                t(`review.columns.${type ?? ""}.${column.key}${index > 0 ? "Second" : ""}`),
              )}
              {column.key === "price" && row.problems.includes("price_invalid") ? (
                // значение, которое не число («договорная»), видно целиком и с причиной, а не обрезанным в поле
                <span className="pf-rv-note pf-rv-problem" data-testid="price-value-note">
                  {t("review.priceValue", { value: cellText(row, field) })}
                </span>
              ) : null}
            </div>
          ))
        )}
      </>
    ),
  }));
  if (type === PRICE_LIST) {
    dataColumns.push({
      id: "match",
      header: t("review.columns.price_list.match"),
      width: 240,
      cell: (row) => <MatchCell row={row} editable={review.editable} onCompare={onCompare} />,
    });
  }
  if (review.editable) {
    dataColumns.push({
      id: "remove",
      header: t("review.columns.remove"),
      headerHidden: true,
      width: 48,
      cell: (row) => (
        <Button
          type="text"
          icon={<CrossIcon />}
          aria-label={t("review.removeRow", { n: row.position })}
          loading={remove.isPending && remove.variables.row === row.id}
          onClick={() => {
            remove.mutate(
              { id: review.import_id, row: row.id },
              {
                onSuccess: refresh,
                onError: (error) => {
                  setProblem(actionReason(t, error, "imports"));
                },
              },
            );
          }}
        />
      ),
    });
  }

  const rows = review.rows;
  const rest = review.counts.rows - rows.length;
  return (
    <section className="pf-rv-rows" aria-label={t("review.rowsLabel")}>
      {review.counts.rows === 0 ? (
        <p className="pf-hint">{t("review.noRows")}</p>
      ) : (
        <DataTable
          tableId={`eds.import.review.${type ?? ""}`}
          caption={t("review.rowsLabel")}
          scrollLabel={t("review.rowsLabel")}
          className="pf-rv-table"
          columns={dataColumns}
          rows={rows}
          rowKey={(row) => row.id}
          rowNote={(row) =>
            hasMarks(row, notes.get(row.id), review.editable) ? (
              <Marks row={row} {...(review.editable ? { onAccept: acceptRow } : {})} />
            ) : null
          }
        />
      )}
      {rest > 0 ? (
        <Button
          type="link"
          onClick={() => {
            onMore(rows.length + PAGE);
          }}
        >
          {t("review.more", { count: rest })}
        </Button>
      ) : null}
      {review.editable ? (
        <Button
          loading={add.isPending}
          onClick={() => {
            add.mutate(
              { id: review.import_id, data: { values: newRowValues(type) } },
              {
                onSuccess: () => {
                  onMore(review.counts.rows + 1);
                  refresh();
                },
                onError: (error) => {
                  setProblem(actionReason(t, error, "imports"));
                },
              },
            );
          }}
        >
          {t("review.addRow")}
        </Button>
      ) : null}
      {problem ? <Alert type="error" showIcon={false} message={problem} role="alert" /> : null}
    </section>
  );
}
