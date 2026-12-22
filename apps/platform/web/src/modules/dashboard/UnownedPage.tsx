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
  useCloseUnowned,
  useHandOverUnowned,
  useListUnowned,
} from "../../shared/api/generated/platform-bff";
import { useDocumentTitle } from "../../shared/lib/useDocumentTitle";
import { type DataColumn, DataTable } from "../../shared/ui/DataTable/DataTable";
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
  const close = useCloseUnowned();
  const [refused, setRefused] = useState(0);
  const [filter, setFilter] = useState<KindFilter>("all");
  const [picked, setPicked] = useState<Record<string, string | undefined>>({});
  const [error, setError] = useState<unknown>(null);
  const [openRow, setOpenRow] = useState<string | null>(null);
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

  /** Одна передача — один вызов: строки группы уходят вместе, отказ части не прячется (`refused`). */
  const move = async (items: readonly UnownedItem[], to: string, scope: string) => {
    setBusy(scope);
    setError(null);
    setRefused(0);
    try {
      const done = await handOver.mutateAsync({
        data: { keys: items.map((item) => item.key), to_user_id: to },
      });
      setRefused(done.refused.length);
    } catch (reason) {
      setError(reason);
    }
    setBusy(null);
    refresh();
  };

  const closeOne = async (item: UnownedItem) => {
    setBusy(item.key);
    setError(null);
    try {
      await close.mutateAsync({ data: { key: item.key } });
    } catch (reason) {
      setError(reason);
    }
    setBusy(null);
    refresh();
  };

  const kindText = (kind: UnownedItemKind) => t(`modules:dashboard.unowned.kind.${kind}`);

  return (
    <Flex vertical gap={16}>
      <PageHeader title={title} />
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
      {refused > 0 ? (
        <Alert
          type="info"
          showIcon
          role="status"
          message={t("modules:dashboard.unowned.refused", { count: refused })}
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
            {
              value: "all",
              label: `${t("modules:dashboard.unowned.allKinds")} ${String(all.length)}`,
            },
            ...kinds.map((k) => ({
              value: k,
              label: `${t(`modules:dashboard.unowned.kindPlural.${k}`)} ${String(all.filter((i) => i.kind === k).length)}`,
            })),
          ]}
        />
      ) : null}
      {!list.isPending && !list.isError && all.length === 0 ? (
        <EmptyState
          title={t("modules:dashboard.unowned.empty.title")}
          text={t("modules:dashboard.unowned.empty.text")}
        />
      ) : null}
      {groups.map((group) => {
        const scope = `g-${group.key}`;
        const target = picked[scope] ?? group.proposed?.id;
        const pickerId = `${baseId}-${scope}`;
        const columns: DataColumn<UnownedItem>[] = [
          {
            id: "kind",
            header: t("modules:dashboard.unowned.col.kind"),
            width: 140,
            priority: 1,
            cell: (item) => kindText(item.kind),
          },
          {
            id: "object",
            header: t("modules:dashboard.unowned.col.object"),
            width: null,
            cell: (item) =>
              item.path ? <Link to={item.path}>{item.title}</Link> : <span>{item.title}</span>,
          },
          {
            id: "to",
            header: t("modules:dashboard.unowned.col.to"),
            width: 280,
            cell: (item) =>
              openRow === item.key ? (
                <EmployeePicker
                  id={`${pickerId}-${item.key}`}
                  value={undefined}
                  options={colleagues}
                  defaultOpen
                  aria-label={t("modules:dashboard.unowned.rowTo", { name: item.title })}
                  placeholder={t("modules:dashboard.unowned.other")}
                  onOpenChange={(open) => {
                    if (!open) setOpenRow((cur) => (cur === item.key ? null : cur));
                  }}
                  onChange={(id) => {
                    setOpenRow(null);
                    if (id) void move([item], id, item.key);
                  }}
                />
              ) : (
                <Flex gap={4} wrap>
                  <Button
                    type="link"
                    size="small"
                    loading={busy === item.key}
                    aria-label={t("modules:dashboard.unowned.rowOpen", { name: item.title })}
                    onClick={() => {
                      setOpenRow(item.key);
                    }}
                  >
                    {t("modules:dashboard.unowned.one")}
                  </Button>
                  {item.kind === "instruction" ? (
                    <Button
                      type="link"
                      size="small"
                      loading={busy === item.key}
                      aria-label={t("modules:dashboard.unowned.closeRow", { name: item.title })}
                      onClick={() => {
                        void closeOne(item);
                      }}
                    >
                      {t("modules:dashboard.unowned.close")}
                    </Button>
                  ) : null}
                </Flex>
              ),
          },
        ];
        return (
          <Card key={group.key} size="small" role="region" aria-labelledby={`${pickerId}-h`}>
            <Flex vertical gap={12}>
              <Flex justify="space-between" align="center" wrap gap={12}>
                <Typography.Text strong role="heading" aria-level={2} id={`${pickerId}-h`}>
                  {group.former ?? t("modules:dashboard.unowned.nobody")}
                  <span className="pf-hint">
                    {" "}
                    · {t("modules:dashboard.unowned.count", { count: group.items.length })}
                  </span>
                </Typography.Text>
                <Flex gap={8} align="center" wrap="wrap" flex="0 1 520px">
                  <label htmlFor={pickerId} className="pf-sr-only">
                    {t("modules:dashboard.unowned.to")}
                  </label>
                  <Flex flex="1 1 240px">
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
                  </Flex>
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
              <DataTable<UnownedItem>
                tableId="dashboard.unowned"
                toolsTarget={null}
                caption={t("modules:dashboard.unowned.tableLabel", {
                  name: group.former ?? t("modules:dashboard.unowned.nobody"),
                })}
                scrollLabel={t("modules:dashboard.unowned.tableLabel", {
                  name: group.former ?? t("modules:dashboard.unowned.nobody"),
                })}
                columns={columns}
                rows={group.items}
                rowKey={(item) => item.key}
              />
            </Flex>
          </Card>
        );
      })}
    </Flex>
  );
}
