import { useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Select } from "antd";
import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import { Link, useLocation } from "react-router";

import { actionReason } from "../../../../shared/api/actionError";
import type { ImportReview } from "../../../../shared/api/generated/model";
import {
  getGetEdsImportQueryKey,
  getGetImportReviewQueryKey,
  useSetImportHeader,
} from "../../../../shared/api/generated/platform-bff";
import { DataTable } from "../../../../shared/ui/DataTable/DataTable";
import { localName } from "../../dictionaries";
import { importPath } from "../importPath";
import { useUnreadReason } from "../useUnreadReason";
import { useImportJob } from "./useImportJob";

/** Строка итога проверки и записи справочника (ERP `master_data.dictionary_file.report`). */
interface RowReport {
  line: number;
  code: string | null;
  name: string;
  action: "add" | "update" | "error";
  changes: { field: string; before: unknown; after: unknown }[];
  errors: { field: string; reason: string }[];
}

interface Report {
  added: number;
  updated: number;
  unchanged: number;
  failed: number;
  rows: RowReport[];
}

function num(value: unknown): number {
  return typeof value === "number" ? value : 0;
}

/** Итог ERP (`report` проверки или `result` записи) → типизированный вид; не тот вид — `null`. */
function reportOf(raw: Record<string, unknown> | null | undefined): Report | null {
  if (!raw || !Array.isArray(raw["rows"])) return null;
  return {
    added: num(raw["added"]),
    updated: num(raw["updated"]),
    unchanged: num(raw["unchanged"]),
    failed: num(raw["failed"]),
    rows: raw["rows"] as RowReport[],
  };
}

function shown(value: unknown, empty: string): string {
  if (value === null || value === undefined || value === "") return empty;
  if (typeof value === "boolean") return value ? "✓" : "✗";
  return typeof value === "string" || typeof value === "number"
    ? String(value)
    : JSON.stringify(value);
}

/**
 * Справочник в окне проверки (IMPORT-DICT-1, ADR-0034): вид справочника, проверка до записи («Добавится N, изменится M, без
 * изменений K» и «было → стало»), запись фоновой задачей и итог. Столбцы и названия полей — из описания вида у ERP.
 */
export function DictionaryReview({ review }: { review: ImportReview }) {
  const { t, i18n } = useTranslation("imports");
  const queryClient = useQueryClient();
  const reasonText = useUnreadReason();
  const location = useLocation();
  const given = (location.state as { dictionaryKind?: string } | null)?.dictionaryKind;
  const setHeader = useSetImportHeader();
  const check = useImportJob("check", review.import_id);
  const apply = useImportJob("apply", review.import_id);
  const dictionary = review.dictionary;
  const kind = dictionary?.kind ?? null;
  const open = review.editable;
  const importId = review.import_id;
  const runCheck = check.run;
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: getGetImportReviewQueryKey(importId) }),
      queryClient.invalidateQueries({ queryKey: getGetEdsImportQueryKey(importId) }),
      queryClient.invalidateQueries({
        predicate: (q) => String(q.queryKey[0]).startsWith("/api/v1/eds/imports"),
      }),
    ]);
  const chooseKind = (value: string) => {
    setHeader.mutate(
      { id: importId, data: { dictionary_kind: value } },
      { onSuccess: () => void refresh() },
    );
  };

  // вид, с которого открыли окно (экран справочников), подставляется сам: человек его уже выбрал
  const kinds = dictionary?.kinds;
  useEffect(() => {
    if (open && kind === null && given && kinds?.some((item) => item.kind === given)) {
      setHeader.mutate(
        { id: importId, data: { dictionary_kind: given } },
        { onSuccess: () => void refresh() },
      );
    }
    // подстановка один раз на открытие окна; refresh и setHeader — стабильные замыкания
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, kind, given, importId]);

  // проверка до записи идёт сама, как только известен вид
  useEffect(() => {
    if (open && kind !== null) runCheck(importId);
  }, [open, kind, importId, runCheck]);

  const doneApplied = apply.done !== null;
  useEffect(() => {
    if (doneApplied) {
      void refresh();
      // записанные значения видны в самом справочнике (его список и дерево категорий каталога)
      void queryClient.invalidateQueries({
        predicate: (q) =>
          String(q.queryKey[0]).startsWith("/api/v1/dictionaries") ||
          String(q.queryKey[0]).startsWith("/api/v1/admin/company/categories"),
      });
    }
    // перечитываем один раз на итог записи
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [doneApplied]);

  const checked = reportOf(check.done?.checked?.report);
  const written = reportOf(apply.done?.applied?.result ?? review.result);
  const report = open ? checked : (written ?? reportOf(review.result));
  const label = (key: string): string => {
    const column = dictionary?.columns.find((c) => c.key === key);
    return column?.name
      ? localName(column.name, i18n.language)
      : t(`dictionary.columns.${key}`, { defaultValue: key });
  };
  const cell = (value: unknown) => shown(value, t("dictionary.empty"));
  const detail = (row: RowReport): string => {
    if (row.action === "error") {
      return row.errors
        .map((e) =>
          t(`dictionary.reasons.${e.reason}`, {
            field: label(e.field),
            defaultValue: `${label(e.field)}: ${e.reason}`,
          }),
        )
        .join("; ");
    }
    return row.changes
      .map((c) =>
        row.action === "add"
          ? `${label(c.field)}: ${cell(c.after)}`
          : `${label(c.field)}: ${cell(c.before)} → ${cell(c.after)}`,
      )
      .join("; ");
  };
  const failure = apply.failed ?? (apply.startError ? "start" : null);
  const writable =
    open &&
    kind !== null &&
    checked !== null &&
    checked.failed === 0 &&
    checked.added + checked.updated > 0 &&
    !apply.running &&
    !check.running;
  const kindOptions = (kinds ?? []).map((item) => ({
    value: item.kind,
    label: localName(item.name, i18n.language),
  }));

  return (
    <div className="pf-rv-dictionary" data-testid="dictionary-review">
      {review.state === "unreadable" || review.state === "parsing" ? (
        <Alert
          type="info"
          showIcon={false}
          role="status"
          message={
            review.state === "parsing"
              ? t("review.parsing")
              : (reasonText(review.reason) ?? t("reason.unknown"))
          }
        />
      ) : null}
      {open ? (
        <div className="pf-rv-dictionary-kind">
          <label htmlFor="dictionary-kind" className="pf-rv-label">
            {t("dictionary.kind")}
          </label>
          <Select
            id="dictionary-kind"
            value={kind ?? undefined}
            placeholder={t("dictionary.kindPlaceholder")}
            options={kindOptions}
            loading={setHeader.isPending}
            onChange={chooseKind}
          />
        </div>
      ) : dictionary?.name ? (
        <p className="pf-rv-label">{localName(dictionary.name, i18n.language)}</p>
      ) : null}
      {setHeader.isError ? (
        <Alert
          type="error"
          showIcon={false}
          role="alert"
          message={actionReason(t, setHeader.error, "imports")}
        />
      ) : null}
      {report ? (
        <>
          <Alert
            type={report.failed > 0 ? "error" : "info"}
            showIcon={false}
            role="status"
            message={
              <>
                <strong>{t(open ? "dictionary.check" : "dictionary.done")}</strong>{" "}
                {t("dictionary.summary", {
                  added: report.added,
                  updated: report.updated,
                  unchanged: report.unchanged,
                })}
                {report.failed > 0 ? ` · ${t("dictionary.failed", { count: report.failed })}` : ""}
              </>
            }
          />
          {report.rows.length > 0 ? (
            <DataTable<RowReport>
              tableId="eds.imports.dictionaryReview"
              caption={t("dictionary.table")}
              scrollLabel={t("dictionary.table")}
              rows={report.rows}
              rowKey={(row) => String(row.line)}
              pageSize={20}
              columns={[
                { id: "line", header: t("dictionary.line"), width: 72, cell: (row) => row.line },
                {
                  id: "name",
                  header: t("dictionary.name"),
                  width: null,
                  // «было → стало» — под названием: на телефоне столбец справа уходил за край экрана
                  cell: (row) => (
                    <>
                      <div>{row.name || row.code || "—"}</div>
                      <div className="pf-hint">{detail(row)}</div>
                    </>
                  ),
                },
                {
                  id: "action",
                  header: t("dictionary.action"),
                  width: null,
                  cell: (row) => t(`dictionary.actions.${row.action}`),
                },
              ]}
            />
          ) : null}
        </>
      ) : open && kind !== null ? (
        <p className="pf-hint" role="status">
          {check.failed
            ? t("review.checkFailed")
            : check.progress
              ? t("review.checkingProgress", check.progress)
              : t("review.checking")}
        </p>
      ) : null}
      {failure ? (
        <Alert
          type="error"
          showIcon={false}
          role="alert"
          message={
            failure === "start"
              ? actionReason(t, apply.startError, "imports")
              : t(`dictionary.errors.${failure}`, {
                  defaultValue: t("dictionary.errors.IMPORT_FAILED"),
                })
          }
        />
      ) : null}
      {open ? (
        <div className="pf-import-actions">
          <Button
            type="primary"
            disabled={!writable}
            loading={apply.running}
            onClick={() => {
              apply.run(importId);
            }}
          >
            {t("dictionary.apply")}
          </Button>
          {apply.running && apply.progress ? (
            <span className="pf-hint" role="status">
              {t("review.applyingProgress", apply.progress)}
            </span>
          ) : null}
        </div>
      ) : null}
      <Link className="pf-focusable pf-rv-back" to={importPath(importId)}>
        {t("review.openCard")}
      </Link>
    </div>
  );
}
