import { useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Card, Flex, Input, Segmented, Typography } from "antd";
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

const PORTION = 200;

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
  const [silent, setSilent] = useState(0);
  const [filter, setFilter] = useState<KindFilter>("all");
  const [picked, setPicked] = useState<Record<string, string | undefined>>({});
  const [error, setError] = useState<unknown>(null);
  const [openRow, setOpenRow] = useState<string | null>(null);
  const [closing, setClosing] = useState<{ key: string; reason: string } | null>(null);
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
    setSilent(0);
    let notMoved = 0;
    let noAnswer = 0;
    try {
      // сервер берёт до 200 строк за вызов: длинную группу страница отправляет порциями и показывает, что не ушло
      for (let at = 0; at < items.length; at += PORTION) {
        const part = items.slice(at, at + PORTION);
        try {
          const done = await handOver.mutateAsync({
            data: { keys: part.map((item) => item.key), to_user_id: to },
          });
          notMoved += done.refused.length;
          noAnswer += done.refused.filter((r) => r.code === "BACKEND_UNAVAILABLE").length;
        } catch (reason) {
          notMoved += part.length;
          setError(reason);
        }
      }
    } finally {
      setRefused(notMoved);
      setSilent(noAnswer);
      setBusy(null);
      refresh();
    }
  };

  const closeOne = async (item: UnownedItem, why: string) => {
    setBusy(item.key);
    setError(null);
    try {
      await close.mutateAsync({ data: { key: item.key, reason: why.trim() || undefined } });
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
          message={t(
            silent > 0 ? "modules:dashboard.unowned.noAnswer" : "modules:dashboard.unowned.refused",
            { count: refused },
          )}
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
            cell: (item) => {
              if (item.path) return <Link to={item.path}>{item.title}</Link>;
              // no screen to open: say why, the hand-over in the same row still finishes the job
              const why =
                item.kind === "deal" || item.kind === "approval"
                  ? t(`modules:dashboard.unowned.noLink.${item.kind}`)
                  : null;
              return (
                <Flex vertical>
                  <span>{item.title}</span>
                  {why ? <span className="pf-hint">{why}</span> : null}
                </Flex>
              );
            },
          },
          {
            id: "to",
            header: t("modules:dashboard.unowned.col.to"),
            width: 280,
            cell: (item) =>
              closing?.key === item.key ? (
                <Flex gap={4} wrap align="center">
                  <Input
                    size="small"
                    aria-label={t("modules:dashboard.unowned.closeReason")}
                    placeholder={t("modules:dashboard.unowned.closeReason")}
                    value={closing.reason}
                    onChange={(event) => {
                      setClosing({ key: item.key, reason: event.target.value });
                    }}
                  />
                  <Button
                    danger
                    size="small"
                    loading={busy === item.key}
                    onClick={() => {
                      void closeOne(item, closing.reason);
                      setClosing(null);
                    }}
                  >
                    {t("modules:dashboard.unowned.close")}
                  </Button>
                  <Button
                    size="small"
                    onClick={() => {
                      setClosing(null);
                    }}
                  >
                    {t("modules:dashboard.unowned.cancel")}
                  </Button>
                </Flex>
              ) : openRow === item.key ? (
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
                        setClosing({ key: item.key, reason: "" });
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
                      options={colleagues.filter((c) => c.id !== group.key)}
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
