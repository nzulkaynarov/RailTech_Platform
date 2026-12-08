import { Button, Card, Input, Select } from "antd";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useSearchParams } from "react-router";

import { canEdit } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { useViewport } from "../../../app/shell/useViewport";
import type {
  LeadRow,
  ListCrmLeadsParams,
  ListCrmLeadsTab,
} from "../../../shared/api/generated/model";
import {
  useGetCrmLeadViewCounts,
  useListCrmLeads,
  useTakeCrmLead,
} from "../../../shared/api/generated/platform-bff";
import { usePollQuery } from "../../../shared/api/polling";
import { useDocumentTitle } from "../../../shared/lib/useDocumentTitle";
import { DataTable, type DataColumn } from "../../../shared/ui/DataTable/DataTable";
import { useSortParam } from "../../../shared/ui/DataTable/sort";
import { ScopedEmptyState } from "../../../shared/ui/ScopedEmptyState";
import { ErrorNote, QueryState } from "../../../shared/ui/FormParts";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { PageHeader } from "../../../shared/ui/PageHeader";
import { PersonCell } from "../../../shared/ui/EntityCell";
import { PersonRefCell } from "../../PersonRefCell";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { TabsBar } from "../../../shared/ui/TabsBar";
import { actionError, channelLabel } from "../messages/labels";
import { durationParts, useNow } from "../messages/sla";
import { canCreateFromLead, canOpenClient } from "../common/access";
import { closedOutcome } from "../common/closedOutcome";
import { Sheet } from "../../../shared/ui/Sheet";
import {
  clientPath,
  parseLead,
  useParamChanger,
  useRefreshCrm,
  withParams,
} from "../common/params";
import { CreateRequest } from "../request/CreateRequest";
import { useFreshGeneration } from "../../../app/shell/useFreshGeneration";
import { NewLeadForm } from "./NewLeadForm";
import { Conversations } from "../messages/MessagesPage";
import { ReopenButton } from "../messages/ReopenButton";
import { type LeadViewKey, parseLeadView, visibleLeadViews, waitMinutes } from "./views";
import { LeadPanel } from "./LeadPanel";

import "../crm.css";
import { FilterBar, FilterField } from "../../../shared/ui/FilterBar";
import { PageFrame } from "../../../shared/ui/PageFrame";
import { TestTag } from "../../../shared/ui/TestTag";

const PAGE_SIZE = 50;
/** Закрытый без работы: отказ или «Передан партнёру» — ни ответа, ни «Взять» */
const isLostOrHanded = (status: string) => status === "lost" || status === "handed_partner";

/** Статус строки: у отброшенного как спам, тест или дубль — тот же итог, что в «Закрыт · …», у отказа — причина под ним */
function ListStatus({ row }: { row: LeadRow }) {
  const { t } = useTranslation("leads");
  return (
    <>
      <StatusTag kind="lead" status={row.status}>
        {row.discarded
          ? closedOutcome(t, { status: row.status, discarded: row.discarded })
          : undefined}
      </StatusTag>
      {row.lost_reason && !row.discarded ? (
        <div className="pf-hint" data-testid="lead-lost-reason">
          {row.lost_reason}
        </div>
      ) : null}
    </>
  );
}

/** Порядок щелчком по шапке (Х-15): ключи, которые принимает BFF `sort` */
const LEAD_SORT_KEYS = ["last_message"] as const;
/** Фильтр «Статус» — статус лида Платформы (параметр `status` адреса, `tab` у BFF) */
const STATUSES = [
  "all",
  "new",
  "dialog",
  "wants_quote",
  "client",
] as const satisfies readonly ListCrmLeadsTab[];
/** Фильтр «Ведёт»: пустой — любой, `me` — мои, `none` — без менеджера */
const OWNERS = ["", "me", "none"] as const;
const CHANNELS = ["telegram", "cabinet", "web", "email", "phone", "referral"] as const;
/** Ширины колонок: статус, ответственный, «Ждёт», действие (UX-1c, S9) */
const COLS = {
  status: 150,
  assigned: 170,
  wait: 110,
  action: 170,
};

function pick<T extends string>(list: readonly T[], value: string | null, fallback: T): T {
  return list.find((item) => item === value) ?? fallback;
}

/**
 * Действие строки по статусу (SPEC-v3 §7.2): «Просит КП» — главная «Создать заявку»; открытая передача от бота —
 * «Забрать» (и сразу в «Ждут ответа»); переписка — «Ответить»; клиент — его карточка.
 */
function RowAction({ row, onError }: { row: LeadRow; onError: (text: string | null) => void }) {
  const { t } = useTranslation(["leads", "messages"]);
  const { me } = useAuth();
  const navigate = useNavigate();
  const refresh = useRefreshCrm();
  const take = useTakeCrmLead();
  const canReply = canEdit(me, "crm.leads");
  const canCreate = canCreateFromLead(me, row.assigned);
  const [params] = useSearchParams();
  const toDialog = `/crm/leads?lead=${row.lead}&chat=1`;
  if (row.status === "wants_quote" && canCreate) {
    return (
      <LinkButton
        type="primary"
        size="small"
        to={`/crm/leads${withParams(params, { lead: row.lead, create: "1", panel: "open", tab: "card" })}`}
        aria-label={t("leads:actions.createLabel", { name: row.name })}
      >
        {t("leads:actions.create")}
      </LinkButton>
    );
  }
  if (row.status === "client" && row.client_id !== null && canOpenClient(me)) {
    return (
      <LinkButton
        size="small"
        to={clientPath(row.client_id)}
        aria-label={t("leads:actions.clientLabel", { name: row.name })}
      >
        {t("leads:actions.client")}
      </LinkButton>
    );
  }
  if (
    !canReply &&
    canEdit(me, "crm.leads.triage") &&
    !row.assigned &&
    !isLostOrHanded(row.status)
  ) {
    // Первая линия (D17G-1): «Разобрать» — в диалог, где «Передать менеджеру» с запиской.
    return (
      <LinkButton
        size="small"
        to={toDialog}
        aria-label={t("leads:actions.triageLabel", { name: row.name })}
      >
        {t("leads:actions.triage")}
      </LinkButton>
    );
  }
  if (isLostOrHanded(row.status)) {
    // Закрытый лид: единственное действие — «Открыть заново», только с правом на лиды
    return canReply ? <ReopenButton lead={row.lead} size="small" /> : null;
  }
  if (!canReply) return null;
  if (row.handoff_open) {
    return (
      <Button
        size="small"
        loading={take.isPending}
        aria-label={t("leads:actions.takeLabel", { name: row.name })}
        onClick={() => {
          onError(null);
          take.mutate(
            { lead: row.lead },
            {
              onSuccess: () => {
                refresh();
                void navigate(toDialog);
              },
              onError: (error) => {
                onError(actionError(t, error));
              },
            },
          );
        }}
      >
        {t("leads:actions.take")}
      </Button>
    );
  }
  return (
    <LinkButton
      size="small"
      to={toDialog}
      aria-label={t("leads:actions.replyLabel", { name: row.name })}
    >
      {t("leads:actions.reply")}
    </LinkButton>
  );
}

function NameCell({
  row,
  params,
  selected,
}: {
  row: LeadRow;
  params: URLSearchParams;
  selected: boolean;
}) {
  const { t } = useTranslation("leads");
  const { mobile } = useViewport();
  return (
    <span className="pf-crm-name">
      <Link
        className="pf-crm-link pf-focusable"
        to={`/crm/leads${withParams(params, {
          lead: row.lead,
          create: null,
          panel: mobile ? null : "open",
          tab: mobile ? null : "card",
        })}`}
        aria-label={t("open", { name: row.name })}
        aria-current={selected ? "true" : undefined}
      >
        {row.name}
      </Link>
      {row.company ? <span className="pf-hint">({row.company})</span> : null}
      <TestTag value={row.is_test} />
      {row.unread ? <StatusTag tone="blue">{t("unread")}</StatusTag> : null}
      {row.overdue ? (
        <StatusTag kind="due" status="overdue">
          {t("overdue")}
        </StatusTag>
      ) : null}
    </span>
  );
}

/** «Запрос» в списке: не больше двух строк (письмо лида из почты бывает в 40 строк), полный текст — в подсказке и в карточке. */
function NeedText({ need }: { need: string | null }) {
  if (!need) return <span aria-hidden="true">—</span>;
  const flat = need.replace(/\s+/g, " ").trim();
  return (
    <span className="pf-crm-need-clamp" title={flat}>
      {flat}
    </span>
  );
}

/** «Ждёт»: сколько клиент ждёт ответа; красным — лид в «Просроченных»; не ждёт — прочерк. */
function WaitCell({ row, view, now }: { row: LeadRow; view: LeadViewKey; now: number }) {
  const { t } = useTranslation("messages");
  const minutes = waitMinutes(row, view, now);
  if (minutes === null) return <span aria-hidden="true">—</span>;
  const { key, values } = durationParts(minutes);
  return (
    <span className="pf-crm-wait" data-late={row.overdue}>
      {t(`duration.${key}`, values)}
    </span>
  );
}

function LeadsTable({
  items,
  selected,
  params,
  view,
  onError,
}: {
  items: readonly LeadRow[];
  selected: string | null;
  params: URLSearchParams;
  view: LeadViewKey;
  onError: (text: string | null) => void;
}) {
  const { t } = useTranslation(["leads", "messages"]);
  const { mobile } = useViewport();
  const navigate = useNavigate();
  const now = useNow();
  // Ширины по типу (COLS, T1); остальное — настройка сотрудника в «Столбцах» (пункт «Т»).
  const columns: DataColumn<LeadRow>[] = [
    {
      id: "name",
      header: t("leads:columns.name"),
      width: null,
      cell: (row) => (
        <PersonCell
          name={row.name}
          caption={`${row.lead} · ${channelLabel(t, row.channel)}`}
          title={<NameCell row={row} params={params} selected={selected === row.lead} />}
        />
      ),
    },
    {
      id: "status",
      header: t("leads:columns.status"),
      width: COLS.status,
      cell: (row) => (
        <>
          <ListStatus row={row} />
        </>
      ),
    },
    {
      id: "need",
      header: t("leads:columns.need"),
      width: null,
      cellClassName: "pf-crm-need",
      cell: (row) => <NeedText need={row.need} />,
    },
    {
      id: "assigned",
      header: t("leads:columns.assigned"),
      width: COLS.assigned,
      cellClassName: "pf-ell",
      cellTitle: (row) => row.assigned?.name ?? t("leads:nobody"),
      cell: (row) =>
        row.assigned ? <PersonRefCell person={row.assigned} caption={null} /> : t("leads:nobody"),
    },
    {
      id: "wait",
      header: t("leads:columns.wait"),
      sortKey: "last_message",
      width: COLS.wait,
      cellClassName: "pf-col-num",
      cell: (row) => <WaitCell row={row} view={view} now={now} />,
    },
    {
      id: "action",
      header: t("leads:columns.action"),
      width: COLS.action,
      cell: (row) => (
        <>
          <RowAction row={row} onError={onError} />
        </>
      ),
    },
  ];
  return (
    <DataTable
      tableId="crm.leads"
      caption={t("leads:caption")}
      scrollLabel={t("leads:tableScroll")}
      className="pf-crm-table"
      flexMin={200}
      sortMode="server"
      columns={columns}
      rows={items}
      rowKey={(row) => row.lead}
      rowAttrs={(row) => ({
        "data-selected": selected === row.lead,
        // Клик по строке открывает карточку справа; ссылки и кнопки внутри строки работают как обычно
        onClick: (event) => {
          if ((event.target as HTMLElement).closest("a, button, input, [role='button']")) return;
          void navigate(
            `/crm/leads${withParams(params, {
              lead: row.lead,
              create: null,
              panel: mobile ? null : "open",
              tab: mobile ? null : "card",
            })}`,
          );
        },
      })}
    />
  );
}

function LeadsList({
  items,
  selected,
  params,
  view,
  onError,
}: {
  items: readonly LeadRow[];
  selected: string | null;
  params: URLSearchParams;
  view: LeadViewKey;
  onError: (text: string | null) => void;
}) {
  const { t } = useTranslation(["leads", "messages"]);
  const now = useNow();
  return (
    <ul className="pf-crm-list" aria-label={t("leads:listLabel")}>
      {items.map((row) => (
        <li key={row.lead} className="pf-crm-item" data-selected={selected === row.lead}>
          <div className="pf-crm-item-head">
            <ListStatus row={row} />
            <span className="pf-hint">{row.lead}</span>
          </div>
          <NameCell row={row} params={params} selected={selected === row.lead} />
          {row.need ? (
            <div className="pf-crm-need">
              <NeedText need={row.need} />
            </div>
          ) : null}
          <div className="pf-crm-item-meta">
            <span>{channelLabel(t, row.channel)}</span>
            <span>{row.assigned?.name ?? t("leads:nobody")}</span>
            <WaitCell row={row} view={view} now={now} />
          </div>
          <div>
            <RowAction row={row} onError={onError} />
          </div>
        </li>
      ))}
    </ul>
  );
}

/**
 * Клиенты · Лиды (SPEC-v3 §7.2, ЛИД-2): один ряд видов с числами («Ждут ответа» по умолчанию · Мои · Без менеджера ·
 * Просроченные · Все · Закрытые), фильтры «Статус», «Канал», «Ведёт» и поиск над той же таблицей, колонка «Ждёт». Вид —
 * параметр сервера (`view`), число у вида то же, что в меню и на «Главной». Клик по строке — карточка лида в боковом окне
 * (на телефоне — лист на весь экран); «Создать заявку» — форма там же. Адрес `/crm/leads/L-2041` и `?lead=L-2041`
 * открывают карточку (поиск ⌘K, колокольчик, очередь); `?lead=…&chat=1` — диалог с ответом клиенту. Старые адреса
 * (`?scope=…`) перенаправляет `legacyRedirects`.
 */
export function LeadsPage({ objectId }: { objectId?: string | undefined }) {
  const { t } = useTranslation(["leads", "modules", "messages"]);
  const { mobile } = useViewport();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const change = useParamChanger();
  const title = t("modules:crm.sections.leads");
  useDocumentTitle(title);
  const [actionFailure, setActionFailure] = useState<string | null>(null);

  const status = pick(STATUSES, params.get("status"), "all");
  const channel = pick(["", ...CHANNELS], params.get("channel"), "");
  const owner = pick(OWNERS, params.get("owner"), "");
  const q = params.get("q") ?? "";
  const offset = Math.max(0, Number(params.get("offset") ?? "0") || 0);
  const sort = useSortParam(LEAD_SORT_KEYS);
  const lead = parseLead(objectId) ?? parseLead(params.get("lead"));
  // Диалог с ответом клиенту: список переписок и лента выбранного лида (`?lead=…&chat=1`)
  const chat = params.get("chat") === "1";
  const poll = usePollQuery();
  const counts = useGetCrmLeadViewCounts({ query: { ...poll, enabled: !chat } });
  const views = visibleLeadViews(counts.data);
  // «Команда» без зоны (адрес чужой или зону сняли) — обычные «Ждут ответа»: пустого вида не показываем
  const requested = parseLeadView(params.get("view"));
  const view =
    requested === "team" && counts.data && !views.includes("team") ? "waiting" : requested;
  const creating = lead !== null && params.get("create") === "1";
  // «Создать · Лид» из окна «Создать» (план 2026-11-12 п. 0.1)
  const newLead = lead === null && params.get("new") === "1";
  // «Создать · Лид» второй раз, пока форма открыта, начинает форму заново (метка `fresh` меню «Создать»)
  const freshForm = useFreshGeneration();
  // «В заявку» у файла клиента в диалоге: `letter=<сообщение>-<вложение>`
  const letterHit = /^(\d{1,12})-(\d{1,3})$/.exec(params.get("letter") ?? "");
  const letterFrom = letterHit
    ? { message: Number(letterHit[1]), index: Number(letterHit[2]) }
    : null;

  const query: ListCrmLeadsParams = useMemo(
    () => ({
      view,
      tab: status,
      ...(owner ? { owner } : {}),
      ...(channel ? { channel } : {}),
      ...(q ? { q } : {}),
      ...(sort ? { sort } : {}),
      offset,
      limit: PAGE_SIZE,
    }),
    [view, status, owner, channel, q, sort, offset],
  );
  const list = useListCrmLeads(query, { query: { ...poll, enabled: !chat } });
  const filtered = status !== "all" || owner !== "" || channel !== "" || q !== "";

  const close = () => {
    if (objectId !== undefined) {
      const next = new URLSearchParams(params);
      for (const key of ["lead", "create", "letter", "panel", "tab", "chat"]) next.delete(key);
      const text = next.toString();
      void navigate(`/crm/leads${text ? `?${text}` : ""}`, { replace: true });
      return;
    }
    change({ lead: null, create: null, letter: null, panel: null, tab: null, chat: null });
  };

  if (chat) {
    return (
      <PageFrame layout="registry">
        <div className="pf-crm">
          {mobile ? null : (
            <>
              <PageHeader title={title} />
              <FilterBar>
                <LinkButton to={`/crm/leads${withParams(params, { lead: null, chat: null })}`}>
                  {t("leads:back")}
                </LinkButton>
              </FilterBar>
            </>
          )}
          <Conversations />
        </div>
      </PageFrame>
    );
  }

  const labels = {
    retry: t("leads:retry"),
    loadError: { title: t("leads:loadError.title"), text: t("leads:loadError.text") },
    unavailable: { title: t("leads:loadError.title"), text: t("leads:loadError.text") },
    forbidden: { title: t("leads:loadError.title"), text: t("leads:loadError.text") },
  };

  const body = (
    <QueryState query={list} labels={labels} rows={PAGE_SIZE}>
      {(data) =>
        data.items.length === 0 ? (
          <ScopedEmptyState
            scoped={!filtered}
            title={t(
              filtered
                ? "leads:empty.filteredTitle"
                : view === "waiting"
                  ? "leads:empty.waitingTitle"
                  : "leads:empty.title",
            )}
            text={t(
              filtered
                ? "leads:empty.filteredText"
                : view === "waiting"
                  ? "leads:empty.waitingText"
                  : "leads:empty.text",
            )}
          />
        ) : (
          <>
            {mobile ? (
              <LeadsList
                items={data.items}
                selected={lead}
                params={params}
                view={view}
                onError={setActionFailure}
              />
            ) : (
              <LeadsTable
                items={data.items}
                selected={lead}
                params={params}
                view={view}
                onError={setActionFailure}
              />
            )}
            {data.total > PAGE_SIZE ? (
              <nav className="pf-crm-pager" aria-label={t("leads:paging.label")}>
                <Button
                  disabled={offset === 0}
                  onClick={() => {
                    change({ offset: offset - PAGE_SIZE > 0 ? String(offset - PAGE_SIZE) : null });
                  }}
                >
                  {t("leads:paging.prev")}
                </Button>
                <span className="pf-hint">
                  {t("leads:paging.range", {
                    from: offset + 1,
                    to: Math.min(offset + PAGE_SIZE, data.total),
                    total: data.total,
                  })}
                </span>
                <Button
                  disabled={offset + PAGE_SIZE >= data.total}
                  onClick={() => {
                    change({ offset: String(offset + PAGE_SIZE) });
                  }}
                >
                  {t("leads:paging.next")}
                </Button>
              </nav>
            ) : null}
          </>
        )
      }
    </QueryState>
  );

  const switchView = (key: string) => {
    change({
      view: key === "waiting" ? null : key,
      offset: null,
      lead: null,
      panel: null,
      tab: null,
    });
  };
  const viewLabel = (key: LeadViewKey) => {
    const count = counts.data?.[key];
    return (
      <span>
        {t(`leads:views.${key}`)}
        {count === undefined ? null : (
          <>
            {" "}
            <span className="pf-crm-view-count">{count}</span>
          </>
        )}
      </span>
    );
  };

  const filterBar = (
    <FilterBar tools>
      {mobile ? (
        <FilterField id="pf-leads-view" label={t("leads:views.label")}>
          <Select
            id="pf-leads-view"
            value={view}
            options={views.map((value) => ({ value, label: viewLabel(value) }))}
            onChange={switchView}
          />
        </FilterField>
      ) : null}
      <FilterField id="pf-leads-q" label={t("leads:search.label")} grow>
        <Input.Search
          id="pf-leads-q"
          defaultValue={q}
          allowClear
          placeholder={t("leads:search.placeholder")}
          onSearch={(value) => {
            change({ q: value.trim() ? value.trim() : null, offset: null });
          }}
        />
      </FilterField>
      <FilterField id="pf-leads-status" label={t("leads:status.label")}>
        <Select
          id="pf-leads-status"
          value={status}
          options={STATUSES.map((value) => ({
            value,
            label: value === "all" ? t("leads:status.any") : t(`leads:tabs.${value}`),
          }))}
          onChange={(value) => {
            change({ status: value === "all" ? null : value, offset: null });
          }}
        />
      </FilterField>
      <FilterField id="pf-leads-channel" label={t("leads:channel.label")}>
        <Select
          id="pf-leads-channel"
          value={channel}
          options={[
            { value: "", label: t("leads:channel.any") },
            ...CHANNELS.map((value) => ({ value, label: channelLabel(t, value) })),
          ]}
          onChange={(value) => {
            change({ channel: value === "" ? null : value, offset: null });
          }}
        />
      </FilterField>
      <FilterField id="pf-leads-owner" label={t("leads:owner.label")}>
        <Select
          id="pf-leads-owner"
          value={owner}
          options={OWNERS.map((value) => ({
            value,
            label: t(`leads:owner.${value === "" ? "any" : value}`),
          }))}
          onChange={(value) => {
            change({ owner: value === "" ? null : value, offset: null });
          }}
        />
      </FilterField>
    </FilterBar>
  );
  const listCard = <Card styles={{ body: { padding: 0 } }}>{body}</Card>;

  return (
    <div className="pf-crm">
      <PageHeader title={title} />
      <ErrorNote message={actionFailure} />
      {mobile ? (
        <>
          {filterBar}
          {listCard}
        </>
      ) : (
        // Один ряд видов с числами, под ним строка фильтров и рамка списка
        <TabsBar
          id="pf-leads-views"
          label={t("leads:views.label")}
          activeKey={view}
          onChange={switchView}
          items={views.map((key) => ({ key, label: viewLabel(key) }))}
          stack
        >
          {filterBar}
          {listCard}
        </TabsBar>
      )}
      {newLead ? (
        <Sheet
          label={t("leads:newLead.title")}
          onClose={() => {
            change({ new: null, panel: null, tab: null });
          }}
        >
          <NewLeadForm
            key={`new-${String(freshForm)}`}
            onCancel={() => {
              change({ new: null, panel: null, tab: null });
            }}
          />
        </Sheet>
      ) : null}
      {lead ? (
        <Sheet label={t(creating ? "request:title" : "leads:card.label")} onClose={close}>
          {creating ? (
            <CreateRequest
              key={`create-${lead}`}
              lead={lead}
              clientId={null}
              letterFrom={letterFrom}
              onCancel={() => {
                change({ create: null, letter: null });
              }}
            />
          ) : (
            <LeadPanel key={lead} lead={lead} onClose={close} />
          )}
        </Sheet>
      ) : null}
    </div>
  );
}
