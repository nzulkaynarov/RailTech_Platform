import { Alert, Button } from "antd";
import { createContext, useContext, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import type { ImportCheckRow } from "../../../../shared/api/generated/model";

/** Причины по строкам из «Проверить» (тестовый прогон ERP без записи): `id строки → ошибки и замечания`. */
export const CheckNotes = createContext<ReadonlyMap<string, ImportCheckRow>>(new Map());

export function useCheckNote(rowId: string): ImportCheckRow | undefined {
  return useContext(CheckNotes).get(rowId);
}

const REASON_CODES = new Set([
  "PRICE_NOT_A_NUMBER",
  "PRICE_NOT_POSITIVE",
  "PRICE_PER_QUANTITY",
  "PRICE_COLUMN_UNCLEAR",
  "PRICE_COLUMN_GUESSED",
  "MOQ_NOT_READ",
  "UNKNOWN_CATEGORY",
  "UNKNOWN_DOMAIN",
  "UNKNOWN_CURRENCY",
  "UNKNOWN_STOCK_STATUS",
  "VALID_DATE_INVALID",
  "NAME_COLUMN_NOT_FOUND",
  "ROW_FAILED",
  "HS_CODE_TOO_LONG",
  "HS_CODE_NOT_IN_CLASSIFIER",
  "HS_CODE_RETIRED",
  "UNIT_NOT_RECOGNIZED",
  "DUPLICATE_ROW",
  "NO_PRICE",
]);

/** Код причины ERP (`КОД:значение`) словами; незнакомый код — как есть. */
export function useReasonText(): (message: string) => string {
  const { t } = useTranslation("imports");
  return (message) => {
    const [code = "", ...rest] = message.split(":");
    return REASON_CODES.has(code)
      ? t(`review.skipReason.${code}`, { value: rest.join(":").trim() })
      : message;
  };
}

function num(report: Record<string, unknown>, key: string): number {
  const value = report[key];
  return typeof value === "number" ? value : 0;
}

interface Missing {
  label: string;
  count: number;
}

function missingOf(report: Record<string, unknown>): Missing[] {
  const raw = report["missing_breakdown"];
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((item: unknown) => {
    const entry = item as { label?: unknown; count?: unknown } | null;
    return entry && typeof entry.label === "string" && typeof entry.count === "number"
      ? [{ label: entry.label, count: entry.count }]
      : [];
  });
}

/**
 * Итог прайса одним блоком — и для «Проверить» (ничего не записано), и для «Создать» (записано): создано, обновлено,
 * новые и обновлённые цены, предложения по чужим карточкам на одобрение, предупреждения, пропущено, «нельзя
 * опубликовать» с разбивкой по недостающему. Как отчёт прежней загрузки прайса.
 */
export function PriceReport({
  report,
  mode,
}: {
  report: Record<string, unknown>;
  mode: "check" | "done";
}) {
  const { t } = useTranslation("imports");
  const parts = [
    t(`review.report.${mode}.created`, { count: num(report, "created") }),
    t(`review.report.${mode}.updated`, { count: num(report, "updated") }),
    t("review.report.offersCreated", { count: num(report, "offers_created") }),
    t("review.report.offersUpdated", { count: num(report, "offers_updated") }),
  ];
  if (num(report, "proposal_count") > 0)
    parts.push(t("review.report.proposals", { count: num(report, "proposal_count") }));
  if (num(report, "warning_count") > 0)
    parts.push(t("review.report.warnings", { count: num(report, "warning_count") }));
  if (num(report, "skipped") > 0)
    parts.push(t(`review.report.${mode}.skipped`, { count: num(report, "skipped") }));
  const unpublishable = num(report, "unpublishable");
  const missing = missingOf(report);
  return (
    <Alert
      type="info"
      showIcon={false}
      role="status"
      data-testid={`price-report-${mode}`}
      message={t(`review.report.${mode}.title`)}
      description={
        <>
          <p className="pf-rv-report">{parts.join(" · ")}</p>
          {num(report, "proposal_count") > 0 ? (
            <p className="pf-hint">{t("review.report.proposalsHint")}</p>
          ) : null}
          <CardChanges report={report} mode={mode} />
          {unpublishable > 0 ? (
            <p className="pf-hint">
              {t("review.report.unpublishable", { count: unpublishable })}
              {missing.length > 0
                ? ` ${missing.map((m) => `${m.label} — ${String(m.count)}`).join("; ")}.`
                : ""}
            </p>
          ) : null}
        </>
      }
    />
  );
}

interface CardChange {
  row: number;
  product_id: string;
  product_name: string;
  product_mpn: string;
  field: string;
  current: string;
  proposed: string;
}

/** Строки «изменится в карточках» из отчёта движка; чужое в списке пропускается, а не выдумывается. */
function changesOf(report: Record<string, unknown>): CardChange[] {
  const raw = report["proposals"];
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((item: unknown) => {
    const p = item as Partial<Record<keyof CardChange, unknown>> | null;
    return p && typeof p.product_name === "string" && typeof p.field === "string"
      ? [
          {
            row: typeof p.row === "number" ? p.row : 0,
            product_id:
              typeof p.product_id === "number" || typeof p.product_id === "string"
                ? String(p.product_id)
                : "",
            product_name: p.product_name,
            product_mpn: typeof p.product_mpn === "string" ? p.product_mpn : "",
            field: p.field,
            current: typeof p.current === "string" ? p.current : "",
            proposed: typeof p.proposed === "string" ? p.proposed : "",
          },
        ]
      : [];
  });
}

/** Сколько строк «изменится в карточках» окно показывает сразу и добавляет по «Ещё» (как строки окна проверки). */
const CHANGES_PAGE = 20;

/**
 * Что движок предлагает изменить в существующих карточках: «карточка · поле · было → стало». Карточку это не меняет
 * (чужие и опубликованные утверждают в самой карточке) — и в проверке, и в итоге список один и тот же.
 */
function CardChanges({
  report,
  mode,
}: {
  report: Record<string, unknown>;
  mode: "check" | "done";
}) {
  const { t } = useTranslation("imports");
  const [shown, setShown] = useState(CHANGES_PAGE);
  const changes = changesOf(report);
  const total = num(report, "proposal_count");
  if (total === 0 || changes.length === 0) return null;
  return (
    <section aria-labelledby="pf-rv-changes-title">
      <h4 id="pf-rv-changes-title">{t(`review.report.changes.title.${mode}`, { count: total })}</h4>
      <ul className="pf-rv-changes-list" data-testid="card-changes">
        {changes.slice(0, shown).map((change, index) => (
          <li key={`${change.product_name}-${change.field}-${String(index)}`}>
            {change.row > 0 ? (
              <span>{t("review.report.changes.row", { n: change.row })} · </span>
            ) : null}
            {change.product_id ? (
              <Link to={`/erp/catalog?item=${change.product_id}`}>
                <strong>{change.product_name}</strong>
              </Link>
            ) : (
              <strong>{change.product_name}</strong>
            )}
            {change.product_mpn ? <span> {change.product_mpn}</span> : null}
            <span aria-hidden="true"> · </span>
            <span>
              {t(`review.report.changes.field.${change.field}`, { defaultValue: change.field })}
            </span>
            <span aria-hidden="true"> · </span>
            <span className="pf-rv-changes-was">
              <span className="pf-sr-only">{t("review.report.changes.was")} </span>
              {change.current || "—"}
            </span>
            <span aria-hidden="true"> → </span>
            <strong>
              <span className="pf-sr-only">{t("review.report.changes.now")} </span>
              {change.proposed || "—"}
            </strong>
          </li>
        ))}
      </ul>
      {mode === "done" ? (
        <Link to="/erp/catalog?part=items&proposals=pending">
          {t("review.report.changes.openPending")}
        </Link>
      ) : null}
      {shown < changes.length ? (
        <Button
          type="link"
          onClick={() => {
            setShown((n) => n + CHANGES_PAGE);
          }}
        >
          {t("review.more", { count: changes.length - shown })}
        </Button>
      ) : null}
      {total > changes.length ? (
        <p className="pf-hint">
          {t("review.report.changes.truncated", { shown: changes.length, total })}
        </p>
      ) : null}
    </section>
  );
}
