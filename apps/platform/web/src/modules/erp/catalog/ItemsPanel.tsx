import { App, Button, Checkbox, Drawer, Input, Select } from "antd";
import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useSearchParams } from "react-router";
import { useQueryClient } from "@tanstack/react-query";

import { useAuth } from "../../../app/auth/useAuth";
import { canEdit } from "../../../app/access";
import { useViewport } from "../../../app/shell/useViewport";
import type {
  CatalogItem,
  CatalogItemDetail,
  CatalogItemKind,
  CatalogProposal,
  ListCatalogItemsParams,
} from "../../../shared/api/generated/model";
import { ClientReceives } from "../../../shared/ui/ClientReceives";
import {
  getGetCatalogItemQueryKey,
  getListCatalogItemsQueryKey,
  useAcceptCatalogProposal,
  useCreateCatalogItem,
  useGetCatalogItem,
  useGetCatalogLookups,
  useGetCatalogReviewScope,
  useListCatalogItems,
  usePublishCatalogItem,
  useRejectCatalogProposal,
  useUnpublishCatalogItem,
  useUpdateCatalogItem,
} from "../../../shared/api/generated/platform-bff";
import { ApiError } from "../../../shared/api/errors";
import { useFormat } from "../../../shared/lib/useFormat";
import { DefinitionList } from "../../../shared/ui/DefinitionList";
import { EmptyState } from "../../../shared/ui/EmptyState";
import { FormField, QueryState } from "../../../shared/ui/FormParts";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { TabsBar } from "../../../shared/ui/TabsBar";
import {
  type Column,
  DataList,
  FormPanel,
  PAGE_SIZE,
  PanelTable,
  Pager,
  PriceCell,
  ValidityTag,
} from "./common";
import { catalogErrorText, errorFields } from "./errors";
import { BrandPicker } from "./BrandPicker";
import { MXIK_CODE, MxikField, type MxikValue } from "./MxikField";
import { useDebounced } from "./useDebounced";
import { KINDS } from "./kinds";
import { localName } from "../../eds/dictionaries";
import { ItemDocs } from "./ItemDocs";
import { ItemPhotos } from "./ItemPhotos";
import { ArchiveControls, CatalogBulkBar } from "./ArchiveActions";
import { ProvenanceTab } from "./ProvenanceTab";
import { ReviewBatchResult, ReviewBulkBar } from "./ReviewBulk";
import { useListSelection } from "./useListSelection";
import { queryLabels } from "./labels";
import {
  CatalogPriceValue,
  DueCell,
  QueueSwitch,
  type QueueView,
  ReturnButton,
  ReviewBlock,
  PartnerUnreachable,
} from "./ReviewQueue";
import { DuplicateHint } from "./RequestsQueue";
import { useRequestsColumns } from "./useRequestsQueue";
import { ItemCell } from "../../../shared/ui/EntityCell";
import { FilterBar, FilterField } from "../../../shared/ui/FilterBar";
import { UnitLabel } from "../../../shared/ui/UnitLabel";
import { unitOf } from "../../../shared/lib/unit";
import { offerLeadText, offerQuotaText } from "./offerText";
import { useSortParam } from "../../../shared/ui/DataTable/sort";

/** Порядок щелчком по шапке (Х-15): ключи, которые принимает BFF `sort` */
const ITEM_SORT_KEYS = ["name"] as const;

export function KindTag({ kind }: { kind: CatalogItemKind }) {
  const { t } = useTranslation("catalog");
  return (
    <StatusTag kind="itemKind" status={kind}>
      {t(`kinds.${kind}`)}
    </StatusTag>
  );
}

/** Расчёт · Номенклатура: поиск и фильтр позиций, карточка в боковом окне, добавление и правка (D2-3). */
export function ItemsPanel() {
  const { t } = useTranslation("catalog");
  const { date, number } = useFormat();
  const { me: staff } = useAuth();
  // CATALOG-REVIEW-BATCH-1: партнёр очереди проверки
  const [partner, setPartner] = useState<string | undefined>(undefined);
  const [params, setParams] = useSearchParams();
  const [text, setText] = useState("");
  const [kind, setKind] = useState<CatalogItemKind | undefined>(undefined);
  const [category, setCategory] = useState<string | undefined>(undefined);
  // Номер страницы относится к порядку, при котором выбран: другой порядок — снова первая страница (Х-15)
  const sort = useSortParam(ITEM_SORT_KEYS);
  const [pageAt, setPageAt] = useState<{ page: number; sort: string | undefined }>({
    page: 1,
    sort: undefined,
  });
  const page = pageAt.sort === sort ? pageAt.page : 1;
  const setPage = (next: number) => {
    setPageAt({ page: next, sort });
  };
  // «Добавить позицию» живёт в шапке экрана (одна главная кнопка), форма открывается адресом `?new=item`
  const creating = params.get("new") === "item";
  const setCreating = (on: boolean) => {
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (on) next.set("new", "item");
        else next.delete("new");
        return next;
      },
      { replace: true },
    );
  };
  const q = useDebounced(text.trim());
  const lookups = useGetCatalogLookups();
  // CAT-1: «На одобрении» — позиции с изменениями от поставщиков; фильтр в адресе (на него ведёт отчёт загрузки).
  const pending = params.get("proposals") === "pending";
  // PART-3: очередь проверки партнёров — «Ждут проверки» (старые отправки сверху, срок и полнота в строке)
  const review = params.get("review");
  // CATALOG-ARCHIVE-1: «В архиве» — тот же список с `status=archived`, адрес `?status=archived`
  const archived = params.get("status") === "archived";
  const view: QueueView = archived
    ? "archived"
    : review === "waiting" || review === "requests"
      ? review
      : "all";
  // Общий список и архив: одни фильтры и порядок; очереди проверки и заявок — свои
  const plain = view === "all" || view === "archived";
  const waiting = view === "waiting";
  // ADR-0027: «Новые из заявок» — черновики из строк расчёта и КП, самые спрашиваемые сверху
  const requests = view === "requests";
  const requestsColumns = useRequestsColumns();
  // Всё, что определяет список: поиск — и набранный, и уже применённый (между ними строки ещё прежние)
  const listAt = (at: number) =>
    JSON.stringify([view, text, q, partner, kind, category, pending, sort, at]);
  const list = listAt(page);
  // Выбранные строки (пакетные действия) и итог последнего пакета живут вместе со списком
  const { picked, outcome, setPicked, closeOutcome, showOutcome } = useListSelection(list);
  // Фильтры строятся в одном месте: очередь проверки берёт только видимые в ней (поиск и партнёр), и список, и
  // «Выбрать все N» получают одно и то же — пакет не трогает того, чего человек не видит
  const queueFilters = { ...(q ? { q } : {}), ...(partner ? { partner_id: partner } : {}) };
  const listFilters = waiting
    ? queueFilters
    : {
        ...(q ? { q } : {}),
        ...(kind ? { kind } : {}),
        ...(category ? { category_id: category } : {}),
        ...(pending ? { proposals: "pending" as const } : {}),
      };
  // Очередь проверки пачками: что можно делать и все id под фильтры отвечает сервер
  const scope = useGetCatalogReviewScope(queueFilters, { query: { enabled: waiting } });
  const canBatch = waiting && (scope.data?.can_edit === true || scope.data?.can_publish === true);
  const canPick = (plain || canBatch) && canEdit(staff, "erp.stock");
  const query = useListCatalogItems({
    ...listFilters,
    ...(view === "waiting" || view === "requests" ? { review: view } : {}),
    ...(archived ? { status: "archived" as const } : {}),
    ...(sort && plain ? { sort } : {}),
    page,
    page_size: PAGE_SIZE,
  } satisfies ListCatalogItemsParams);
  const selected = params.get("item");
  const searchId = useId();
  const kindId = useId();
  const queueId = useId();
  const categoryId = useId();
  const partnerId = useId();
  const pendingId = useId();
  const open = (id: string | null) => {
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (id) next.set("item", id);
        else next.delete("item");
        return next;
      },
      { replace: true },
    );
  };
  const nameColumn: Column<CatalogItem> = {
    key: "name",
    title: t("items.columns.name"),
    // порядок щелчком — только в общем списке: очередям ERP задаёт свой (старые отправки, самые спрашиваемые)
    ...(plain ? { sortKey: "name" } : {}),
    // ЕД-4: миниатюра 32 px слева от названия — колонке позиции нужна своя ширина, иначе название ломается по буквам
    width: 300,
    render: (row) => (
      <>
        <ItemCell
          name={row.name}
          sku={row.sku}
          skuLabel={t("ui:entity.sku")}
          photoUrl={row.thumbnail}
          kind={row.kind.startsWith("service") ? "service" : "goods"}
          title={
            <Button
              type="link"
              className="pf-cat-linkbtn"
              aria-label={t("items.open", { name: row.name })}
              aria-current={selected === row.id ? "true" : undefined}
              onClick={() => {
                open(row.id);
              }}
            >
              {row.name}
            </Button>
          }
        />
        {waiting && row.review ? (
          <StatusTag kind="validity" status="expiring">
            {t(`queue.kind.${row.review.kind}`)}
          </StatusTag>
        ) : requests ? (
          <DuplicateHint row={row} />
        ) : row.proposals_count > 0 ? (
          <StatusTag kind="validity" status="expiring">
            {t("proposals.count", { count: row.proposals_count })}
          </StatusTag>
        ) : null}
      </>
    ),
  };
  const columns: Column<CatalogItem>[] = [
    nameColumn,
    { key: "kind", title: t("items.columns.kind"), render: (row) => <KindTag kind={row.kind} /> },
    {
      key: "unit",
      title: t("items.columns.unit"),
      priority: 4,
      truncate: true,
      render: (row) => row.unit?.name ?? "—",
    },
    {
      key: "vat",
      title: t("items.columns.vat"),
      priority: 3,
      truncate: true,
      render: (row) =>
        row.vat_effective === null
          ? "—"
          : `${number(row.vat_effective)} %${row.vat_rate === null ? ` ${t("items.vatDefault")}` : ""}`,
    },
    {
      key: "category",
      title: t("items.columns.category"),
      priority: 1,
      truncate: true,
      render: (row) => row.category?.name ?? "—",
    },
    {
      key: "offers",
      title: t("items.columns.offers"),
      render: (row) =>
        row.offers_count === 0 ? (
          t("items.noOffers")
        ) : (
          <>
            {t("items.offersCount", { count: row.offers_count })}
            {row.nearest_valid_until ? (
              <span className="pf-cat-sub">
                {t("items.priceUntil", { date: date(row.nearest_valid_until) })}
              </span>
            ) : null}
          </>
        ),
    },
    {
      key: "docs",
      title: t("items.columns.docs"),
      num: true,
      priority: 2,
      render: (row) =>
        row.docs_count === 0 ? (
          "—"
        ) : (
          <Link
            className="pf-focusable"
            to={`/erp/docs?product_id=${row.id}`}
            aria-label={t("items.docsLink", { name: row.name, count: row.docs_count })}
          >
            {row.docs_count}
          </Link>
        ),
    },
  ];
  const queueColumns: Column<CatalogItem>[] = [
    {
      key: "partner",
      title: t("queue.columns.partner"),
      render: (row) => row.review?.partner?.name ?? "—",
    },
    {
      key: "sent",
      title: t("queue.columns.sent"),
      render: (row) => (row.review ? date(row.review.submitted_at, "datetime") : "—"),
    },
    {
      key: "due",
      title: t("queue.columns.due"),
      render: (row) => <DueCell item={row} />,
    },
    {
      key: "completeness",
      title: t("queue.columns.completeness"),
      num: true,
      render: (row) => (row.completeness === null ? "—" : `${String(row.completeness)} %`),
    },
  ];
  const shownColumns = waiting
    ? [nameColumn, ...queueColumns]
    : requests
      ? [
          nameColumn,
          {
            key: "kind",
            title: t("items.columns.kind"),
            render: (row: CatalogItem) => <KindTag kind={row.kind} />,
          },
          ...requestsColumns,
        ]
      : columns;
  const setView = (next: QueueView) => {
    setParams(
      (prev) => {
        const params = new URLSearchParams(prev);
        params.delete("review");
        params.delete("status");
        if (next === "archived") params.set("status", "archived");
        else if (next !== "all") params.set("review", next);
        return params;
      },
      { replace: true },
    );
    setPage(1);
    setPartner(undefined);
  };

  return (
    <div className="pf-cat">
      <FilterBar tools>
        <QueueSwitch id={queueId} view={view} onChange={setView} />
        <FilterField id={searchId} label={t("items.search")} grow>
          <Input
            id={searchId}
            type="search"
            placeholder={t("items.search")}
            allowClear
            value={text}
            onChange={(event) => {
              setText(event.target.value);
              setPage(1);
            }}
          />
        </FilterField>
        {!waiting ? null : (
          <FilterField id={partnerId} label={t("queue.partner")} width={240}>
            <Select
              id={partnerId}
              allowClear
              showSearch
              optionFilterProp="label"
              placeholder={t("queue.anyPartner")}
              value={partner}
              onChange={(value: string | undefined) => {
                setPartner(value);
                setPage(1);
              }}
              options={(scope.data?.partners ?? []).map((p) => ({
                value: p.id,
                label: `${p.name} · ${String(p.count)}`,
              }))}
            />
          </FilterField>
        )}
        {!plain ? null : (
          <>
            <FilterField id={kindId} label={t("items.filterKind")} width={150}>
              <Select
                id={kindId}
                allowClear
                placeholder={t("items.anyKind")}
                value={kind}
                onChange={(value: CatalogItemKind | undefined) => {
                  setKind(value);
                  setPage(1);
                }}
                options={KINDS.map((k) => ({ value: k, label: t(`kinds.${k}`) }))}
              />
            </FilterField>
            <FilterField id={categoryId} label={t("items.filterCategory")} width={170}>
              <Select
                id={categoryId}
                allowClear
                showSearch
                optionFilterProp="label"
                placeholder={t("items.anyCategory")}
                value={category}
                onChange={(value: string | undefined) => {
                  setCategory(value);
                  setPage(1);
                }}
                options={(lookups.data?.categories ?? []).map((c) => ({
                  value: c.id,
                  label: c.name,
                }))}
              />
            </FilterField>
            {archived ? null : (
              <Checkbox
                id={pendingId}
                checked={pending}
                onChange={(event) => {
                  setParams(
                    (prev) => {
                      const next = new URLSearchParams(prev);
                      if (event.target.checked) next.set("proposals", "pending");
                      else next.delete("proposals");
                      return next;
                    },
                    { replace: true },
                  );
                  setPage(1);
                }}
              >
                {t("proposals.filter")}
              </Checkbox>
            )}
          </>
        )}
      </FilterBar>
      {waiting && outcome ? <ReviewBatchResult outcome={outcome} onClose={closeOutcome} /> : null}
      <QueryState query={query} labels={queryLabels(t)} rows={PAGE_SIZE}>
        {(data) =>
          data.items.length === 0 ? (
            <EmptyState
              title={
                waiting
                  ? t("queue.empty.title")
                  : requests
                    ? t("queue.emptyRequests.title")
                    : archived
                      ? t("archive.empty.title")
                      : t("items.empty.title")
              }
              text={
                archived && !q && !kind && !category
                  ? t("archive.empty.text")
                  : !plain
                    ? q
                      ? t("items.empty.filtered")
                      : t(waiting ? "queue.empty.text" : "queue.emptyRequests.text")
                    : q || kind || category || pending
                      ? t("items.empty.filtered")
                      : t("items.empty.text")
              }
            />
          ) : (
            <>
              <DataList
                tableId="erp.catalog.items"
                label={
                  waiting
                    ? t("queue.table")
                    : requests
                      ? t("queue.requestsTable")
                      : t("items.table")
                }
                rows={data.items}
                columns={shownColumns}
                rowKey={(row) => row.id}
                selectedKey={selected}
                sortMode="server"
                {...(canPick
                  ? {
                      picker: {
                        picked,
                        onToggle: (key: string, on: boolean) => {
                          setPicked((prev) =>
                            on ? [...new Set([...prev, key])] : prev.filter((id) => id !== key),
                          );
                        },
                        onToggleAll: (on: boolean) => {
                          setPicked(on ? data.items.map((row) => row.id) : []);
                        },
                        label: (row: CatalogItem) => t("archive.pick", { name: row.name }),
                        allLabel: t("archive.pickAll"),
                      },
                    }
                  : {})}
              />
              <Pager total={data.total} page={page} onChange={setPage} />
            </>
          )
        }
      </QueryState>
      {waiting && canPick ? (
        <ReviewBulkBar
          key={list}
          picked={picked}
          found={scope.data?.ids ?? []}
          canEdit={scope.data?.can_edit === true}
          canPublish={scope.data?.can_publish === true}
          onPickAll={() => {
            setPicked(scope.data?.ids ?? []);
          }}
          onClear={() => {
            setPicked([]);
          }}
          onDone={(next) => {
            // опубликованные ушли из очереди: первая страница, выбор отказанных остаётся
            showOutcome(listAt(1), next);
            setPageAt({ page: 1, sort });
          }}
        />
      ) : null}
      {plain && canPick && picked.length > 0 ? (
        <CatalogBulkBar
          key={list}
          ids={picked}
          archived={archived}
          onClear={() => {
            setPicked([]);
          }}
        />
      ) : null}
      {selected ? (
        <ItemDrawer
          key={selected}
          id={selected}
          onClose={() => {
            open(null);
          }}
        />
      ) : null}
      {creating ? (
        <ItemForm
          onClose={() => {
            setCreating(false);
          }}
          onSaved={(item) => {
            // одним обновлением адреса: два подряд затёрли бы друг друга
            setParams(
              (prev) => {
                const next = new URLSearchParams(prev);
                next.delete("new");
                next.set("item", item.id);
                return next;
              },
              { replace: true },
            );
          }}
        />
      ) : null}
    </div>
  );
}

function ItemDrawer({ id, onClose }: { id: string; onClose: () => void }) {
  const { t } = useTranslation("catalog");
  const { date, number, dash } = useFormat();
  const { me } = useAuth();
  const { mobile } = useViewport();
  const query = useGetCatalogItem(id);
  const [editing, setEditing] = useState(false);
  const [tab, setTab] = useState<"details" | "provenance">("details");
  const [focusField, setFocusField] = useState<"mxik" | "hs" | null>(null);
  const fillField = (field: "mxik" | "hs") => {
    setFocusField(field);
    setEditing(true);
  };
  const navigate = useNavigate();
  const item = query.data;
  const openSupplier = (supplierId: string) => {
    void navigate(`/crm/clients?partner=${supplierId}&panel=open&tab=card`);
  };
  // Чужая или несуществующая карточка: сервер отвечает 404 одинаково — экран не говорит, есть ли она (QUOTE-V2-CLIENT)
  if (query.error instanceof ApiError && query.error.status === 404) {
    return (
      <Drawer open width={mobile ? "100%" : 640} onClose={onClose} title={t("items.card")}>
        <EmptyState level={3} compact title={t("items.notFound")} text={t("items.notFoundText")} />
      </Drawer>
    );
  }
  return (
    <Drawer
      open
      width={mobile ? "100%" : 640}
      onClose={onClose}
      title={item?.name ?? t("items.card")}
    >
      <TabsBar
        stack
        id="pf-cat-item-tabs"
        label={t("provenance.tabsLabel")}
        activeKey={tab}
        onChange={(key) => {
          setTab(key === "provenance" ? "provenance" : "details");
        }}
        items={[
          { key: "details", label: t("provenance.tabDetails") },
          { key: "provenance", label: t("provenance.tab") },
        ]}
      >
        {tab === "provenance" ? (
          <ProvenanceTab key={id} itemId={id} />
        ) : (
          <QueryState query={query} labels={queryLabels(t)} level={3} compact>
            {(card) => (
              <div className="pf-cat">
                <DefinitionList
                  items={[
                    { label: t("items.fields.sku"), value: card.sku },
                    { label: t("items.fields.kind"), value: <KindTag kind={card.kind} /> },
                    { label: t("items.fields.unit"), value: card.unit?.name },
                    {
                      label: t("items.fields.vat"),
                      value:
                        card.vat_rate !== null
                          ? `${number(card.vat_rate)} %`
                          : card.vat_effective !== null
                            ? t("items.vatCompany", { rate: number(card.vat_effective) })
                            : dash,
                    },
                    { label: t("items.fields.category"), value: card.category?.name },
                    {
                      label: t("items.fields.status"),
                      value: t(`itemStatus.${card.status ?? "DRAFT"}`),
                    },
                    { label: t("items.fields.brand"), value: card.brand },
                    // ADR-0028 п. 4: изготовитель — компания бренда, подставляется из справочника «Бренды»
                    {
                      label: t("items.fields.maker"),
                      value: card.brand_company ? (
                        <Link
                          to={`/crm/clients?partner=${card.brand_company.id}&panel=open&tab=card`}
                        >
                          {card.brand_company.name}
                        </Link>
                      ) : null,
                    },
                    { label: t("items.fields.mpn"), value: card.manufacturer_part_number },
                    {
                      label: t("items.fields.gost"),
                      value: card.gost_drawing,
                      hint: t("items.hints.gost"),
                    },
                    { label: t("items.fields.hs"), value: card.hs_code },
                    {
                      label: t("items.fields.mxik"),
                      value: card.mxik
                        ? [card.mxik.code, card.mxik.name, card.mxik.unit]
                            .filter(Boolean)
                            .join(" · ")
                        : null,
                      hint: t("items.hints.mxik"),
                    },
                    {
                      label: t("items.fields.source"),
                      value: card.source_supplier?.name,
                      hint: t("items.hints.source"),
                    },
                    {
                      label: t("catalogPrice.label"),
                      value: <CatalogPriceValue card={card} />,
                      hint: t("items.hints.price"),
                    },
                    {
                      label: t("items.fields.origin"),
                      value: card.origin.effective
                        ? `${card.origin.effective.name}${card.origin.source === "brand" ? ` ${t("items.originBrand")}` : ""}`
                        : dash,
                    },
                    {
                      label: t("items.fields.warranty"),
                      value:
                        card.warranty.effective_months === null
                          ? dash
                          : `${t("items.warrantyMonths", { months: card.warranty.effective_months })}${card.warranty.source === "company" ? ` ${t("items.warrantyCompany")}` : ""}`,
                    },
                    ...(card.warranty.terms
                      ? [{ label: t("items.warrantyTerms"), value: card.warranty.terms }]
                      : []),
                  ]}
                />
                <ReviewBlock card={card} />
                {canEdit(me, "erp.stock") ? (
                  <>
                    {card.status === "ARCHIVED" ? null : (
                      <div className="pf-cat-actions">
                        <Button
                          onClick={() => {
                            setFocusField(null);
                            setEditing(true);
                          }}
                        >
                          {t("items.edit")}
                        </Button>
                        <PublishButton card={card} />
                        <ReturnButton card={card} />
                      </div>
                    )}
                    {card.status !== "ARCHIVED" &&
                    card.publish.publishable &&
                    // некому писать — об этом говорит одна строка ниже, с выходом (PartnerUnreachable)
                    !(card.client_receives?.reaches_nobody && card.review?.partner) ? (
                      <ClientReceives partner info={card.client_receives} />
                    ) : null}
                    <PartnerUnreachable card={card} />
                    <ArchiveControls card={card} onGone={onClose} />
                  </>
                ) : null}
                {card.status !== "PUBLISHED" && card.status !== "ARCHIVED" ? (
                  <MissingNote
                    kind="missing"
                    codes={card.publish.missing}
                    editable={canEdit(me, "erp.stock")}
                    onFill={fillField}
                  />
                ) : null}
                <MissingNote
                  kind="saleMissing"
                  codes={card.publish.sale_missing}
                  editable={canEdit(me, "erp.stock")}
                  onFill={fillField}
                />
                <ItemPhotos card={card} editable={canEdit(me, "erp.stock")} />
                <ItemDocs card={card} editable={canEdit(me, "erp.stock")} />
                {card.proposals.length > 0 ? (
                  <ProposalsList card={card} editable={canEdit(me, "erp.stock")} />
                ) : null}
                <h3 className="pf-cat-section">{t("items.offers")}</h3>
                {!card.prices_visible ? (
                  <p className="pf-cat-note">{t("offers.pricesNote")}</p>
                ) : null}
                {card.offers.length === 0 ? (
                  <p className="pf-cat-note">{t("items.noOffers")}</p>
                ) : (
                  <OffersTable card={card} date={date} onSupplier={openSupplier} />
                )}
                {editing ? (
                  <ItemForm
                    item={card}
                    focus={focusField}
                    onClose={() => {
                      setEditing(false);
                    }}
                    onSaved={() => {
                      setEditing(false);
                    }}
                  />
                ) : null}
              </div>
            )}
          </QueryState>
        )}
      </TabsBar>
    </Drawer>
  );
}

/** Две короткие группы: «Для публикации» (блокирует) и «К продаже» (не блокирует), с переходом к полю. */
function MissingNote({
  kind,
  codes,
  editable,
  onFill,
}: {
  kind: "missing" | "saleMissing";
  codes: string[];
  editable: boolean;
  onFill: (field: "mxik" | "hs") => void;
}) {
  const { t } = useTranslation("catalog");
  if (codes.length === 0) return null;
  const fill = [
    codes.includes("mxik_code") ? ("mxik" as const) : null,
    codes.includes("hs_code") || codes.includes("hs_full") ? ("hs" as const) : null,
  ].filter((field) => field !== null);
  return (
    <p className="pf-cat-note" data-testid={`catalog-${kind}`}>
      {t(`publish.${kind}`, {
        fields: codes.map((code) => t(`publish.fields.${code}`, { defaultValue: code })).join(", "),
      })}
      {editable
        ? fill.map((field) => (
            <Button
              key={field}
              size="small"
              type="link"
              onClick={() => {
                onFill(field);
              }}
            >
              {t(`publish.fill.${field}`)}
            </Button>
          ))
        : null}
    </p>
  );
}

/** «Опубликовать» / «Снять с публикации»: порог полноты решает ERP (`catalog/publishing.py`). */
function PublishButton({ card }: { card: CatalogItemDetail }) {
  const { t } = useTranslation("catalog");
  const { message } = App.useApp();
  const queryClient = useQueryClient();
  const done = (saved: CatalogItemDetail) => {
    queryClient.setQueryData(getGetCatalogItemQueryKey(saved.id), saved);
    void queryClient.invalidateQueries({ queryKey: getListCatalogItemsQueryKey() });
  };
  const fail = (error: unknown) => {
    void message.error(catalogErrorText(t, error));
  };
  const publish = usePublishCatalogItem({
    mutation: {
      onSuccess: (saved) => {
        done(saved);
        if (card.review?.kind !== "card") return;
        // письмо обещаем только тогда, когда сервер назвал, кому оно уйдёт
        const letter = card.client_receives && !card.client_receives.reaches_nobody;
        void message.success(t(letter ? "review.published" : "review.publishedNoLetter"));
      },
      onError: fail,
    },
  });
  const unpublish = useUnpublishCatalogItem({ mutation: { onSuccess: done, onError: fail } });
  if (card.status === "PUBLISHED") {
    return (
      <Button
        loading={unpublish.isPending}
        onClick={() => {
          unpublish.mutate({ id: card.id });
        }}
      >
        {t("publish.unpublish")}
      </Button>
    );
  }
  return (
    <Button
      disabled={!card.publish.publishable}
      loading={publish.isPending}
      onClick={() => {
        publish.mutate({ id: card.id });
      }}
    >
      {t("publish.publish")}
    </Button>
  );
}

/** Изменения карточки из прайсов поставщиков (CAT-1): было → предлагается, «Принять» или «Отклонить». */
function ProposalsList({ card, editable }: { card: CatalogItemDetail; editable: boolean }) {
  const { t } = useTranslation("catalog");
  const { message } = App.useApp();
  const queryClient = useQueryClient();
  const done = (saved: CatalogItemDetail) => {
    queryClient.setQueryData(getGetCatalogItemQueryKey(saved.id), saved);
    void queryClient.invalidateQueries({ queryKey: getListCatalogItemsQueryKey() });
  };
  const fail = (error: unknown) => {
    void message.error(catalogErrorText(t, error));
  };
  const accept = useAcceptCatalogProposal({ mutation: { onSuccess: done, onError: fail } });
  const reject = useRejectCatalogProposal({ mutation: { onSuccess: done, onError: fail } });
  const label = (p: CatalogProposal) => t(`proposalField.${p.field}`);
  return (
    <>
      <h3 className="pf-cat-section">{t("proposals.title")}</h3>
      <ul className="pf-cat-proposals">
        {card.proposals.map((p) => (
          <li key={p.id} className="pf-cat-proposal">
            <div>
              <strong>{label(p)}</strong>
              {p.supplier ? <span className="pf-cat-sub">{p.supplier.name}</span> : null}
            </div>
            <div className="pf-cat-proposal-values">
              <span>
                {t("proposals.current")}: {p.current || "—"}
              </span>
              <span>
                {t("proposals.proposed")}: {p.proposed}
              </span>
            </div>
            {editable ? (
              <div className="pf-cat-actions">
                <Button
                  size="small"
                  aria-label={t("proposals.acceptNamed", { field: label(p) })}
                  loading={accept.isPending && accept.variables.id === p.id}
                  onClick={() => {
                    accept.mutate({ id: p.id });
                  }}
                >
                  {t("proposals.accept")}
                </Button>
                <Button
                  size="small"
                  aria-label={t("proposals.rejectNamed", { field: label(p) })}
                  loading={reject.isPending && reject.variables.id === p.id}
                  onClick={() => {
                    reject.mutate({ id: p.id });
                  }}
                >
                  {t("proposals.reject")}
                </Button>
              </div>
            ) : null}
          </li>
        ))}
      </ul>
    </>
  );
}

function OffersTable({
  card,
  date,
  onSupplier,
}: {
  card: CatalogItemDetail;
  date: (value: string) => string;
  onSupplier: (id: string) => void;
}) {
  const { t } = useTranslation("catalog");
  return (
    <PanelTable<CatalogItemDetail["offers"][number]>
      tableId="erp.catalog.itemOffers"
      label={t("items.offersTable")}
      rows={card.offers}
      rowKey={(offer) => offer.id}
      columns={[
        {
          id: "supplier",
          header: t("offers.supplier"),
          width: null,
          cell: (offer) => (
            <Button
              type="link"
              className="pf-cat-linkbtn"
              aria-label={t("offers.openSupplier", { name: offer.supplier.name })}
              onClick={() => {
                onSupplier(offer.supplier.id);
              }}
            >
              {offer.supplier.name}
            </Button>
          ),
        },
        {
          id: "price",
          header: t("offers.price"),
          width: 140,
          cell: (offer) => <PriceCell price={offer.price} />,
        },
        {
          id: "quota",
          header: t("offers.quota"),
          width: 130,
          priority: 1,
          fold: true,
          cell: (offer) => offerQuotaText(t, offer),
        },
        {
          id: "lead",
          header: t("offers.lead"),
          width: 150,
          priority: 2,
          fold: true,
          cell: (offer) => offerLeadText(t, offer),
        },
        {
          id: "validUntil",
          header: t("offers.validUntil"),
          width: 160,
          cell: (offer) => (
            <>
              {offer.valid_until ? date(offer.valid_until) : t("offers.noLimit")}{" "}
              <ValidityTag validity={offer.validity} />
              {!offer.is_active ? <span className="pf-cat-sub">{t("offers.inactive")}</span> : null}
            </>
          ),
        },
      ]}
    />
  );
}

/** Добавление и правка позиции. Правка отправляет только изменённые поля; НДС пусто — по умолчанию компании. */
function ItemForm({
  item,
  focus = null,
  onClose,
  onSaved,
}: {
  item?: CatalogItemDetail;
  /** Поле, к которому подвести (из подсказки «для публикации заполните»). */
  focus?: "mxik" | "hs" | null;
  onClose: () => void;
  onSaved: (item: CatalogItemDetail) => void;
}) {
  const { t, i18n } = useTranslation("catalog");
  const queryClient = useQueryClient();
  const { me } = useAuth();
  const lookups = useGetCatalogLookups();
  const [name, setName] = useState(item?.name ?? "");
  const [kind, setKind] = useState<CatalogItemKind>(item?.kind ?? "stock");
  const [unit, setUnit] = useState<string | null>(item?.unit?.id ?? null);
  const [category, setCategory] = useState<string | null>(item?.category?.id ?? null);
  const [vat, setVat] = useState(item?.vat_rate ?? "");
  const [description, setDescription] = useState(item?.description ?? "");
  const [brand, setBrand] = useState<string | null>(item?.brand_id ?? null);
  const [mpn, setMpn] = useState(item?.manufacturer_part_number ?? "");
  const [hs, setHs] = useState(item?.hs_code ?? "");
  const [mxik, setMxik] = useState<MxikValue>(
    item?.mxik ?? { code: "", name: "", unit: "", package: "" },
  );
  const [country, setCountry] = useState<string | null>(item?.origin.own?.id ?? null);
  const [warrantyMonths, setWarrantyMonths] = useState(
    item?.warranty.months === null || item === undefined ? "" : String(item.warranty.months),
  );
  const [warrantyTerms, setWarrantyTerms] = useState(item?.warranty.terms ?? "");
  const ids = {
    name: useId(),
    kind: useId(),
    unit: useId(),
    category: useId(),
    vat: useId(),
    text: useId(),
    brand: useId(),
    mpn: useId(),
    hs: useId(),
    mxik: useId(),
    country: useId(),
    wm: useId(),
    wt: useId(),
  };
  useEffect(() => {
    if (focus === null) return;
    const timer = window.setTimeout(() => {
      const target = document.getElementById(ids[focus]);
      target?.scrollIntoView({ block: "center" });
      target?.focus();
    }, 150);
    return () => {
      window.clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once, when the form opens
  }, []);
  const monthsValid = /^\d{0,3}$/.test(warrantyMonths.trim()) && Number(warrantyMonths || 0) <= 600;
  const hsValid = /^(\d{2}|\d{4}|\d{6}|\d{8}|\d{10})?$/.test(hs.trim());
  const mxikValid = MXIK_CODE.test(mxik.code);
  const done = (saved: CatalogItemDetail) => {
    void queryClient.invalidateQueries({ queryKey: getListCatalogItemsQueryKey() });
    void queryClient.invalidateQueries({ queryKey: getGetCatalogItemQueryKey(saved.id) });
    onSaved(saved);
  };
  const create = useCreateCatalogItem({ mutation: { onSuccess: done } });
  const update = useUpdateCatalogItem({ mutation: { onSuccess: done } });
  const mutation = item ? update : create;
  const fields = errorFields(mutation.error);
  const vatValue = vat.trim() === "" ? null : vat.trim().replace(",", ".");
  const monthsValue = warrantyMonths.trim() === "" ? null : Number(warrantyMonths.trim());
  const submit = () => {
    if (!item) {
      create.mutate({
        data: {
          name: name.trim(),
          kind,
          ...(description.trim() ? { description: description.trim() } : {}),
          ...(unit ? { unit_id: unit } : {}),
          ...(category ? { category_id: category } : {}),
          ...(vatValue !== null ? { vat_rate: vatValue } : {}),
        },
      });
      return;
    }
    const changed = {
      ...(name.trim() !== item.name ? { name: name.trim() } : {}),
      ...(kind !== item.kind ? { kind } : {}),
      ...(unit !== (item.unit?.id ?? null) ? { unit_id: unit } : {}),
      ...(category !== (item.category?.id ?? null) ? { category_id: category } : {}),
      ...(vatValue !== item.vat_rate ? { vat_rate: vatValue } : {}),
      ...(description.trim() !== item.description ? { description: description.trim() } : {}),
      ...(brand !== item.brand_id ? { brand_id: brand } : {}),
      ...(mpn.trim() !== item.manufacturer_part_number
        ? { manufacturer_part_number: mpn.trim() }
        : {}),
      ...(hs.trim() !== item.hs_code ? { hs_code: hs.trim() } : {}),
      // План 1.8: МХИК — код и то, что о нём сказал классификатор (вручную — только код)
      ...(mxik.code !== (item.mxik?.code ?? "") || mxik.name !== (item.mxik?.name ?? "")
        ? {
            mxik_code: mxik.code,
            mxik_name: mxik.name,
            mxik_unit: mxik.unit,
            mxik_package: mxik.package,
          }
        : {}),
      ...(country !== (item.origin.own?.id ?? null) ? { country_of_origin_id: country } : {}),
      ...(monthsValue !== item.warranty.months ? { warranty_months: monthsValue } : {}),
      ...(warrantyTerms.trim() !== item.warranty.terms
        ? { warranty_terms: warrantyTerms.trim() }
        : {}),
    };
    if (Object.keys(changed).length === 0) {
      onClose();
      return;
    }
    update.mutate({ id: item.id, data: changed });
  };
  return (
    <FormPanel
      title={item ? t("items.form.editTitle") : t("items.form.addTitle")}
      okLabel={item ? t("save") : t("items.form.add")}
      loading={mutation.isPending}
      error={mutation.error}
      disabled={name.trim() === "" || !hsValid || !mxikValid || !monthsValid}
      onOk={submit}
      onCancel={onClose}
    >
      <FormField id={ids.name} label={t("items.form.name")}>
        <Input
          id={ids.name}
          value={name}
          maxLength={255}
          status={fields.includes("name") ? "error" : undefined}
          onChange={(event) => {
            setName(event.target.value);
          }}
        />
      </FormField>
      <FormField id={ids.kind} label={t("items.form.kind")} hint={t("items.form.kindHint")}>
        <Select
          id={ids.kind}
          value={kind}
          onChange={setKind}
          options={KINDS.map((k) => ({ value: k, label: t(`kinds.${k}`) }))}
        />
      </FormField>
      <div className="pf-cat-form-row">
        <FormField id={ids.unit} label={t("items.form.unit")}>
          <Select
            id={ids.unit}
            allowClear
            value={unit}
            onChange={(value: string | null | undefined) => {
              setUnit(value ?? null);
            }}
            options={(lookups.data?.units ?? []).map((u) => ({ value: u.id, label: u.name }))}
          />
        </FormField>
        <FormField
          id={ids.vat}
          label={<UnitLabel label={t("items.form.vat")} />}
          hint={t("items.form.vatHint")}
        >
          <Input
            suffix={unitOf(t("items.form.vat"))}
            id={ids.vat}
            inputMode="decimal"
            value={vat}
            status={fields.includes("vat_rate") ? "error" : undefined}
            onChange={(event) => {
              setVat(event.target.value);
            }}
          />
        </FormField>
      </div>
      <FormField id={ids.category} label={t("items.form.category")}>
        <Select
          id={ids.category}
          allowClear
          showSearch
          optionFilterProp="label"
          value={category}
          onChange={(value: string | null | undefined) => {
            setCategory(value ?? null);
          }}
          options={(lookups.data?.categories ?? []).map((c) => ({ value: c.id, label: c.name }))}
        />
      </FormField>
      {item ? (
        <>
          <div className="pf-cat-form-row">
            <FormField id={ids.brand} label={t("items.form.brand")}>
              <BrandPicker
                id={ids.brand}
                value={brand}
                onChange={setBrand}
                allowCreate={canEdit(me, "erp.stock")}
                invalid={fields.includes("brand_id")}
              />
            </FormField>
            <FormField id={ids.mpn} label={t("items.form.mpn")}>
              <Input
                id={ids.mpn}
                maxLength={120}
                value={mpn}
                onChange={(event) => {
                  setMpn(event.target.value);
                }}
              />
            </FormField>
          </div>
          <div className="pf-cat-form-row">
            <FormField
              id={ids.country}
              label={t("items.form.country")}
              hint={
                item.origin.brand
                  ? t("items.form.countryHintBrand", { country: item.origin.brand.name })
                  : t("items.form.countryHintNone")
              }
            >
              <Select
                id={ids.country}
                allowClear
                showSearch
                optionFilterProp="label"
                value={country}
                status={fields.includes("country_of_origin_id") ? "error" : undefined}
                onChange={(value: string | null | undefined) => {
                  setCountry(value ?? null);
                }}
                options={(lookups.data?.countries ?? []).map((c) => ({
                  value: c.id,
                  label: localName(c.names, i18n.language),
                }))}
              />
            </FormField>
            <FormField
              id={ids.wm}
              label={t("items.form.warrantyMonths")}
              hint={
                item.warranty.company_months === null
                  ? t("items.form.warrantyMonthsHintNone")
                  : t("items.form.warrantyMonthsHint", { months: item.warranty.company_months })
              }
            >
              <Input
                id={ids.wm}
                inputMode="numeric"
                maxLength={3}
                value={warrantyMonths}
                status={!monthsValid || fields.includes("warranty_months") ? "error" : undefined}
                onChange={(event) => {
                  setWarrantyMonths(event.target.value);
                }}
              />
            </FormField>
          </div>
          <FormField id={ids.wt} label={t("items.form.warrantyTerms")}>
            <Input.TextArea
              id={ids.wt}
              rows={2}
              value={warrantyTerms}
              maxLength={5000}
              onChange={(event) => {
                setWarrantyTerms(event.target.value);
              }}
            />
          </FormField>
          <FormField id={ids.mxik} label={t("items.form.mxik")} hint={t("items.form.mxikHint")}>
            <MxikField
              id={ids.mxik}
              value={mxik}
              invalid={!mxikValid || fields.includes("mxik_code")}
              onChange={setMxik}
            />
          </FormField>
          <FormField id={ids.hs} label={t("items.form.hs")} hint={t("items.form.hsHint")}>
            <Input
              id={ids.hs}
              inputMode="numeric"
              maxLength={10}
              value={hs}
              status={!hsValid || fields.includes("hs_code") ? "error" : undefined}
              onChange={(event) => {
                setHs(event.target.value);
              }}
            />
          </FormField>
        </>
      ) : null}
      <FormField id={ids.text} label={t("items.form.description")}>
        <Input.TextArea
          id={ids.text}
          rows={3}
          value={description}
          maxLength={5000}
          onChange={(event) => {
            setDescription(event.target.value);
          }}
        />
      </FormField>
    </FormPanel>
  );
}
