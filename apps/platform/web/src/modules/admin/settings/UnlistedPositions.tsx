import { useQueryClient } from "@tanstack/react-query";
import { Button, Card, Input, Select } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../../shared/api/errors";
import type { UnlistedPosition } from "../../../shared/api/generated/model";
import {
  getListDictionaryItemsQueryKey,
  getListEmployeesQueryKey,
  getListUnlistedStaffPositionsQueryKey,
  useAddUnlistedStaffPosition,
  useLinkUnlistedStaffPosition,
  useListDictionaryItems,
  useListUnlistedStaffPositions,
} from "../../../shared/api/generated/platform-bff";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { EmptyState } from "../../../shared/ui/EmptyState";
import "../../../shared/ui/ui.css";
import { RegistryTable } from "../../../shared/ui/RegistryTable";
import { localName } from "../../eds/dictionaries";

const CODE = /^[a-z][a-z0-9_-]*$/;

/** Название для сравнения: регистр, пробелы и ё/е не различают («Ёлка  » и «елка» — одно и то же). */
const nameKey = (text: string) =>
  text.toLocaleLowerCase("ru").replaceAll("ё", "е").split(/\s+/).filter(Boolean).join(" ");

/**
 * «Не из справочника» под списком должностей (DM-POSITIONS-1, правило модели `raw_and_queue`): тексты должностей сотрудников
 * без должности из справочника и число людей с каждым. «Добавить в справочник» создаёт должность (название по-русски — этот
 * текст, код предложен из текста и правится здесь же) и привязывает всех с этим текстом; «Это…» привязывает к существующей
 * без создания. Привязка идёт по правилам карточки сотрудника: недоступных (выше вашего уровня) не трогает и называет числом.
 */
export function UnlistedPositions({ readOnly }: { readOnly: boolean }) {
  const { t, i18n } = useTranslation("modules");
  const notify = useNotify();
  const client = useQueryClient();
  const queue = useListUnlistedStaffPositions();
  const positions = useListDictionaryItems("staff-positions", undefined, {
    query: { staleTime: 60_000 },
  });
  // Код, поправленный в строке; без правки — предложенный сервером
  const [edited, setEdited] = useState<Record<string, string>>({});

  const done = (result: { bound: number; skipped: number }) => {
    notify.success(t("admin.dictionaries.positions.bound", { count: result.bound }));
    if (result.skipped > 0) {
      notify.warning(t("admin.dictionaries.positions.skipped", { count: result.skipped }));
    }
    void client.invalidateQueries({ queryKey: getListUnlistedStaffPositionsQueryKey() });
    void client.invalidateQueries({ queryKey: getListEmployeesQueryKey() });
    void client.invalidateQueries({ queryKey: getListDictionaryItemsQueryKey("staff-positions") });
  };
  const failed = (error: unknown) => {
    const reason = error instanceof ApiError ? error.details["reason"] : undefined;
    const message =
      reason === "code_taken"
        ? "admin.dictionaries.positions.codeTaken"
        : reason === "name_taken"
          ? "admin.dictionaries.positions.nameTaken"
          : "admin.dictionaries.positions.failed";
    notify.error(t(message));
    void client.invalidateQueries({ queryKey: getListDictionaryItemsQueryKey("staff-positions") });
  };
  const add = useAddUnlistedStaffPosition({ mutation: { onSuccess: done, onError: failed } });
  const link = useLinkUnlistedStaffPosition({ mutation: { onSuccess: done, onError: failed } });
  const busy = add.isPending || link.isPending;
  const codeOf = (row: UnlistedPosition) => edited[row.text] ?? row.suggested_code;
  // Такое название в справочнике уже есть: вместо создания дубля — «Это: <должность>»
  const sameName = (row: UnlistedPosition) =>
    (positions.data?.items ?? []).find((p) => p.active && nameKey(p.name.ru) === nameKey(row.text));
  const valid = (code: string) => CODE.test(code) && code.length <= 50;

  return (
    <Card
      size="small"
      title={t("admin.dictionaries.positions.title")}
      className="pf-unlisted"
      data-testid="unlisted-positions"
    >
      <RegistryTable<UnlistedPosition>
        nested
        tableId="admin.staff-positions-unlisted"
        caption={t("admin.dictionaries.positions.aria")}
        scrollLabel={t("admin.dictionaries.positions.aria")}
        rows={queue.data?.items ?? []}
        rowKey={(row) => row.text}
        loading={queue.isPending}
        error={
          queue.isError ? (
            <EmptyState
              title={t("admin.dictionaries.positions.loadError")}
              text=""
              action={
                <Button
                  onClick={() => {
                    void queue.refetch();
                  }}
                >
                  {t("admin.org.card.erpRetry")}
                </Button>
              }
            />
          ) : undefined
        }
        empty={<EmptyState compact title={t("admin.dictionaries.positions.empty")} text="" />}
        columns={[
          {
            id: "text",
            header: t("admin.dictionaries.positions.text"),
            width: null,
            cell: (row) => row.text,
          },
          {
            id: "count",
            header: t("admin.dictionaries.positions.count"),
            width: 120,
            numeric: true,
            cell: (row) => row.count,
          },
          {
            id: "code",
            header: t("admin.dictionaries.positions.code"),
            width: 200,
            cell: (row) => (
              <Input
                size="small"
                value={codeOf(row)}
                maxLength={50}
                autoComplete="off"
                disabled={readOnly || busy}
                aria-label={`${t("admin.dictionaries.positions.code")}: ${row.text}`}
                status={valid(codeOf(row)) ? undefined : "error"}
                onChange={(event) => {
                  setEdited({ ...edited, [row.text]: event.target.value.trim().toLowerCase() });
                }}
              />
            ),
          },
          {
            id: "actions",
            header: t("admin.dictionaries.positions.add"),
            headerHidden: true,
            width: 400,
            cell: (row) => (
              <span className="pf-unlisted-actions">
                {sameName(row) ? (
                  <Button
                    size="small"
                    type="primary"
                    disabled={readOnly || busy}
                    onClick={() => {
                      link.mutate({ data: { text: row.text, code: sameName(row)?.code ?? "" } });
                    }}
                  >
                    {t("admin.dictionaries.positions.isThisName", {
                      name: localName(
                        sameName(row)?.name ?? { ru: "", uz: "", en: "" },
                        i18n.language,
                      ),
                    })}
                  </Button>
                ) : (
                  <Button
                    size="small"
                    disabled={readOnly || busy || !valid(codeOf(row))}
                    loading={add.isPending && add.variables.data.text === row.text}
                    onClick={() => {
                      add.mutate({ data: { text: row.text, code: codeOf(row) } });
                    }}
                  >
                    {t("admin.dictionaries.positions.add")}
                  </Button>
                )}
                <Select
                  size="small"
                  showSearch
                  optionFilterProp="label"
                  disabled={readOnly || busy}
                  value={null}
                  placeholder={t("admin.dictionaries.positions.isThis")}
                  aria-label={`${t("admin.dictionaries.positions.isThisLabel")}: ${row.text}`}
                  notFoundContent={t("admin.org.position.notFound")}
                  options={(positions.data?.items ?? [])
                    .filter((p) => p.active)
                    .map((p) => ({ value: p.code, label: localName(p.name, i18n.language) }))}
                  onChange={(selected: string) => {
                    link.mutate({ data: { text: row.text, code: selected } });
                  }}
                />
              </span>
            ),
          },
        ]}
      />
    </Card>
  );
}
