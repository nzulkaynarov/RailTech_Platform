import { useQueryClient } from "@tanstack/react-query";
import { Button, Card, Input, Select, Space, Tag } from "antd";
import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useSearchParams } from "react-router";

import { useFreshGeneration } from "../../../app/shell/useFreshGeneration";
import { useViewport } from "../../../app/shell/useViewport";
import type { CounterpartyRow } from "../../../shared/api/generated/model";
import { canEdit, canSee } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import {
  getGetCounterpartyCountsQueryKey,
  useGetCounterpartyCounts,
  useListCounterparties,
} from "../../../shared/api/generated/platform-bff";
import { useDocumentTitle } from "../../../shared/lib/useDocumentTitle";
import { useFormat } from "../../../shared/lib/useFormat";
import { CompanyCell } from "../../../shared/ui/EntityCell";
import { DataTable, type DataColumn } from "../../../shared/ui/DataTable/DataTable";
import { EmptyState } from "../../../shared/ui/EmptyState";
import { QueryState } from "../../../shared/ui/FormParts";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { PageHeader } from "../../../shared/ui/PageHeader";
import { TabsBar } from "../../../shared/ui/TabsBar";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { BankChangesPanel } from "../../eds/payments/BankChangesPanel";
import { PartnerApplicationsPanel } from "../../erp/catalog/PartnerApplicationsPanel";
import { SupplierForm } from "../../erp/catalog/supplierForms";
import { Sheet } from "../../../shared/ui/Sheet";
import { parseClientId, useParamChanger, withParams } from "../common/params";
import { CreateRequest } from "../request/CreateRequest";
import { CounterpartyCard } from "./CounterpartyCard";
import { invalidateCounterpartyTables } from "./invalidate";
import {
  type CounterpartyViewKey,
  type TableView,
  fillsByRequest,
  PAGE_SIZE,
  legacyKindSearch,
  parseCounterpartyView,
  shownViews,
} from "./counterpartyViews";

import "../../eds/payments/payments.css";
import "../../erp/catalog/catalog.css";
import "../crm.css";
import { FilterBar, FilterField } from "../../../shared/ui/FilterBar";
import { PageFrame } from "../../../shared/ui/PageFrame";

/** Ширины колонок: название, ИНН, заявки, ERP, последняя активность (UX-1c, S9; по типу — platform-frontend.md §4.2) */
const COLS = {
  kind: 150,
  requests: 160,
  erp: 170,
  last: 200,
};

/** Партнёр без клиента: строка той же формы, отрицательный id отличает её от клиента CRM. */
function isPartnerOnly(row: CounterpartyRow): boolean {
  return row.id < 0;
}

function RelationTag({ kind }: { kind: CounterpartyRow["relation"] }) {
  const { t } = useTranslation("clients");
  // Ролей у компании нет (роль клиента сняли, партнёрской не было): тип не выдумываем, одно действие в карточке
  return <Tag>{t(`kinds.${kind}`)}</Tag>;
}

function PriceTermsTag({ terms }: { terms: CounterpartyRow["price_terms"] }) {
  const { t } = useTranslation("catalog");
  const { dash } = useFormat();
  if (!terms) return <span aria-hidden="true">{dash}</span>;
  if (terms.expired_count > 0)
    return (
      <StatusTag kind="validity" status="expired">
        {t("suppliers.expired", { count: terms.expired_count })}
      </StatusTag>
    );
  if (terms.expiring_count > 0)
    return (
      <StatusTag kind="validity" status="expiring">
        {t("suppliers.expiring", { count: terms.expiring_count })}
      </StatusTag>
    );
  return (
    <StatusTag kind="validity" status="ok">
      {t("suppliers.allValid")}
    </StatusTag>
  );
}

function StateTag({ row }: { row: CounterpartyRow }) {
  const { t } = useTranslation("clients");
  // Х-8: отметка «Не работать» важнее остальных состояний — её видно в списке без открытия карточки
  if (row.do_not_work)
    return (
      <StatusTag kind="access" status="error">
        {t("kinds.do_not_work")}
      </StatusTag>
    );
  if (isPartnerOnly(row)) return <PriceTermsTag terms={row.price_terms} />;
  if (row.handoff_status === "failed")
    return (
      <StatusTag kind="access" status="error">
        {t("handoff.failed")}
      </StatusTag>
    );
  if (row.handoff_status === "pending")
    return (
      <StatusTag kind="access" status="pending">
        {t("handoff.pending")}
      </StatusTag>
    );
  return row.in_erp ? (
    <StatusTag kind="access" status="yes">
      {t("inErp")}
    </StatusTag>
  ) : (
    <StatusTag kind="access" status="no">
      {t("notInErp")}
    </StatusTag>
  );
}

function NameLink({
  row,
  params,
  selected,
}: {
  row: CounterpartyRow;
  params: URLSearchParams;
  selected: boolean;
}) {
  const { t } = useTranslation("clients");
  const { mobile } = useViewport();
  const partner = isPartnerOnly(row);
  return (
    <Link
      className="pf-crm-link pf-focusable"
      to={`/crm/clients${withParams(params, {
        client: partner ? null : String(row.id),
        partner: partner ? String(-row.id) : null,
        create: null,
        add: null,
        panel: mobile ? null : "open",
        tab: mobile ? null : "card",
      })}`}
      aria-label={t("open", { name: row.name })}
      aria-current={selected ? "true" : undefined}
    >
      {row.name}
    </Link>
  );
}

function Activity({ row }: { row: CounterpartyRow }) {
  const fmt = useFormat();
  return row.last_activity_at ? (
    <span>{fmt.listDate(row.last_activity_at)}</span>
  ) : (
    <span aria-hidden="true">{fmt.dash}</span>
  );
}

/**
 * Клиенты · Клиенты (SPEC-v3 §7.2): список компаний с поиском по названию и ИНН; клик — карточка 360° в боковом окне (на
 * телефоне — лист на весь экран), оттуда «Новая заявка для клиента». Адрес `/crm/clients/42` (поиск ⌘K) и `?client=42`
 * открывают карточку.
 */
export function ClientsPage({ objectId }: { objectId?: string | undefined }) {
  const fmt = useFormat();
  const { t } = useTranslation(["clients", "modules", "request"]);
  const { mobile } = useViewport();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const change = useParamChanger();
  const title = t("modules:crm.sections.clients");
  useDocumentTitle(title);
  const q = params.get("q") ?? "";
  const { me } = useAuth();
  const queryClient = useQueryClient();
  // Старый адрес `?kind=…` (до КОНТР-1) переезжает на `?view=…`
  const legacy = legacyKindSearch(params);
  useEffect(() => {
    if (legacy !== undefined) void navigate({ search: legacy }, { replace: true });
  }, [legacy, navigate]);
  // Виды и их числа — одним запросом; нет раздела — вида нет (КОНТР-1)
  const counts = useGetCounterpartyCounts();
  const shown = shownViews(counts.data);
  const view = parseCounterpartyView(params.get("view"), shown);
  const tableView: TableView | null = view === "waiting" ? null : view;
  const page = Math.max(1, Number(params.get("page") ?? "1") || 1);
  const list = useListCounterparties(
    { view: tableView ?? "all", ...(q ? { q } : {}), page, page_size: PAGE_SIZE },
    { query: { enabled: tableView !== null && (counts.isSuccess || counts.isError) } },
  );
  // Решили заявку или реквизиты в очереди «Ждут решения» — число у вида меняется сразу
  useEffect(() => {
    const queues = ["/erp/catalog/partner-applications", "/eds/payments/bank-changes"];
    return queryClient.getQueryCache().subscribe((event) => {
      const key: unknown = (event.query.queryKey as readonly unknown[])[0];
      if (
        event.type === "updated" &&
        event.action.type === "success" &&
        typeof key === "string" &&
        queues.some((queue) => key.endsWith(queue))
      ) {
        void queryClient.invalidateQueries({ queryKey: getGetCounterpartyCountsQueryKey() });
      }
    });
  }, [queryClient]);
  const seesApplications =
    canSee(me, { resource: "erp.stock" }) || canSee(me, { resource: "eds.visa.legal" });
  const seesBankChanges = canSee(me, { resource: "eds.payments" });
  const selected = parseClientId(objectId) ?? parseClientId(params.get("client"));
  // «Добавить партнёра» — форма секциями в боковом окне (§4.1a), по адресу `?partner=new`
  const addingPartner = params.get("partner") === "new";
  const partner = addingPartner ? null : params.get("partner");
  const creating = selected !== null && params.get("create") === "1";
  // «Создать · Заявка» из окна «Создать» (план 2026-11-12 п. 0.1): клиент выбирается в самой форме.
  const newRequest = selected === null && params.get("create") === "1";
  // «Создать · Заявка» второй раз, пока форма открыта, начинает форму заново (метка `fresh` меню «Создать»)
  const freshForm = useFreshGeneration();

  const isOpen = (row: CounterpartyRow): boolean =>
    isPartnerOnly(row) ? partner === String(-row.id) : selected === row.id;

  const close = () => {
    if (objectId !== undefined) {
      const next = new URLSearchParams(params);
      for (const key of ["client", "partner", "create", "template", "panel", "tab", "add"])
        next.delete(key);
      const text = next.toString();
      void navigate(`/crm/clients${text ? `?${text}` : ""}`, { replace: true });
      return;
    }
    change({
      client: null,
      partner: null,
      create: null,
      template: null,
      panel: null,
      tab: null,
      add: null,
    });
  };

  const labels = {
    retry: t("clients:retry"),
    loadError: { title: t("clients:loadError.title"), text: t("clients:loadError.text") },
    unavailable: { title: t("clients:loadError.title"), text: t("clients:loadError.text") },
    forbidden: { title: t("clients:loadError.title"), text: t("clients:loadError.text") },
  };

  // Ширины по типу (COLS, T1); остальное — настройка сотрудника в «Столбцах» (пункт «Т»).
  const columns: DataColumn<CounterpartyRow>[] = [
    {
      id: "name",
      header: t("clients:columns.name"),
      width: null,
      cellClassName: "pf-crm-wrap",
      cell: (row) => (
        <CompanyCell
          name={row.name}
          inn={row.inn}
          innLabel={t("clients:columns.inn")}
          logoUrl={row.logo_url}
          title={<NameLink row={row} params={params} selected={isOpen(row)} />}
        />
      ),
    },
    {
      id: "kind",
      header: t("clients:kinds.column"),
      width: COLS.kind,
      cell: (row) => (
        <>
          <RelationTag kind={row.relation} />
        </>
      ),
    },
    {
      id: "requests",
      header: t("clients:columns.requests"),
      width: COLS.requests,
      numeric: true,
      cell: (row) => (isPartnerOnly(row) ? fmt.dash : fmt.positive(row.open_requests)),
    },
    {
      id: "erp",
      header: t("clients:columns.erp"),
      width: COLS.erp,
      cell: (row) => (
        <>
          <StateTag row={row} />
        </>
      ),
    },
    {
      id: "last",
      header: t("clients:columns.last"),
      width: COLS.last,
      cell: (row) => (
        <>
          <Activity row={row} />
        </>
      ),
    },
  ];
  const switchView = (key: string) => {
    change({
      view: key === shown[0] ? null : key,
      page: null,
      client: null,
      partner: null,
      create: null,
      template: null,
      panel: null,
      tab: null,
    });
  };
  const viewText = (key: CounterpartyViewKey) => {
    const count = counts.data?.[key];
    const name = t(`clients:kinds.${key}`);
    return count === undefined || count === null ? name : `${name} ${String(count)}`;
  };
  const viewLabel = (key: CounterpartyViewKey) => {
    const count = counts.data?.[key];
    return (
      <span>
        {t(`clients:kinds.${key}`)}
        {count === undefined || count === null ? null : (
          <>
            {" "}
            <span className="pf-crm-view-count">{count}</span>
          </>
        )}
      </span>
    );
  };
  const viewItems = (shown.length > 0 ? shown : [view]).map((key) => ({
    key,
    label: viewLabel(key),
  }));

  const pager = (total: number) =>
    total > PAGE_SIZE ? (
      <nav className="pf-crm-pager" aria-label={t("clients:paging.label")}>
        <Button
          disabled={page <= 1}
          onClick={() => {
            change({ page: page > 2 ? String(page - 1) : null });
          }}
        >
          {t("clients:paging.prev")}
        </Button>
        <span className="pf-hint">
          {t("clients:paging.range", {
            from: (page - 1) * PAGE_SIZE + 1,
            to: Math.min(page * PAGE_SIZE, total),
            total,
          })}
        </span>
        <Button
          disabled={page * PAGE_SIZE >= total}
          onClick={() => {
            change({ page: String(page + 1) });
          }}
        >
          {t("clients:paging.next")}
        </Button>
      </nav>
    ) : null;

  // «Ждут решения»: заявки партнёров на подключение и смена реквизитов — одна очередь, действия прежние
  const queue = (
    <>
      {seesApplications ? (
        <section aria-labelledby="pf-clients-queue-applications">
          <h2 id="pf-clients-queue-applications" className="pf-crm-queue-title">
            {t("clients:kinds.applications")}
          </h2>
          <PartnerApplicationsPanel defaultFilter="waiting" />
        </section>
      ) : null}
      {seesBankChanges ? (
        <section aria-labelledby="pf-clients-queue-bank">
          <h2 id="pf-clients-queue-bank" className="pf-crm-queue-title">
            {t("clients:kinds.bank_changes")}
          </h2>
          <BankChangesPanel />
        </section>
      ) : null}
    </>
  );

  // Клиент заводится вместе с заявкой: тот же адрес и то же право, что у «Создать · Заявка»
  const newRequestTo = mobile
    ? "/crm/clients?create=1"
    : "/crm/clients?create=1&panel=open&tab=card";
  const newRequestButton = canEdit(me, "crm.clients") ? (
    <LinkButton type="primary" to={newRequestTo}>
      {t("clients:newRequestAction")}
    </LinkButton>
  ) : undefined;

  const table = (
    <Card styles={{ body: { padding: 0 } }}>
      <QueryState query={list} labels={labels} rows={20}>
        {(data) =>
          data.items.length === 0 ? (
            <EmptyState
              title={t(
                q ? "clients:empty.filteredTitle" : `clients:empty.views.${data.view}.title`,
              )}
              text={t(q ? "clients:empty.filteredText" : `clients:empty.views.${data.view}.text`)}
              action={!q && fillsByRequest(data.view) ? newRequestButton : undefined}
            />
          ) : (
            <>
              {mobile ? (
                <ul className="pf-crm-list" aria-label={t("clients:listLabel")}>
                  {data.items.map((row) => (
                    <li key={row.id} className="pf-crm-item" data-selected={isOpen(row)}>
                      <div className="pf-crm-item-head">
                        <RelationTag kind={row.relation} />
                        <StateTag row={row} />
                      </div>
                      <CompanyCell
                        name={row.name}
                        inn={row.inn}
                        innLabel={t("clients:columns.inn")}
                        logoUrl={row.logo_url}
                        title={<NameLink row={row} params={params} selected={isOpen(row)} />}
                      />
                      <div className="pf-crm-item-meta">
                        {isPartnerOnly(row) || !row.open_requests ? null : (
                          <span>
                            {t("clients:columns.requests")}: {fmt.positive(row.open_requests)}
                          </span>
                        )}
                        <Activity row={row} />
                      </div>
                    </li>
                  ))}
                </ul>
              ) : (
                <DataTable
                  tableId="crm.clients"
                  caption={t("clients:caption")}
                  scrollLabel={t("clients:tableScroll")}
                  className="pf-crm-table"
                  flexMin={240}
                  columns={columns}
                  rows={data.items}
                  rowKey={(row) => String(row.id)}
                  rowAttrs={(row) => ({
                    "data-selected": isOpen(row),
                  })}
                />
              )}
              {pager(data.total)}
            </>
          )
        }
      </QueryState>
    </Card>
  );

  const search =
    tableView === null ? null : (
      <FilterField id="pf-clients-q" label={t("clients:search.label")} grow>
        <Input.Search
          id="pf-clients-q"
          defaultValue={q}
          allowClear
          placeholder={t("clients:search.placeholder")}
          onSearch={(value) => {
            change({ q: value.trim() ? value.trim() : null, page: null });
          }}
        />
      </FilterField>
    );
  const filterBar =
    mobile || search !== null ? (
      <FilterBar tools>
        {mobile ? (
          <FilterField id="pf-clients-view" label={t("clients:kinds.filter")}>
            <Select
              id="pf-clients-view"
              value={view}
              options={viewItems.map((item) => ({
                value: item.key,
                // Строкой: у узла в подписи антовский список подписывает пункт его значением («waiting»)
                label: viewText(item.key),
              }))}
              onChange={switchView}
            />
          </FilterField>
        ) : null}
        {search}
      </FilterBar>
    ) : null;
  const body = tableView === null ? queue : table;
  const filtersAndBody = mobile ? (
    <>
      {filterBar}
      {body}
    </>
  ) : (
    // Один ряд видов с числами, под ним поиск и таблица (как «Лиды»)
    <TabsBar
      id="pf-clients-views"
      label={t("clients:kinds.filter")}
      activeKey={view}
      onChange={switchView}
      items={viewItems}
      stack
    >
      {filterBar}
      {body}
    </TabsBar>
  );
  return (
    <PageFrame layout="registry">
      <div className="pf-crm">
        <PageHeader
          title={title}
          extra={
            newRequestButton || canEdit(me, "erp.stock") ? (
              <Space wrap>
                {newRequestButton}
                {canEdit(me, "erp.stock") ? (
                  <Button
                    onClick={() => {
                      change({
                        client: null,
                        partner: "new",
                        create: null,
                        panel: mobile ? null : "open",
                        tab: mobile ? null : "card",
                      });
                    }}
                  >
                    {t("clients:addPartner")}
                  </Button>
                ) : null}
              </Space>
            ) : undefined
          }
        />
        {filtersAndBody}
        {partner !== null ? (
          <Sheet label={t("clients:counterparty.label")} onClose={close}>
            <CounterpartyCard key={`p-${partner}`} companyId={partner} onClose={close} />
          </Sheet>
        ) : null}
        {addingPartner ? (
          <Sheet label={t("catalog:supplierForm.addTitle")} onClose={close}>
            <SupplierForm
              onClose={close}
              onSaved={(saved) => {
                invalidateCounterpartyTables(queryClient);
                change({
                  partner: saved.id,
                  panel: mobile ? null : "open",
                  tab: mobile ? null : "card",
                });
              }}
            />
          </Sheet>
        ) : null}
        {newRequest ? (
          <Sheet label={t("request:title")} onClose={close}>
            <CreateRequest
              key={`create-new-${String(freshForm)}`}
              lead={null}
              clientId={null}
              template={params.get("template")}
              onCancel={close}
            />
          </Sheet>
        ) : null}
        {selected !== null ? (
          <Sheet
            label={t(creating ? "request:title" : "clients:counterparty.label")}
            onClose={close}
          >
            {creating ? (
              <CreateRequest
                key={`create-${String(selected)}`}
                lead={null}
                clientId={selected}
                template={params.get("template")}
                onCancel={() => {
                  change({ create: null, template: null });
                }}
              />
            ) : (
              <CounterpartyCard key={`c-${String(selected)}`} clientId={selected} onClose={close} />
            )}
          </Sheet>
        ) : null}
      </div>
    </PageFrame>
  );
}
