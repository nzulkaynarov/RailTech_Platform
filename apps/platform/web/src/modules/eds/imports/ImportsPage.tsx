import { Button, Card, Input, Select } from "antd";
import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { useUnreadReason } from "./useUnreadReason";
import { Link, useSearchParams } from "react-router";

import { canEdit } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { useViewport } from "../../../app/shell/useViewport";
import type {
  ImportRow,
  ImportSource,
  ListEdsImportsParams,
} from "../../../shared/api/generated/model";
import {
  useGetEdsImportCounts,
  useListEdsImports,
} from "../../../shared/api/generated/platform-bff";
import { useDocumentTitle } from "../../../shared/lib/useDocumentTitle";
import { useFormat } from "../../../shared/lib/useFormat";
import { DataTable, type DataColumn } from "../../../shared/ui/DataTable/DataTable";
import { DateField } from "../../../shared/ui/DateField";
import { EmptyState } from "../../../shared/ui/EmptyState";
import { FilterBar, FilterField } from "../../../shared/ui/FilterBar";
import { QueryState } from "../../../shared/ui/FormParts";
import { PageFrame } from "../../../shared/ui/PageFrame";
import { PageHeader } from "../../../shared/ui/PageHeader";
import { TabsBar } from "../../../shared/ui/TabsBar";
import { PersonRefCell } from "../../PersonRefCell";
import { CreatedCell } from "./CreatedList";
import { ImportSheet } from "./ImportSheet";
import { ImportReviewPage } from "./review/ImportReviewPage";
import { ImportStateTag } from "./ImportStateTag";
import { ImportWindow } from "./ImportWindow";
import { sourceRefText } from "../../../shared/ui/LegacyImportLink";
import { VIEWS, importIdOf, reviewIdOf, typeLabel, viewOf } from "./params";
import { checksOthersImports } from "./useImportCounter";

import "./imports.css";

const PAGE_SIZE = 25;
const SOURCES: readonly ImportSource[] = ["platform", "cabinet", "mail"];
const ANY = "";

function useDebounced(value: string, ms: number): string {
  const [shown, setShown] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setShown(value);
    }, ms);
    return () => {
      window.clearTimeout(timer);
    };
  }, [value, ms]);
  return shown;
}

/** «Кто и когда»: сам спросивший — «Вы», у импорта из Кабинета сотрудника нет — «партнёр» (и название источника). */
function Who({ row }: { row: ImportRow }) {
  const { t } = useTranslation("imports");
  const { rowTime } = useFormat();
  const who = row.mine ? (
    t("you")
  ) : row.author ? (
    <PersonRefCell person={row.author} caption={null} />
  ) : (
    (sourceRefText(row.source_ref, t) ?? t("partner"))
  );
  return (
    <>
      <div>{who}</div>
      <div className="pf-hint">{rowTime(row.created_at)}</div>
    </>
  );
}

function RowFile({
  row,
  selected,
  params,
}: {
  row: ImportRow;
  selected: boolean;
  params: URLSearchParams;
}) {
  const { t } = useTranslation("imports");
  const { mobile } = useViewport();
  const next = new URLSearchParams(params);
  next.set("import", row.id);
  if (!mobile) next.set("panel", "open");
  const name = row.file?.name ?? t("textName");
  return (
    <>
      <span className="pf-import-number">{row.number}</span>
      <Link
        className="pf-docs-link pf-focusable pf-import-file"
        to={{ search: `?${next.toString()}` }}
        aria-label={t("open", { number: row.number, name })}
        aria-current={selected ? "true" : undefined}
      >
        {name}
      </Link>
    </>
  );
}

function StateCell({ row }: { row: ImportRow }) {
  const reasonText = useUnreadReason();
  return (
    <>
      <ImportStateTag state={row.state} />
      {row.state === "unreadable" && row.unread_reason ? (
        <span className="pf-import-reason">{reasonText(row.unread_reason)}</span>
      ) : null}
    </>
  );
}

/**
 * «Документы → Импорт» (ИМП-1г, ADR-0034, доска 150): виды со счётчиками, поиск, фильтры «Тип», «Откуда», «Период», таблица
 * архива, строка открывается в боковом окне. Кнопка «Импорт» открывает то же окно, что «+» → «Импорт документа».
 */
function ImportsArchive() {
  const { t } = useTranslation("imports");
  const { me } = useAuth();
  const { mobile } = useViewport();
  const [params, setParams] = useSearchParams();
  useDocumentTitle(t("title"));

  const view = viewOf(params.get("view"));
  const type = params.get("type") ?? ANY;
  const source = SOURCES.find((s) => s === params.get("source")) ?? ANY;
  const since = params.get("since") ?? ANY;
  const until = params.get("until") ?? ANY;
  const selected = importIdOf(params.get("import"));
  const windowOpen = params.get("import") === "new";
  const [typed, setTyped] = useState(params.get("q") ?? "");
  const q = useDebounced(typed.trim(), 300);
  const canImport = canEdit(me, "eds.inbox.register");

  // Страницы идут курсором: стек пройденных; смена условий возвращает на первую страницу.
  const filterKey = `${view}|${type}|${source}|${since}|${until}|${q}`;
  const [paging, setPaging] = useState<{ key: string; stack: string[] }>({ key: "", stack: [] });
  const cursors = paging.key === filterKey ? paging.stack : [];
  const cursor = cursors[cursors.length - 1];

  const query: ListEdsImportsParams = useMemo(
    () => ({
      view,
      ...(q ? { q } : {}),
      ...(type ? { type } : {}),
      ...(source ? { source } : {}),
      ...(since ? { since } : {}),
      ...(until ? { until } : {}),
      limit: PAGE_SIZE,
      ...(cursor ? { cursor } : {}),
    }),
    [view, q, type, source, since, until, cursor],
  );
  const list = useListEdsImports(query);
  const counts = useGetEdsImportCounts();
  // Вид (вкладка) — не фильтр: «сбросьте фильтры» говорим только при запросе или отборе
  const filtered = q !== "" || type !== "" || source !== "" || since !== "" || until !== "";

  const set = (changes: Record<string, string | null>) => {
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        for (const [key, value] of Object.entries(changes)) {
          if (value === null || value === "") next.delete(key);
          else next.set(key, value);
        }
        return next;
      },
      { replace: true },
    );
  };
  const closeWindow = () => {
    set({ import: null });
  };

  const typeOptions = useMemo(() => {
    const codes = new Set<string>(type ? [type] : []);
    for (const row of list.data?.items ?? []) if (row.type_code) codes.add(row.type_code);
    return [...codes].sort().map((code) => ({ value: code, label: typeLabel(t, code) }));
  }, [list.data, type, t]);

  const labels = {
    retry: t("retry"),
    loadError: { title: t("loadError.title"), text: t("loadError.text") },
    unavailable: { title: t("unavailable.title"), text: t("unavailable.text") },
    forbidden: { title: t("forbidden.title"), text: t("forbidden.text") },
  };

  const columns: DataColumn<ImportRow>[] = [
    {
      id: "number",
      header: t("columns.number"),
      width: null,
      cell: (row) => <RowFile row={row} selected={selected === row.id} params={params} />,
    },
    {
      id: "type",
      header: t("columns.type"),
      width: 160,
      cell: (row) => typeLabel(t, row.type_code),
    },
    {
      id: "source",
      header: t("columns.source"),
      width: 150,
      cell: (row) =>
        row.source_ref
          ? `${t(`source.${row.source}`)} · ${sourceRefText(row.source_ref, t) ?? row.source_ref}`
          : t(`source.${row.source}`),
    },
    {
      id: "author",
      header: t("columns.author"),
      width: 200,
      person: true,
      cell: (row) => <Who row={row} />,
    },
    { id: "state", header: t("columns.state"), width: 200, cell: (row) => <StateCell row={row} /> },
    {
      id: "created",
      header: t("columns.created"),
      width: 200,
      priority: 1,
      cell: (row) => <CreatedCell links={row.links} />,
    },
  ];

  const body = (
    <QueryState query={list} labels={labels} rows={PAGE_SIZE}>
      {(data) =>
        data.items.length === 0 ? (
          <EmptyState
            title={t(filtered ? "empty.filteredTitle" : `empty.views.${view}.title`)}
            text={t(filtered ? "empty.filteredText" : `empty.views.${view}.text`)}
          />
        ) : (
          <>
            {mobile ? (
              <ul className="pf-import-list" aria-label={t("listLabel")}>
                {data.items.map((row) => (
                  <li key={row.id} className="pf-import-item" data-selected={selected === row.id}>
                    <RowFile row={row} selected={selected === row.id} params={params} />
                    <div>
                      <StateCell row={row} />
                    </div>
                    <Who row={row} />
                  </li>
                ))}
              </ul>
            ) : (
              <DataTable
                tableId="eds.imports"
                caption={t("caption")}
                scrollLabel={t("caption")}
                className="pf-docs-table pf-import-table"
                columns={columns}
                rows={data.items}
                rowKey={(row) => row.id}
                rowAttrs={(row) => ({ "data-selected": selected === row.id })}
              />
            )}
            {cursors.length > 0 || data.next_cursor ? (
              <nav className="pf-import-pager" aria-label={t("paging.label")}>
                <Button
                  disabled={cursors.length === 0}
                  onClick={() => {
                    setPaging({ key: filterKey, stack: cursors.slice(0, -1) });
                  }}
                >
                  {t("paging.prev")}
                </Button>
                <span className="pf-hint">{t("paging.page", { page: cursors.length + 1 })}</span>
                <Button
                  disabled={!data.next_cursor}
                  onClick={() => {
                    const next = data.next_cursor;
                    if (next) setPaging({ key: filterKey, stack: [...cursors, next] });
                  }}
                >
                  {t("paging.next")}
                </Button>
              </nav>
            ) : null}
          </>
        )
      }
    </QueryState>
  );

  const filterBar = (
    <FilterBar label={t("search.label")}>
      <FilterField id="pf-import-q" label={t("search.label")} grow>
        <Input.Search
          id="pf-import-q"
          allowClear
          value={typed}
          placeholder={t("search.placeholder")}
          onChange={(event) => {
            setTyped(event.target.value);
          }}
        />
      </FilterField>
      <FilterField id="pf-import-type" label={t("filters.type")} width={180}>
        <Select
          id="pf-import-type"
          value={type}
          options={[{ value: ANY, label: t("filters.type") }, ...typeOptions]}
          onChange={(value) => {
            set({ type: value });
          }}
        />
      </FilterField>
      <FilterField id="pf-import-source" label={t("filters.source")} width={180}>
        <Select
          id="pf-import-source"
          value={source}
          options={[
            { value: ANY, label: t("filters.source") },
            ...SOURCES.map((value) => ({ value, label: t(`source.${value}`) })),
          ]}
          onChange={(value) => {
            set({ source: value });
          }}
        />
      </FilterField>
      <FilterField id="pf-import-since" label={t("filters.from")} visibleLabel>
        <DateField
          id="pf-import-since"
          value={since}
          allowClear
          max={until || undefined}
          onChange={(value) => {
            set({ since: value });
          }}
        />
      </FilterField>
      <FilterField id="pf-import-until" label={t("filters.to")} visibleLabel>
        <DateField
          id="pf-import-until"
          value={until}
          allowClear
          min={since || undefined}
          onChange={(value) => {
            set({ until: value });
          }}
        />
      </FilterField>
    </FilterBar>
  );

  // «Мои на проверке» — вид того, кто чужие черновики не проверяет (число пункта меню «Импорт»)
  const ownTab =
    view === "mine_waiting" || (!checksOthersImports(me) && (counts.data?.mine_waiting ?? 0) > 0);
  const tabItems = VIEWS.filter((key) => key !== "mine_waiting" || ownTab).map((key) => ({
    key,
    label: (
      <>
        {t(`tabs.${key}`)}
        {counts.data ? (
          <>
            {" "}
            <span className="pf-hint">{counts.data[key]}</span>
          </>
        ) : null}
      </>
    ),
  }));

  return (
    <PageFrame layout="registry">
      <div className="pf-docs">
        <PageHeader
          title={t("title")}
          {...(canImport
            ? {
                extra: (
                  <Button
                    type="primary"
                    onClick={() => {
                      set({ import: "new" });
                    }}
                  >
                    {t("action")}
                  </Button>
                ),
              }
            : {})}
        />
        <TabsBar
          id="pf-import-tabs"
          label={t("tabs.label")}
          activeKey={view}
          onChange={(key) => {
            set({ view: key === "all" ? null : key });
          }}
          items={tabItems}
          stack
        >
          {filterBar}
          <Card styles={{ body: { padding: 0 } }}>{body}</Card>
        </TabsBar>
        {selected ? <ImportSheet id={selected} /> : null}
        {windowOpen && canImport ? <ImportWindow onClose={closeWindow} /> : null}
      </div>
    </PageFrame>
  );
}

/**
 * Раздел «Импорт»: архив или, при `?review=<id>`, окно проверки этого импорта (ИМП-2Б). Окно — тот же раздел и тот же
 * адрес, поэтому «назад» браузера возвращает в архив.
 */
export function ImportsPage() {
  const [params, setParams] = useSearchParams();
  const review = reviewIdOf(params.get("review"));
  if (!review) return <ImportsArchive />;
  return (
    <ImportReviewPage
      key={review}
      id={review}
      onClose={() => {
        setParams(
          (prev) => {
            const next = new URLSearchParams(prev);
            next.delete("review");
            return next;
          },
          { replace: false },
        );
      }}
    />
  );
}
