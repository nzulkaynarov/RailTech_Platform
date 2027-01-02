import { Alert, Button, Input, Select, Skeleton } from "antd";
import { useQueryClient } from "@tanstack/react-query";
import { useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import type {
  CatalogReviewBulkResult,
  CatalogReviewBulkSkipped,
  CatalogReviewDecisionPreviewInDecision,
} from "../../../shared/api/generated/model";
import {
  getGetCatalogItemQueryKey,
  getGetCatalogReviewScopeQueryKey,
  getListCatalogItemsQueryKey,
  useBulkCategoryCatalogItems,
  useBulkPublishCatalogItems,
  useBulkReturnCatalogItems,
  useGetCatalogLookups,
  usePreviewCatalogReviewDecision,
} from "../../../shared/api/generated/platform-bff";
import { AddPersonLink } from "../../../shared/ui/AddPersonLink";
import { ClientReceives } from "../../../shared/ui/ClientReceives";
import { FormField } from "../../../shared/ui/FormParts";
import { SelectionBar } from "../../../shared/ui/SelectionBar";
import { FormModal } from "./common";

/** Сколько карточек принимает один пакет (BFF и ERP, `maxItems`). */
export const BATCH_LIMIT = 500;

export type BatchKind = "category" | "publish" | "return";

/** Итог пакета для экрана: что сделано, кому отказано и что осталось выбранным. */
export interface BatchOutcome {
  kind: BatchKind;
  result: CatalogReviewBulkResult;
  /** Остаётся выбранным: отказанные и то, что не вошло в этот шаг (категория — всё выбранное) */
  keep: string[];
}

function useRefreshQueue() {
  const queryClient = useQueryClient();
  return (ids: readonly string[]) => {
    for (const id of ids)
      void queryClient.invalidateQueries({ queryKey: getGetCatalogItemQueryKey(id) });
    void queryClient.invalidateQueries({ queryKey: getListCatalogItemsQueryKey() });
    void queryClient.invalidateQueries({ queryKey: getGetCatalogReviewScopeQueryKey() });
  };
}

/** Панель «Выбрано N» очереди проверки: категория, публикация и возврат пачкой (CATALOG-REVIEW-BATCH-1). */
export function ReviewBulkBar({
  picked,
  found,
  canEdit,
  canPublish,
  onPickAll,
  onClear,
  onDone,
}: {
  picked: readonly string[];
  /** Все карточки очереди под фильтры: «Выбрать все N» берёт их разом, не по страницам */
  found: readonly string[];
  canEdit: boolean;
  canPublish: boolean;
  onPickAll: () => void;
  onClear: () => void;
  onDone: (outcome: BatchOutcome) => void;
}) {
  const { t } = useTranslation("catalog");
  const [open, setOpen] = useState<BatchKind | null>(null);
  // что уйдёт партнёрам — спрашиваем в момент открытия окна: получатели и готовность карточек меняются
  const preview = usePreviewCatalogReviewDecision();
  if (picked.length === 0) return null;
  const batch = picked.slice(0, BATCH_LIMIT);
  const rest = picked.slice(BATCH_LIMIT);
  const done = (kind: BatchKind) => (result: CatalogReviewBulkResult) => {
    setOpen(null);
    onDone({
      kind,
      result,
      keep:
        kind === "category" ? [...picked] : [...result.skipped.map((s) => s.product_id), ...rest],
    });
  };
  const close = () => {
    setOpen(null);
  };
  return (
    <>
      <SelectionBar count={picked.length} label={t("archive.bar")} onClear={onClear}>
        {canEdit ? (
          <Button
            onClick={() => {
              setOpen("category");
            }}
          >
            {t("review.bulk.category")}
          </Button>
        ) : null}
        {canPublish ? (
          <>
            <Button
              type="primary"
              onClick={() => {
                preview.mutate({ data: { ids: batch, decision: "published" } });
                setOpen("publish");
              }}
            >
              {t("publish.publish")}
            </Button>
            <Button
              onClick={() => {
                preview.mutate({ data: { ids: batch, decision: "returned" } });
                setOpen("return");
              }}
            >
              {t("review.return")}
            </Button>
          </>
        ) : null}
        {found.length > picked.length ? (
          <Button type="link" onClick={onPickAll}>
            {t("review.bulk.pickFound", { count: found.length })}
          </Button>
        ) : null}
        {rest.length > 0 ? (
          <span className="pf-cat-note">
            {t("review.bulk.limit", { limit: BATCH_LIMIT, count: picked.length })}
          </span>
        ) : null}
      </SelectionBar>
      {open === "category" ? (
        <CategoryModal ids={batch} onClose={close} onDone={done("category")} />
      ) : null}
      {open === "publish" ? (
        <PublishModal ids={batch} preview={preview} onClose={close} onDone={done("publish")} />
      ) : null}
      {open === "return" ? (
        <ReturnManyModal ids={batch} preview={preview} onClose={close} onDone={done("return")} />
      ) : null}
    </>
  );
}

interface ModalProps {
  ids: string[];
  onClose: () => void;
  onDone: (result: CatalogReviewBulkResult) => void;
}

/** Замок от двойного нажатия и обновление списка — общие для трёх действий. */
function useBatch(ids: string[], onDone: (result: CatalogReviewBulkResult) => void) {
  const refresh = useRefreshQueue();
  const inflight = useRef(false);
  return {
    once: (run: () => void) => {
      if (inflight.current) return;
      inflight.current = true;
      run();
    },
    mutation: {
      onSuccess: (result: CatalogReviewBulkResult) => {
        refresh(ids);
        onDone(result);
      },
      onSettled: () => {
        inflight.current = false;
      },
    },
  };
}

function CategoryModal({ ids, onClose, onDone }: ModalProps) {
  const { t } = useTranslation("catalog");
  const lookups = useGetCatalogLookups();
  const [category, setCategory] = useState<string | undefined>(undefined);
  const fieldId = useId();
  const batch = useBatch(ids, onDone);
  const save = useBulkCategoryCatalogItems({ mutation: batch.mutation });
  return (
    <FormModal
      title={t("review.bulk.categoryTitle", { count: ids.length })}
      okLabel={t("review.bulk.categoryOk")}
      loading={save.isPending}
      error={save.error ?? lookups.error}
      disabled={category === undefined}
      onOk={() => {
        batch.once(() => {
          save.mutate({ data: { ids, category_id: category ?? "" } });
        });
      }}
      onCancel={onClose}
    >
      <FormField id={fieldId} label={t("items.filterCategory")}>
        <Select
          id={fieldId}
          showSearch
          optionFilterProp="label"
          loading={lookups.isLoading}
          value={category}
          onChange={(value: string) => {
            setCategory(value);
          }}
          options={(lookups.data?.categories ?? []).map((c) => ({ value: c.id, label: c.name }))}
        />
      </FormField>
    </FormModal>
  );
}

const MISSING_CODES = new Set(["name", "uom", "category", "hs_code", "list_price"]);

/** Причина отказа словами — одна и та же в окне до действия и в итоге после него. */
function useRefusalReason() {
  const { t } = useTranslation("catalog");
  return (row: CatalogReviewBulkSkipped) => {
    if (row.error !== "product_incomplete") return t(`review.bulk.reason.${row.error}`);
    const codes = row.missing.filter((code) => MISSING_CODES.has(code));
    return codes.length === 0
      ? t("review.bulk.reason.product_incomplete")
      : codes.map((code) => t(`review.bulk.missing.${code}`)).join(", ");
  };
}

/** Кто не пройдёт: число и причины с количеством у каждой. */
function WontPass({ skipped }: { skipped: readonly CatalogReviewBulkSkipped[] }) {
  const { t } = useTranslation("catalog");
  const reason = useRefusalReason();
  if (skipped.length === 0) return null;
  const groups = new Map<string, number>();
  for (const row of skipped) groups.set(reason(row), (groups.get(reason(row)) ?? 0) + 1);
  return (
    <>
      <p>{t("review.bulk.wontPass", { count: skipped.length })}</p>
      <ul className="pf-scroll-list">
        {[...groups].map(([why, count]) => (
          <li key={why}>
            {why} — {count}
          </li>
        ))}
      </ul>
    </>
  );
}

type Preview = ReturnType<typeof usePreviewCatalogReviewDecision>;

/** Что уйдёт партнёрам от решения — по ответу сервера, до нажатия. */
function DecisionPreview({
  preview,
  decision,
}: {
  preview: Preview;
  decision: CatalogReviewDecisionPreviewInDecision;
}) {
  const { t } = useTranslation("catalog");
  if (preview.isPending) return <Skeleton active paragraph={{ rows: 2 }} title={false} />;
  const data = preview.data;
  if (!data) return null;
  return (
    <div className="pf-outcome-preview">
      <p>{t(`review.bulk.will.${decision}`, { count: data.count })}</p>
      <WontPass skipped={data.skipped} />
      {data.partners.length === 0 ? (
        <p className="pf-cat-note">{t("review.bulk.noLetters")}</p>
      ) : (
        <ul className="pf-scroll-list pf-outcome-rows">
          {data.partners.map((row) => (
            <li key={row.partner.id}>
              <strong>
                {row.partner.name} · {row.count}
              </strong>
              {/* некому писать — тем же словом и выходом, что у одной карточки: кто добавит адрес */}
              {row.client_receives.reaches_nobody ? (
                <p className="pf-hint" data-testid="partner-unreachable">
                  {t("review.unreachable")}{" "}
                  <AddPersonLink companyId={row.partner.id} label={t("review.addAddress")} />
                </p>
              ) : (
                <ClientReceives partner info={row.client_receives} />
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function PublishModal({ ids, preview, onClose, onDone }: ModalProps & { preview: Preview }) {
  const { t } = useTranslation("catalog");
  const batch = useBatch(ids, onDone);
  const publish = useBulkPublishCatalogItems({ mutation: batch.mutation });
  return (
    <FormModal
      title={t("review.bulk.publishTitle", { count: ids.length })}
      okLabel={t("publish.publish")}
      loading={publish.isPending}
      error={publish.error ?? preview.error}
      // без ответа о письмах не отправляем: партнёру ничего не уходит молча
      disabled={!preview.data}
      onOk={() => {
        batch.once(() => {
          publish.mutate({ data: { ids } });
        });
      }}
      onCancel={onClose}
    >
      <DecisionPreview preview={preview} decision="published" />
    </FormModal>
  );
}

function ReturnManyModal({ ids, preview, onClose, onDone }: ModalProps & { preview: Preview }) {
  const { t } = useTranslation("catalog");
  const [reason, setReason] = useState("");
  const reasonId = useId();
  const batch = useBatch(ids, onDone);
  const giveBack = useBulkReturnCatalogItems({ mutation: batch.mutation });
  return (
    <FormModal
      title={t("review.bulk.returnTitle", { count: ids.length })}
      okLabel={t("review.form.ok")}
      loading={giveBack.isPending}
      error={giveBack.error ?? preview.error}
      disabled={!preview.data || reason.trim() === ""}
      onOk={() => {
        batch.once(() => {
          giveBack.mutate({ data: { ids, reason: reason.trim() } });
        });
      }}
      onCancel={onClose}
    >
      <FormField id={reasonId} label={t("review.form.reason")}>
        <Input.TextArea
          id={reasonId}
          rows={3}
          maxLength={2000}
          value={reason}
          onChange={(event) => {
            setReason(event.target.value);
          }}
        />
      </FormField>
      <DecisionPreview preview={preview} decision="returned" />
    </FormModal>
  );
}

/** Итог пакета: сколько сделано и кому отказано, причина словами; отказанные остаются выбранными. */
export function ReviewBatchResult({
  outcome,
  onClose,
}: {
  outcome: BatchOutcome;
  onClose: () => void;
}) {
  const { t } = useTranslation("catalog");
  const { kind, result } = outcome;
  const reason = useRefusalReason();
  return (
    <Alert
      type={result.skipped.length > 0 ? "info" : "success"}
      showIcon
      closable
      onClose={onClose}
      role="status"
      message={[
        t(`review.bulk.done.${kind}`, { count: result.done.length }),
        ...(result.skipped.length > 0
          ? [t("review.bulk.refused", { count: result.skipped.length })]
          : []),
      ].join(" · ")}
      {...(result.skipped.length > 0
        ? {
            description: (
              <ul className="pf-scroll-list">
                {result.skipped.map((row) => (
                  <li key={row.product_id}>
                    {row.name ?? `#${row.product_id}`} — {reason(row)}
                  </li>
                ))}
              </ul>
            ),
          }
        : {})}
    />
  );
}
