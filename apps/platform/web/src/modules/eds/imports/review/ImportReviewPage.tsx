import { keepPreviousData, useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Select, Skeleton, Tabs } from "antd";
import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { useMediaQuery } from "../../../../app/shell/useViewport";
import { useAuth } from "../../../../app/auth/useAuth";
import { canEdit } from "../../../../app/access";
import { RefLink, RefWho } from "../../../../features/capabilities/RefLink";
import { doersSentence } from "../../../../features/capabilities/holders";
import { actionReason } from "../../../../shared/api/actionError";
import { ApiError } from "../../../../shared/api/errors";
import type { ImportReview, ImportReviewRow } from "../../../../shared/api/generated/model";
import {
  useApplyImport,
  getGetEdsImportQueryKey,
  getGetImportReviewQueryKey,
  useAcceptImportProposals,
  useCancelImportCreated,
  useConfirmImportType,
  useGetEdsImport,
  useGetImportReview,
} from "../../../../shared/api/generated/platform-bff";
import { useDocumentTitle } from "../../../../shared/lib/useDocumentTitle";
import { Dialog } from "../../../../shared/ui/Dialog";
import { EmptyState } from "../../../../shared/ui/EmptyState";
import { QueryState } from "../../../../shared/ui/FormParts";
import { PageFrame } from "../../../../shared/ui/PageFrame";
import { PageHeader } from "../../../../shared/ui/PageHeader";
import { CreatedList } from "../CreatedList";
import { CheckNotes, PriceReport, useReasonText } from "./CheckNotes";
import { useImportJob } from "./useImportJob";
import { importPath } from "../importPath";
import { useUnreadReason } from "../useUnreadReason";
import { typeLabel } from "../params";
import { CompareSheet } from "./CompareSheet";
import { DictionaryReview } from "./DictionaryReview";
import { OriginalPane } from "./OriginalPane";
import { ReviewHeader } from "./ReviewHeader";
import { ReviewRows } from "./ReviewRows";
import { UnknownType } from "./UnknownType";
import { DICTIONARY, LINKS_POLL_LIMIT, PRICE_LIST, REQUEST, nextLinksPoll } from "./reviewModel";

import "./review.css";

/** Ниже этой ширины оригинал — вкладка рядом со строками, а не блок под ними */
const NARROW_QUERY = "(max-width: 1100px)";
//: через сколько ещё раз перечитать архив после отмены: событие ERP доходит до реестра не мгновенно.
const REGISTRY_LAG_MS = 3000;
/** Правки идут одна за другой: проверку прайса запускаем, когда они стихли. */
const CHECK_DEBOUNCE_MS = 1800;

type Used = { kind?: string; product_id?: number; count?: number };

/** Где использовано созданное: отказ отмены `import_in_use` со списком мест и ссылкой на карточку */
function UsedList({ used }: { used: readonly Used[] }) {
  const { t } = useTranslation("imports");
  return (
    <ul className="pf-import-list" data-testid="review-used">
      {used.map((place, index) => (
        <li key={`${place.kind ?? ""}:${String(place.product_id ?? index)}:${String(index)}`}>
          {t(`review.used.${place.kind ?? "card_link"}`, {
            defaultValue: t("review.used.card_link"),
          })}
          {place.product_id ? (
            <>
              {": "}
              <Link className="pf-focusable" to={`/erp/catalog?item=${String(place.product_id)}`}>
                {t("review.used.card")}
              </Link>
            </>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

/** Число созданного из итога применения ERP; нет числа — `null` */
function createdCount(result: ImportReview["result"]): number | null {
  const value = result?.["created"];
  return typeof value === "number" && value > 0 ? value : null;
}

/**
 * Что создано по завершённому импорту: ссылки на карточки и строки заявки — те же, что в карточке импорта. Реестр EDS
 * получает ссылки асинхронно, из события применения, поэтому пока их нет — опрашиваем реестр с ограничением, а на это время
 * показываем итог применения из ответа проверки.
 */
function CreatedBlock({
  importId,
  result,
  client,
}: {
  importId: string;
  result: ImportReview["result"];
  client: string | null;
}) {
  const { t } = useTranslation("imports");
  const queryClient = useQueryClient();
  const query = useGetEdsImport(importId, {
    query: {
      retry: false,
      staleTime: 0,
      refetchInterval: (q) =>
        nextLinksPoll(
          q.state.data?.links.length ?? 0,
          q.state.dataUpdateCount + q.state.errorUpdateCount,
        ),
    },
  });
  const links = query.data?.links ?? [];
  const count = createdCount(result);
  if (links.length === 0 && count === null) return null;
  const state = queryClient.getQueryState(getGetEdsImportQueryKey(importId));
  // лимит общий для удач и сбоев: после него опрос стоит и остаётся только итог применения
  const polling =
    links.length === 0 &&
    (state?.dataUpdateCount ?? 0) + (state?.errorUpdateCount ?? 0) < LINKS_POLL_LIMIT;
  return (
    <section className="pf-rv-created" aria-label={t("review.created")}>
      <span className="pf-rv-label">{t("review.created")}</span>
      {links.length > 0 ? (
        <CreatedList links={links} client={client} />
      ) : (
        <span data-testid="review-created-summary">
          {t("review.createdSummary", { count })}{" "}
          {polling ? <Skeleton.Button active size="small" aria-hidden="true" /> : null}
        </span>
      )}
    </section>
  );
}

function Summary({ review }: { review: ImportReview }) {
  const { t } = useTranslation("imports");
  const { counts } = review;
  const kind = review.type.code === REQUEST ? "request" : "price";
  const parts =
    kind === "price"
      ? [
          t("review.summary.rows", { count: counts.rows }),
          t("review.summary.exists", { count: counts.exists }),
          t("review.summary.similar", { count: counts.similar }),
        ]
      : [
          t("review.summary.rows", { count: counts.rows }),
          t("review.summary.similar", { count: counts.similar }),
        ];
  if (counts.problems > 0) parts.push(t("review.summary.check", { count: counts.problems }));
  if (review.editable && counts.proposed > 0) {
    parts.push(t("review.summary.proposed", { count: counts.proposed }));
  }
  return <span className="pf-rv-summary">{parts.join(" · ")}</span>;
}

/** Строка, которую ERP пропустила при создании, и причина словами. */
interface SkippedReport {
  count: number;
  rows: readonly { row: number; message: string }[];
}

/** Пропущенное из итога `apply`: число и причины по строкам (`result.errors[{row, message}]`). */
function skippedOf(result: Record<string, unknown>): SkippedReport | null {
  const count = result["skipped"];
  if (typeof count !== "number" || count <= 0) return null;
  const raw = result["errors"];
  const rows = Array.isArray(raw)
    ? raw.flatMap((item: unknown) => {
        const entry = item as { row?: unknown; message?: unknown } | null;
        return entry && typeof entry.row === "number" && typeof entry.message === "string"
          ? [{ row: entry.row, message: entry.message }]
          : [];
      })
    : [];
  return { count, rows };
}

function SkippedNotice({ report }: { report: SkippedReport }) {
  const { t } = useTranslation("imports");
  const reason = useReasonText();
  return (
    <Alert
      type="info"
      showIcon={false}
      role="status"
      message={t("review.skipped", { count: report.count })}
      description={
        report.rows.length > 0 ? (
          <ul className="pf-review-skipped">
            {report.rows.map((item) => (
              <li key={`${String(item.row)}-${item.message}`}>
                {t("review.skippedRow", { row: item.row, reason: reason(item.message) })}
              </li>
            ))}
          </ul>
        ) : undefined
      }
    />
  );
}

/** Сколько строк окно просит у ERP сразу и добавляет по «Ещё»: страница, а не весь прайс */
export const ROWS_PAGE = 100;

function ReviewBody({
  review,
  onMoreRows,
}: {
  review: ImportReview;
  /** показать больше строк: `count` — сколько всего; число выше итога — все */
  onMoreRows: (count: number) => void;
}) {
  const { t } = useTranslation("imports");
  const { me } = useAuth();
  const reasonText = useUnreadReason();
  const queryClient = useQueryClient();
  const confirmType = useConfirmImportType();
  const acceptAll = useAcceptImportProposals();
  const apply = useImportJob("apply", review.import_id);
  // заявка создаётся сразу (одна запись, без таймаута); фоном идёт только прайс
  const applyRequest = useApplyImport();
  const check = useImportJob("check", review.import_id);
  const cancelCreated = useCancelImportCreated();
  const [compare, setCompare] = useState<{ row: ImportReviewRow; productId: number } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [used, setUsed] = useState<readonly Used[]>([]);
  const [asking, setAsking] = useState(false);
  const type = review.type.code;
  const canWrite =
    canEdit(me, "eds.inbox.register") || canEdit(me, "erp.stock") || canEdit(me, "erp.calc");
  const invalidateRegistry = () =>
    queryClient.invalidateQueries({
      predicate: (q) => String(q.queryKey[0]).startsWith("/api/v1/eds/imports"),
    });
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: getGetImportReviewQueryKey(review.import_id) }),
      queryClient.invalidateQueries({ queryKey: getGetEdsImportQueryKey(review.import_id) }),
      // Архив и счётчики — тоже: реестр узнаёт об итоге по событию ERP и отстаёт на секунды, поэтому ещё раз позже.
      invalidateRegistry(),
    ]);
  const fail = (error: unknown) => {
    setProblem(actionReason(t, error, "imports"));
    setUsed(
      error instanceof ApiError && Array.isArray(error.details["used"])
        ? (error.details["used"] as Used[])
        : [],
    );
  };

  // «Проверить» до записи: ERP гоняет принятые строки тестовым прогоном и называет причину по каждой строке. Идёт сама,
  // когда есть поставщик и строки, и заново после любой правки; ошибочные строки при создании пропускаются, остальные идут.
  // во время записи проверка не запускается: одна работа на действие, а запись называет свой ход сама
  const checkable =
    review.editable && type === PRICE_LIST && canWrite && review.can_apply && !apply.running;
  const supplierId = review.header.supplier_company_id ?? null;
  // строки приходят страницей: об изменении значений говорит `revision` ERP, а не содержимое страницы
  const signature = useMemo(
    () =>
      JSON.stringify([
        supplierId,
        review.header.valid_from,
        review.header.valid_until,
        review.revision,
      ]),
    [supplierId, review.header.valid_from, review.header.valid_until, review.revision],
  );
  const runCheck = check.run;
  const importId = review.import_id;
  // правки идут одна за другой: проверку запускаем, когда они стихли; ERP держит живой только последнюю
  useEffect(() => {
    if (!checkable || supplierId === null) return undefined;
    const timer = window.setTimeout(() => {
      runCheck(importId);
    }, CHECK_DEBOUNCE_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, [checkable, supplierId, signature, importId, runCheck]);
  const checking = checkable && supplierId !== null;
  const checked = checking ? (check.done?.checked ?? undefined) : undefined;
  const notes = useMemo(
    () => new Map((checked?.rows ?? []).map((row) => [row.row_id, row])),
    [checked],
  );

  // сколько строк ERP пропустила при создании (G5): без этой строки экран говорил бы «создано», умолчав о пропущенных
  const skipped = apply.done?.applied ? skippedOf(apply.done.applied.result) : null;
  const applyFailure = apply.failed ?? (apply.startError ? "start" : null);
  const doneApplied = apply.done !== null;
  useEffect(() => {
    if (doneApplied) void refresh();
    // refresh — замыкание над стабильными зависимостями; перечитываем один раз на итог
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [doneApplied]);

  const doApply = () => {
    setProblem(null);
    if (type === REQUEST) {
      applyRequest.mutate(
        { id: review.import_id },
        { onSuccess: () => void refresh(), onError: fail },
      );
      return;
    }
    apply.run(review.import_id);
  };
  const doCancel = () => {
    setProblem(null);
    setUsed([]);
    cancelCreated.mutate(
      { id: review.import_id },
      {
        onSuccess: () => {
          setAsking(false);
          void refresh();
          window.setTimeout(() => void invalidateRegistry(), REGISTRY_LAG_MS);
        },
        onError: (error) => {
          setAsking(false);
          fail(error);
        },
      },
    );
  };

  const typeOptions = review.type.options.map((code) => ({
    value: code,
    label: typeLabel(t, code),
  }));
  const target =
    type === PRICE_LIST
      ? t("review.target.catalog")
      : type === REQUEST
        ? t("review.target.request")
        : null;
  const state = review.state;
  const requestRef = review.result?.["request"] as { number?: unknown } | undefined;
  const requestNumber = typeof requestRef?.number === "string" ? requestRef.number : null;
  const narrow = useMediaQuery(NARROW_QUERY);

  // Пока идёт запись, окно не правят: ERP отвечает на правку отказом сразу, а экран не даёт её начать
  const view = apply.running && review.editable ? { ...review, editable: false } : review;
  const main = (
    <div className="pf-rv-main">
      <ReviewHeader review={view} />
      <CheckNotes.Provider value={notes}>
        <ReviewRows
          review={view}
          onMore={onMoreRows}
          onCompare={(row, productId) => {
            setCompare({ row, productId });
          }}
        />
      </CheckNotes.Provider>
      <div className="pf-rv-foot">
        <Summary review={review} />
        <span className="pf-rv-actions">
          {review.editable && review.counts.proposed > 0 ? (
            <Button
              loading={acceptAll.isPending}
              disabled={apply.running}
              onClick={() => {
                setProblem(null);
                acceptAll.mutate(
                  { id: review.import_id, data: { row_ids: null } },
                  { onSuccess: () => void refresh(), onError: fail },
                );
              }}
            >
              {t("review.acceptAll")}
            </Button>
          ) : null}
          {review.editable && (type === PRICE_LIST || type === REQUEST) ? (
            <Button
              type="primary"
              loading={apply.running || applyRequest.isPending}
              disabled={!review.can_apply || !canWrite}
              onClick={doApply}
            >
              {t(type === REQUEST ? "review.apply.request" : "review.apply.price_list")}
            </Button>
          ) : null}
          {state === "applied" && type === PRICE_LIST && canEdit(me, "erp.stock") ? (
            <Button
              danger
              onClick={() => {
                setAsking(true);
              }}
            >
              {t("review.cancelCreated")}
            </Button>
          ) : null}
        </span>
      </div>
      {review.editable && type === REQUEST && review.request?.company == null ? (
        <p className="pf-hint">{t("review.requestNeedCompany")}</p>
      ) : null}
      {review.editable && type === REQUEST && review.counts.proposed > 0 ? (
        <p className="pf-hint" data-testid="request-need-accept">
          {t("review.requestNeedAccept")}
        </p>
      ) : null}
      {review.editable &&
      type === REQUEST &&
      review.request?.company != null &&
      review.counts.units_missing > 0 ? (
        <p className="pf-hint">{t("review.requestNeedUnits")}</p>
      ) : null}
      {review.editable &&
      type === PRICE_LIST &&
      !review.can_apply &&
      review.counts.accepted === 0 ? (
        <p className="pf-hint">{t("review.nothingToApply")}</p>
      ) : null}
      {state === "applied" && requestNumber ? (
        <p>
          <RefLink path={`/erp/calc/${encodeURIComponent(requestNumber)}`} fallback={requestNumber}>
            {t("review.openRequest", { n: requestNumber })}
          </RefLink>
          {review.request?.company ? ` · ${review.request.company.name}` : ""}
          <br />
          <RefWho path={`/erp/calc/${encodeURIComponent(requestNumber)}`} />
        </p>
      ) : null}
      {state === "applied" && !(type === REQUEST && requestNumber) ? (
        <CreatedBlock
          key={review.import_id}
          importId={review.import_id}
          result={review.result}
          client={review.request?.company?.name ?? null}
        />
      ) : null}
      {checked ? <PriceReport report={checked.report} mode="check" /> : null}
      {review.editable && type === PRICE_LIST && review.counts.matched < review.counts.rows ? (
        <p className="pf-hint" role="status" data-testid="review-matching">
          {t("review.matching", { done: review.counts.matched, total: review.counts.rows })}
        </p>
      ) : null}
      {check.running && checking && !apply.running ? (
        <p className="pf-hint" role="status" data-testid="review-checking">
          {check.resuming
            ? t("review.resuming")
            : check.progress
              ? t("review.checkingProgress", check.progress)
              : t("review.checking")}
        </p>
      ) : null}
      {apply.running ? (
        <p className="pf-hint" role="status" data-testid="review-applying">
          {apply.resuming
            ? t("review.resuming")
            : apply.progress
              ? t("review.applyingProgress", apply.progress)
              : t("review.applying")}
          {apply.joined ? ` ${t("review.applyJoined")}` : ""}
        </p>
      ) : null}
      {check.failed !== null && checking ? (
        <p className="pf-hint" role="status">
          {t("review.checkFailed")}
        </p>
      ) : null}
      {state === "applied" && type === PRICE_LIST && review.result ? (
        <PriceReport report={review.result} mode="done" />
      ) : null}
      {problem ? <Alert type="error" showIcon={false} message={problem} role="alert" /> : null}
      {applyFailure ? (
        <Alert
          type="error"
          showIcon={false}
          message={
            apply.startError
              ? actionReason(t, apply.startError, "imports")
              : t(`errors.${applyFailure}`, { defaultValue: t("errors.IMPORT_FAILED") })
          }
          {...(apply.failed !== null && canWrite && review.editable
            ? {
                action: (
                  <Button size="small" onClick={doApply}>
                    {t("review.runAgain")}
                  </Button>
                ),
              }
            : {})}
          role="alert"
        />
      ) : null}
      {skipped ? <SkippedNotice report={skipped} /> : null}
      {used.length > 0 ? <UsedList used={used} /> : null}
    </div>
  );
  return (
    <>
      <div className="pf-rv-type">
        {review.editable ? null : <span className="pf-rv-kind">{typeLabel(t, type)}</span>}
        {review.editable ? (
          <Select
            aria-label={t("review.changeType")}
            className="pf-rv-type-select"
            value={type}
            placeholder={t("review.pickType")}
            options={typeOptions}
            loading={confirmType.isPending}
            disabled={apply.running}
            onChange={(code) => {
              setProblem(null);
              confirmType.mutate(
                { id: review.import_id, data: { type_code: code } },
                { onSuccess: () => void refresh(), onError: fail },
              );
            }}
          />
        ) : null}
        <span className="pf-hint">
          {[
            review.number,
            target ? t("review.target.to", { target }) : null,
            t("review.sourceSaved"),
          ]
            .filter(Boolean)
            .join(" · ")}
        </span>
      </div>
      {state === "applied" || state === "cancelled" ? (
        <Alert
          type="info"
          showIcon={false}
          message={state === "applied" ? t("review.viewApplied") : t("review.viewCancelled")}
        />
      ) : null}
      {state === "parsing" ? (
        <Alert type="info" showIcon={false} message={t("review.parsing")} role="status" />
      ) : null}
      {review.reason ? (
        <Alert
          type="info"
          showIcon={false}
          message={t(`review.reason.${review.reason}`, {
            defaultValue: reasonText(review.reason) ?? "",
          })}
        />
      ) : null}
      <div className="pf-rv-legend" aria-label={t("review.legend.label")}>
        <span className="pf-rv-lg">
          <span className="pf-rv-cell pf-rv-document">{t("review.legend.sample")}</span>{" "}
          {t("review.legend.document")}
        </span>
        {review.editable ? (
          <span className="pf-rv-lg">
            <span className="pf-rv-cell pf-rv-proposed">{t("review.legend.sample")}</span>{" "}
            {t("review.legend.proposed")}
          </span>
        ) : null}
        <span className="pf-rv-lg">
          <span className="pf-rv-cell pf-rv-doubt">{t("review.legend.sample")}</span>{" "}
          {t("review.legend.doubt")}
        </span>
      </div>
      <div className="pf-rv-split">
        {narrow ? (
          <Tabs
            className="pf-rv-tabs"
            items={[
              { key: "rows", label: t("review.rowsLabel"), children: main },
              {
                key: "original",
                label: t("review.original.title"),
                children: <OriginalPane importId={review.import_id} fileName={review.file_name} />,
              },
            ]}
          />
        ) : (
          <>
            {main}
            <OriginalPane importId={review.import_id} fileName={review.file_name} />
          </>
        )}
      </div>
      {compare ? (
        <CompareSheet
          key={compare.row.id}
          importId={review.import_id}
          rowId={compare.row.id}
          productId={compare.productId}
          onClose={() => {
            setCompare(null);
          }}
        />
      ) : null}
      {asking ? (
        <Dialog
          title={t("review.cancelCreatedTitle", { number: review.number })}
          okLabel={t("review.cancelCreated")}
          danger
          loading={cancelCreated.isPending}
          onOk={doCancel}
          onCancel={() => {
            setAsking(false);
          }}
        >
          {t("review.cancelCreatedText")}
        </Dialog>
      ) : null}
      <Link className="pf-focusable pf-rv-back" to={importPath(review.import_id)}>
        {t("review.openCard")}
      </Link>
    </>
  );
}

/**
 * Окно проверки импорта (ИМП-2Б, ADR-0034 §3, доски 151–153): тип одним нажатием, шапка, строки с правкой на месте и
 * тремя отметками, «Похоже / Сравнить», оригинал рядом, кнопка по результату. Одно окно для любого типа: шапку и отметки
 * рисует код по ответу ERP, тип только задаёт столбцы (`reviewModel`). Завершённый и отменённый импорт — только просмотр.
 */
export function ImportReviewPage({ id, onClose }: { id: string; onClose: () => void }) {
  const { t } = useTranslation("imports");
  useDocumentTitle(t("review.title"));
  const [rowsLimit, setRowsLimit] = useState(ROWS_PAGE);
  const query = useGetImportReview(
    id,
    { offset: 0, limit: rowsLimit },
    {
      query: {
        // страница строк растёт по «Ещё»: прежняя остаётся на экране, пока приходит следующая
        placeholderData: keepPreviousData,
        // пока ERP читает файл или считает подбор «Похоже», окно подхватывает итог само
        refetchInterval: (q) => {
          const data = q.state.data;
          const matching =
            data?.state === "awaiting_review" &&
            data.type.code === PRICE_LIST &&
            data.counts.matched < data.counts.rows;
          return data?.state === "parsing" || matching ? 3000 : false;
        },
      },
    },
  );
  const labels = {
    retry: t("retry"),
    loadError: { title: t("review.loadError.title"), text: t("loadError.text") },
    unavailable: { title: t("unavailable.title"), text: t("unavailable.text") },
    forbidden: { title: t("review.forbidden.title"), text: t("review.forbidden.text") },
  };
  const review = query.data;
  // у импорта, завершённого прежним входом («Загрузить прайс», «Разобрать заявку»), черновика проверки нет: повтор не поможет
  // ERP отвечает 404 `import_not_found`; 404 от EDS (реестр не показывает импорт) — это «нет доступа», как и 403
  const error = query.error instanceof ApiError ? query.error : null;
  const noDraft =
    error?.status === 404 &&
    error.source === "erp" &&
    error.details["reason"] === "import_not_found";
  const noAccess = error !== null && (error.status === 403 || (error.status === 404 && !noDraft));
  // WAY-OUT-3: the refusal names who can review; the registry answer carries the ERP list
  const card = useGetEdsImport(id, { query: { enabled: noAccess, retry: false } });
  const reviewers = card.data?.review_who_can ?? [];
  const { t: tc } = useTranslation("capabilities");
  return (
    <PageFrame layout="object">
      <div className="pf-rv">
        <PageHeader
          title={t("review.title")}
          {...(review ? { subtitle: review.file_name } : {})}
          readOnly={review ? !review.editable : false}
          extra={
            <Button onClick={onClose}>
              {review?.editable ? t("review.closeLater") : t("review.close")}
            </Button>
          }
        />
        {noDraft ? (
          <EmptyState
            title={t("review.noReview.title")}
            text={t("review.noReview.text")}
            action={
              <Link className="pf-focusable" to={importPath(id)}>
                {t("review.openCard")}
              </Link>
            }
          />
        ) : noAccess ? (
          <EmptyState
            title={labels.forbidden.title}
            text={
              reviewers.length > 0
                ? doersSentence(tc, reviewers, "imports:panel.reviewers")
                : labels.forbidden.text
            }
          />
        ) : (
          <QueryState query={query} labels={labels}>
            {(data) =>
              data.type.code === null && data.editable ? (
                <UnknownType key={data.import_id} review={data} />
              ) : data.type.code === DICTIONARY ? (
                <DictionaryReview key={data.import_id} review={data} />
              ) : (
                <ReviewBody
                  key={data.import_id}
                  review={data}
                  onMoreRows={(count) => {
                    setRowsLimit(Math.max(count, ROWS_PAGE));
                  }}
                />
              )
            }
          </QueryState>
        )}
      </div>
    </PageFrame>
  );
}
