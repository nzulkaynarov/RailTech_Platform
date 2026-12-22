import { useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Card, Flex, Segmented, Typography } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { actionReason, whoCanSentence } from "../../shared/api/actionError";
import type { UnownedItem, UnownedItemKind } from "../../shared/api/generated/model";
import {
  getGetQueueCardsQueryKey,
  getListUnownedQueryKey,
  useHandOverUnowned,
  useListUnowned,
} from "../../shared/api/generated/platform-bff";
import { useDocumentTitle } from "../../shared/lib/useDocumentTitle";
import { EmployeePicker } from "../../shared/ui/EmployeePicker";
import { useStaffOptions } from "../../shared/ui/pickers/useStaffOptions";
import { EmptyState } from "../../shared/ui/EmptyState";
import { PageHeader } from "../../shared/ui/PageHeader";
import { groupByFormer, UNOWNED_KINDS } from "./unownedModel";

type KindFilter = "all" | UnownedItemKind;

/**
 * Главная · Без ответственного (RESP-3b): объекты, чей ответственный отключён, сгруппированы по человеку. Одна группа —
 * один выбор «Кому передать» (заместитель подставлен) и одно «Передать всё»; строка может иметь свой выбор. Подтверждения
 * нет: передачу можно повторить. Что считать объектом и кто видит — решают системы, страница показывает их ответ.
 */
export function UnownedPage() {
  const { t } = useTranslation(["modules", "common", "capabilities"]);
  const title = t("modules:dashboard.sections.unowned");
  useDocumentTitle(title);
  const queryClient = useQueryClient();
  const list = useListUnowned();
  const { options: colleagues, loading: loadingStaff } = useStaffOptions();
  const handOver = useHandOverUnowned();
  const [filter, setFilter] = useState<KindFilter>("all");
  const [picked, setPicked] = useState<Record<string, string | undefined>>({});
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const baseId = useId();

  const all = list.data?.items ?? [];
  const kinds = UNOWNED_KINDS.filter((k) => all.some((i) => i.kind === k));
  const shown = filter === "all" ? all : all.filter((i) => i.kind === filter);
  const groups = groupByFormer(shown);

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: getListUnownedQueryKey() });
    void queryClient.invalidateQueries({ queryKey: getGetQueueCardsQueryKey() });
  };

  const move = async (items: readonly UnownedItem[], to: string, scope: string) => {
    setBusy(scope);
    setError(null);
    const results = await Promise.allSettled(
      items.map((item) => handOver.mutateAsync({ data: { key: item.key, to_user_id: to } })),
    );
    const failed = results.find((r) => r.status === "rejected");
    if (failed?.status === "rejected") setError(failed.reason);
    setBusy(null);
    refresh();
  };

  const kindText = (kind: UnownedItemKind) => t(`modules:dashboard.unowned.kind.${kind}`);

  return (
    <Flex vertical gap={16}>
      <PageHeader title={title} subtitle={t("modules:dashboard.unowned.subtitle")} />
      {list.isError ? (
        <Alert
          type="error"
          showIcon
          role="alert"
          message={actionReason(t, list.error, "modules")}
          action={
            <Button
              size="small"
              onClick={() => {
                void list.refetch();
              }}
            >
              {t("modules:dashboard.summary.retry")}
            </Button>
          }
        />
      ) : null}
      {error ? (
        <Alert
          type="error"
          showIcon
          role="alert"
          message={actionReason(t, error, "modules")}
          description={whoCanSentence(t, error)}
        />
      ) : null}
      {list.data?.partial ? (
        <Alert
          type="info"
          showIcon
          role="status"
          message={t("modules:dashboard.unowned.partial")}
        />
      ) : null}
      {kinds.length > 1 ? (
        <Segmented<KindFilter>
          aria-label={t("modules:dashboard.unowned.filter")}
          value={filter}
          onChange={setFilter}
          options={[
            { value: "all", label: t("modules:dashboard.unowned.allKinds") },
            ...kinds.map((k) => ({ value: k, label: kindText(k) })),
          ]}
        />
      ) : null}
      {!list.isPending && !list.isError && all.length === 0 ? (
        <EmptyState
          title={t("modules:dashboard.unowned.empty.title")}
          text={t("modules:dashboard.unowned.empty.text")}
        />
      ) : null}
      {groups.map((group, index) => {
        const scope = `g${String(index)}`;
        const target = picked[scope] ?? group.proposed?.id;
        const pickerId = `${baseId}-${scope}`;
        return (
          <Card key={group.key} size="small" role="region" aria-labelledby={`${pickerId}-h`}>
            <Flex justify="space-between" align="center" wrap gap={12}>
              <Typography.Text strong role="heading" aria-level={2} id={`${pickerId}-h`}>
                {group.former ?? t("modules:dashboard.unowned.nobody")}
                <span className="pf-hint">
                  {" "}
                  · {t("modules:dashboard.unowned.count", { count: group.items.length })}
                </span>
              </Typography.Text>
              <Flex gap={8} align="center" wrap flex="0 1 460px">
                <label htmlFor={pickerId} className="pf-sr-only">
                  {t("modules:dashboard.unowned.to")}
                </label>
                <EmployeePicker
                  id={pickerId}
                  value={target}
                  options={colleagues.filter((c) => c.name !== group.former)}
                  loading={loadingStaff}
                  placeholder={t("modules:dashboard.unowned.to")}
                  allowClear={false}
                  onChange={(id) => {
                    setPicked((prev) => ({ ...prev, [scope]: id }));
                  }}
                />
                <Button
                  type="primary"
                  disabled={!target}
                  loading={busy === scope}
                  onClick={() => {
                    if (target) void move(group.items, target, scope);
                  }}
                >
                  {t("modules:dashboard.unowned.all")}
                </Button>
              </Flex>
            </Flex>
            <Flex vertical gap={8}>
              {group.items.map((item) => {
                const rowId = `${pickerId}-${item.key}`;
                const own = picked[item.key];
                return (
                  <div key={item.key}>
                    <Flex gap={12} align="center" wrap>
                      <span className="pf-hint">{kindText(item.kind)}</span>
                      {item.path ? (
                        <Link to={item.path}>{item.title}</Link>
                      ) : (
                        <span>{item.title}</span>
                      )}
                      <Flex gap={8} align="center" flex="0 1 360px">
                        <label htmlFor={rowId} className="pf-sr-only">
                          {t("modules:dashboard.unowned.rowTo", { name: item.title })}
                        </label>
                        <EmployeePicker
                          id={rowId}
                          value={own}
                          options={colleagues}
                          placeholder={t("modules:dashboard.unowned.other")}
                          onChange={(id) => {
                            setPicked((prev) => ({ ...prev, [item.key]: id }));
                          }}
                        />
                        <Button
                          disabled={!own}
                          loading={busy === item.key}
                          onClick={() => {
                            if (own) void move([item], own, item.key);
                          }}
                        >
                          {t("modules:dashboard.unowned.one")}
                        </Button>
                      </Flex>
                    </Flex>
                  </div>
                );
              })}
            </Flex>
          </Card>
        );
      })}
    </Flex>
  );
}
