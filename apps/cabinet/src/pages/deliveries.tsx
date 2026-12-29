import { useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { AlertTriangle, CheckCircle2, Download, FolderOpen, Truck } from 'lucide-react';
import { toast } from '@/lib/toast';

import { isStaleLine } from '@/api/errors';
import { itemThumbnailUrl, type DeliveryLine, type DocumentKind, type PortalDocument } from '@/api/portal';
import { useAcceptDelivery, useDeliveries, useDisputeDelivery, useDocuments, useRequests } from '@/api/queries';
import { ActionDialog } from '@/components/ActionDialog';
import { DateField } from '@/components/DateField';
import { DealLink } from '@/components/Details';
import { DocumentButton } from '@/components/DocumentButton';
import { ItemCell } from '@/components/EntityCell';
import { EmptyState, NoMatchState } from '@/components/EmptyState';
import { CompactList } from '@/components/list/CompactList';
import { ListToolbar } from '@/components/list/ListToolbar';
import { PageHeader } from '@/components/PageHeader';
import { ErrorState, ListSkeleton } from '@/components/QueryStates';
import { ReasonDialog } from '@/components/ReasonDialog';
import { ResponsiveList } from '@/components/ResponsiveList';
import { FOCUSED_ROW, useFocusedRow } from '@/lib/focusedRow';
import { StatusBadge } from '@/components/StatusBadge';
import { ManagerButton } from '@/components/TelegramLinkButton';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { doneDealIdsOf, groupDeliveries } from '@/lib/deliveries';
import { aboutDealKey, dealLabelKey } from '@/lib/dealStage';
import { DOCUMENT_KINDS, isDocumentKind } from '@/lib/documents';
import { saveBlob } from '@/lib/download';
import { formatDate, formatDateTime, formatFileSize, formatQuantity } from '@/lib/format';
import { cn } from '@/lib/utils';
import { GatedAction } from '@/session/CanAct';
import { dealContext } from '@/lib/messages';

/**
 * Поставки по строкам (B2B `FulfillmentsPage` как основа; статусы — проекция ERP, M4-ERP-04) и
 * документы компании (B2B `CompanyFilesPage`). Поставки сгруппированы по сделке: клиент думает
 * «мой заказ», а не «строка 2». Поставщиков, цен и складов здесь нет — их нет и в контракте.
 * Приёмка по строкам настоящая: «Принять» → `POST /deliveries/{id}/accept`, «Замечание» →
 * `/dispute {reason}`; кнопки есть только у строки в статусе `delivered`. «Принять» — пока проект не выполнен: у выполненного
 * проекта (запрос `closed` с исходом `won` — акт принят или скан, счета оплачены) отдельная приёмка строк не нужна.
 * Замечание подаётся и после выполнения проекта, тем же окном (CLAIM-LATE-1).
 */
/** Строки, ждущие приёмки («доставлено»), — первыми: кнопки приёмки не прячутся за «Показать все». Порядок остальных прежний. */
function awaitingFirst(lines: DeliveryLine[], focus: string | null): DeliveryLine[] {
  // строка из `?focus=` (кнопка на главной) — самая первая, чтобы не прятаться за «Показать все»
  const rank = (line: DeliveryLine) => (String(line.id) === focus ? 2 : Number(line.status === 'delivered'));
  return [...lines].sort((a, b) => rank(b) - rank(a));
}

/** Строк поставки в карточке проекта до «Показать все». */
const LINES_LIMIT = 5;

export function DeliveriesPage() {
  const { t } = useTranslation();
  const deliveries = useDeliveries();
  const focus = useFocusedRow();
  const accept = useAcceptDelivery();
  const dispute = useDisputeDelivery();
  const requests = useRequests();
  const doneDealIds = doneDealIdsOf(requests.data);
  const [disputeTarget, setDisputeTarget] = useState<DeliveryLine | null>(null);
  // приёмка необратима: сначала окно с тем, что именно принимают (WAY-ACCEPT-2)
  const [acceptTarget, setAcceptTarget] = useState<DeliveryLine | null>(null);
  const [, setParams] = useSearchParams();

  const closeAccept = () => {
    setAcceptTarget(null);
    accept.reset();
  };

  const closeDispute = () => {
    setDisputeTarget(null);
    dispute.reset();
  };

  // состояние строки уже другое: список перечитывается, а из окна ведёт одна дорога — к самой позиции
  const onRefused = (error: unknown) => {
    if (isStaleLine(error)) void deliveries.refetch();
  };
  const wayOut = (line: DeliveryLine | null, error: unknown, close: () => void) =>
    line && isStaleLine(error)
      ? {
          label: t('pages.deliveries.showCurrent'),
          onClick: () => {
            close();
            setParams({ focus: String(line.id) }, { replace: true });
          },
        }
      : null;

  return (
    <>
      <PageHeader title={t('pages.deliveries.title')} icon={Truck} />
      {deliveries.isPending ? (
        <ListSkeleton />
      ) : deliveries.isError ? (
        <ErrorState error={deliveries.error} onRetry={() => void deliveries.refetch()} />
      ) : deliveries.data.length === 0 ? (
        <EmptyState icon={Truck} title={t('pages.deliveries.emptyTitle')} text={t('pages.deliveries.emptyText')} />
      ) : (
        <div className="flex flex-col gap-4">
          {groupDeliveries(deliveries.data).map((group) => (
            <Card key={group.deal.id} className="gap-3 py-4">
              <CardHeader className="flex flex-wrap items-center justify-between gap-2 px-4">
                <CardTitle className="min-w-0">
                  <h2 className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-base">
                    <DealLink deal={group.deal} showTitle stackTitle />
                    <span className="text-sm font-normal text-muted-foreground">
                      {t('pages.deliveries.progress', { done: group.delivered, total: group.lines.length })}
                    </span>
                  </h2>
                </CardTitle>
                <ManagerButton
                  context={dealContext(group.deal)}
                  label={t(aboutDealKey(group.deal.stage), { number: group.deal.number })}
                />
              </CardHeader>
              <CardContent className="px-4">
                <CompactList
                  className="divide-y"
                  limit={LINES_LIMIT}
                  label={t(dealLabelKey(group.deal.stage), { number: group.deal.number })}
                  items={awaitingFirst(group.lines, focus).map((line) => (
                    <li
                      key={line.id}
                      data-focused-row={focus === String(line.id) ? 'true' : undefined}
                      aria-current={focus === String(line.id) ? 'true' : undefined}
                      className={cn(
                        'flex min-w-0 flex-col gap-2 py-3 first:pt-0 last:pb-0 sm:flex-row sm:items-start sm:justify-between',
                        focus === String(line.id) && FOCUSED_ROW,
                      )}
                    >
                      <div className="flex min-w-0 flex-col gap-0.5">
                        {line.item ? (
                          // ЕД-4: позиция каталога — миниатюра и наш артикул; количество — под названием
                          <ItemCell
                            name={line.title}
                            sku={line.item.sku || null}
                            photoUrl={itemThumbnailUrl(line.item.id, line.item.photo)}
                            kind={line.item.kind}
                            title={
                              <span className="flex min-w-0 flex-col gap-0.5">
                                <span className="text-sm font-medium wrap-break-word">{line.title}</span>
                                <span className="text-xs text-muted-foreground">{formatQuantity(line.quantity, line.unit)}</span>
                              </span>
                            }
                          />
                        ) : (
                          <>
                            <span className="text-sm font-medium wrap-break-word">{line.title}</span>
                            <span className="text-xs text-muted-foreground">{formatQuantity(line.quantity, line.unit)}</span>
                          </>
                        )}
                      </div>
                      <div className="flex min-w-0 flex-col gap-1 text-sm sm:items-end sm:text-right">
                        <StatusBadge entity="delivery" code={line.status} />
                        {RECEIVED_STATUSES.includes(line.status) || line.status === 'shipped' ? null : (
                          <span className="text-muted-foreground">
                            {line.eta ? t('pages.deliveries.eta', { date: formatDate(line.eta) }) : t('pages.deliveries.etaUnknown')}
                          </span>
                        )}
                        <Shipped line={line} />
                        {line.status === 'accepted' && line.accepted_at && !line.resolution ? (
                          <span className="text-muted-foreground">{t('pages.deliveries.acceptedAt', { date: formatDateTime(line.accepted_at) })}</span>
                        ) : null}
                        {line.status === 'accepted' && line.resolution ? (
                          <span className="flex flex-col gap-0.5 text-muted-foreground">
                            {line.remark ? <span className="wrap-break-word">{t('pages.deliveries.remark', { remark: line.remark })}</span> : null}
                            <span className="wrap-break-word">
                              {t('pages.deliveries.settled', {
                                resolution: t(`pages.deliveries.resolution.${line.resolution}`),
                                date: line.accepted_at ? formatDateTime(line.accepted_at) : '',
                              })}
                            </span>
                            {line.resolution_note ? <span className="wrap-break-word">{line.resolution_note}</span> : null}
                          </span>
                        ) : null}
                        {line.status === 'disputed' ? (
                          <span className="flex flex-col gap-0.5 text-muted-foreground">
                            {line.accepted_at ? <span>{t('pages.deliveries.disputedAt', { date: formatDateTime(line.accepted_at) })}</span> : null}
                            {line.remark ? <span className="wrap-break-word">{t('pages.deliveries.remark', { remark: line.remark })}</span> : null}
                          </span>
                        ) : null}
                        {line.status === 'delivered' ? (
                          <div className="mt-1 flex flex-wrap items-center gap-1 sm:justify-end">
                            {doneDealIds.has(group.deal.id) ? null : (
                              <GatedAction>
                                <Button
                                  size="sm"
                                  variant="outline"
                                  onClick={() => setAcceptTarget(line)}
                                  aria-label={t('pages.deliveries.acceptLineNamed', { name: line.title })}
                                >
                                  <CheckCircle2 aria-hidden="true" />
                                  {t('pages.deliveries.acceptLine')}
                                </Button>
                              </GatedAction>
                            )}
                            <GatedAction>
                              <Button
                                size="sm"
                                // alone (completed project) it is outlined: a bare ghost button reads as misaligned text
                                variant={doneDealIds.has(group.deal.id) ? 'outline' : 'ghost'}
                                onClick={() => setDisputeTarget(line)}
                                aria-label={t('pages.deliveries.disputeLineNamed', { name: line.title })}
                              >
                                <AlertTriangle aria-hidden="true" />
                                {t('pages.deliveries.disputeLine')}
                              </Button>
                            </GatedAction>
                          </div>
                        ) : null}
                      </div>
                    </li>
                  ))}
                />
              </CardContent>
            </Card>
          ))}
        </div>
      )}
      <ReasonDialog
        target={disputeTarget?.id ?? null}
        open={Boolean(disputeTarget)}
        onOpenChange={(open) => !open && closeDispute()}
        title={t('pages.deliveries.disputeTitle', { name: disputeTarget?.title ?? '' })}
        description={t('pages.deliveries.disputeText')}
        label={t('pages.deliveries.disputeReason')}
        placeholder={t('pages.deliveries.disputePlaceholder')}
        confirmLabel={t('pages.deliveries.disputeConfirm')}
        pending={dispute.isPending}
        error={dispute.error}
        wayOut={wayOut(disputeTarget, dispute.error, closeDispute)}
        onConfirm={(reason) =>
          disputeTarget &&
          dispute.mutate(
            { id: disputeTarget.id, reason },
            {
              onSuccess: () => {
                toast.success(t('pages.deliveries.disputeSentToast'));
                closeDispute();
              },
              onError: onRefused,
            },
          )
        }
      />
      <ActionDialog
        open={Boolean(acceptTarget)}
        onOpenChange={(open) => !open && closeAccept()}
        title={t('pages.deliveries.acceptTitle')}
        description={t('pages.deliveries.acceptText', {
          number: acceptTarget?.deal.number ?? '',
          name: acceptTarget?.title ?? '',
          // a number and its unit stay on one line
          quantity: acceptTarget ? formatQuantity(acceptTarget.quantity, acceptTarget.unit).split(' ').join('\u00a0') : '',
        })}
        confirmLabel={t('pages.deliveries.acceptConfirm')}
        pending={accept.isPending}
        error={accept.error}
        wayOut={wayOut(acceptTarget, accept.error, closeAccept)}
        onSubmit={() =>
          acceptTarget &&
          accept.mutate(acceptTarget.id, {
            onSuccess: () => {
              toast.success(t('pages.deliveries.lineAcceptedToast', { name: acceptTarget.title }));
              closeAccept();
            },
            onError: onRefused,
          })
        }
      >
        {/* a stale window says why nothing can be accepted — the advice about accepting no longer applies */}
        {isStaleLine(accept.error) ? null : (
          <>
            <p className="text-sm text-muted-foreground">{t('pages.deliveries.acceptFinal')}</p>
            <p className="text-sm text-muted-foreground">{t('pages.deliveries.acceptLater')}</p>
          </>
        )}
      </ActionDialog>
    </>
  );
}

/**
 * Что уже ушло по строке: сколько из заказанного и каждая отгрузка со складским фактом — дата, количество, перевозчик и
 * накладная. Складских отгрузок нет (строка без складского учёта) — дата и накладная самой строки.
 */
function Shipped({ line }: { line: DeliveryLine }) {
  const { t } = useTranslation();
  const shipments = line.shipments ?? [];
  const track = (tracking: string) => (
    <span className="break-all">
      {t('pages.deliveries.tracking')}: <span className="inline-block max-w-full font-mono wrap-anywhere">{tracking}</span>
    </span>
  );
  // накладная, записанная отметкой, а не отгрузкой: у отгрузок своих номеров нет
  const lineTracking = shipments.some((row) => row.tracking) ? null : line.tracking;
  if (shipments.length === 0) {
    return (
      <>
        {line.shipped_at ? (
          <span className="text-muted-foreground">{t('pages.deliveries.shippedAt', { date: formatDateTime(line.shipped_at) })}</span>
        ) : null}
        {lineTracking ? track(lineTracking) : null}
      </>
    );
  }
  const partly = Number(line.shipped_quantity) < Number(line.quantity);
  return (
    <>
      {partly ? (
        <span className="font-medium">
          {t('pages.deliveries.shippedPart', {
            shipped: formatQuantity(line.shipped_quantity, line.unit),
            total: formatQuantity(line.quantity, line.unit),
          })}
        </span>
      ) : null}
      <div className="flex min-w-0 flex-col gap-1">
        {shipments.map((row, index) => (
          <div key={index} className="flex min-w-0 flex-col">
            <span className="text-muted-foreground">
              {t('pages.deliveries.shipment', { date: formatDateTime(row.shipped_at), quantity: formatQuantity(row.quantity, line.unit) })}
            </span>
            {row.carrier ? <span className="wrap-break-word text-muted-foreground">{t('pages.deliveries.carrier', { name: row.carrier })}</span> : null}
            {row.tracking ? track(row.tracking) : null}
          </div>
        ))}
      </div>
      {lineTracking ? track(lineTracking) : null}
    </>
  );
}

/** Доставлено клиенту: ожидаемая дата уже не нужна. */
const RECEIVED_STATUSES: ReadonlyArray<DeliveryLine['status']> = ['delivered', 'accepted', 'disputed'];

export function DocumentsPage() {
  const { t } = useTranslation();
  const [params, setParams] = useSearchParams();
  const [query, setQuery] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const rawKind = params.get('kind');
  const kind: DocumentKind | undefined = isDocumentKind(rawKind) ? rawKind : undefined;
  const documents = useDocuments({
    kind,
    date_from: dateFrom || undefined,
    date_to: dateTo || undefined,
  });

  const filtered = useMemo(() => {
    if (!documents.data) return [];
    if (!query.trim()) return documents.data;
    const q = query.toLowerCase().trim();
    return documents.data.filter((doc) =>
      doc.title.toLowerCase().includes(q) ||
      (doc.number && doc.number.toLowerCase().includes(q)) ||
      (doc.deal && doc.deal.number.toLowerCase().includes(q)),
    );
  }, [documents.data, query]);

  const choose = (next: DocumentKind | undefined) =>
    setParams(
      (current) => {
        const copy = new URLSearchParams(current);
        if (next) copy.set('kind', next);
        else copy.delete('kind');
        return copy;
      },
      { replace: true },
    );

  const exportRegistry = () => {
    if (!filtered.length) return;
    const headers = [
      t('pages.documents.csv.number', '№'),
      t('pages.documents.csv.kind', 'Тип'),
      t('pages.documents.csv.title', 'Название документа'),
      t('pages.documents.csv.docNumber', 'Номер документа'),
      t('pages.documents.csv.date', 'Дата'),
      t('pages.documents.csv.deal', 'Проект'),
      t('pages.documents.csv.size', 'Размер (байт)'),
    ];
    const rows = filtered.map((doc, idx) => [
      String(idx + 1),
      t(`documents.kinds.${doc.kind}`),
      `"${(doc.title || '').replace(/"/g, '""')}"`,
      doc.number || '',
      doc.date || '',
      doc.deal?.number || '',
      doc.size_bytes ? String(doc.size_bytes) : '',
    ]);
    const csvContent = '\uFEFF' + [headers.join(';'), ...rows.map((r) => r.join(';'))].join('\r\n');
    const blob = new Blob([csvContent], { type: 'text/csv;charset=utf-8;' });
    saveBlob(blob, `documents_registry_${new Date().toISOString().slice(0, 10)}.csv`);
    toast.success(t('pages.documents.exportSuccess', 'Реестр документов выгружен'));
  };

  return (
    <>
      <PageHeader
        title={t('pages.documents.title')}
        icon={FolderOpen}
        actions={
          filtered.length > 0 ? (
            <Button variant="outline" size="sm" onClick={exportRegistry}>
              <Download aria-hidden="true" />
              {t('pages.documents.exportRegistry', 'Экспорт реестра')}
            </Button>
          ) : null
        }
      />
      <ListToolbar
        filterLabel={t('pages.documents.filter')}
        options={[undefined, ...DOCUMENT_KINDS].map((option) => ({
          value: option ?? '',
          label: option ? t(`documents.kinds.${option}`) : t('common.all'),
        }))}
        value={kind ?? ''}
        onChange={(next) => choose((next || undefined) as DocumentKind | undefined)}
        search={{ value: query, onChange: setQuery, placeholder: t('pages.documents.searchPlaceholder'), label: t('pages.documents.searchLabel') }}
      >
        <div className="grid w-full grid-cols-2 gap-2 text-xs text-muted-foreground sm:flex sm:w-auto sm:flex-wrap sm:items-center sm:gap-3">
          <div className="flex min-w-0 flex-col gap-1 sm:flex-row sm:items-center sm:gap-1.5">
            <label htmlFor="docs-date-from">{t('pages.documents.dateFrom', 'С даты')}:</label>
            <DateField
              id="docs-date-from"
              value={dateFrom || null}
              onChange={(v) => setDateFrom(v || '')}
              className="h-9 w-full text-xs sm:w-32"
            />
          </div>
          <div className="flex min-w-0 flex-col gap-1 sm:flex-row sm:items-center sm:gap-1.5">
            <label htmlFor="docs-date-to">{t('pages.documents.dateTo', 'По дату')}:</label>
            <DateField
              id="docs-date-to"
              value={dateTo || null}
              onChange={(v) => setDateTo(v || '')}
              className="h-9 w-full text-xs sm:w-32"
            />
          </div>
          {(dateFrom || dateTo) && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="h-9 text-xs max-sm:col-span-2"
              onClick={() => {
                setDateFrom('');
                setDateTo('');
              }}
            >
              {t('common.reset')}
            </Button>
          )}
        </div>
      </ListToolbar>
      {documents.isPending ? (
        <ListSkeleton />
      ) : documents.isError ? (
        <ErrorState error={documents.error} onRetry={() => void documents.refetch()} />
      ) : documents.data.length === 0 ? (
        <EmptyState
          icon={FolderOpen}
          title={kind ? t('pages.documents.emptyKindTitle') : t('pages.documents.emptyTitle')}
          text={kind ? t('pages.documents.emptyKindText') : t('pages.documents.emptyText')}
        >
          {kind ? (
            <Button variant="outline" onClick={() => choose(undefined)}>
              {t('pages.documents.showAll')}
            </Button>
          ) : null}
        </EmptyState>
      ) : filtered.length === 0 ? (
        <NoMatchState
          title={t('pages.documents.noMatchTitle')}
          text={t('pages.documents.noMatchText', { query: query.trim() })}
          resetLabel={t('pages.documents.clearSearch')}
          onReset={() => setQuery('')}
        />
      ) : (
        <ResponsiveList<PortalDocument>
          label={t('pages.documents.title')}
          rows={filtered}
          getRowId={(row) => row.id}
          title={{ header: t('pages.documents.columns.document'), cell: (row) => <span className="font-medium">{row.title}</span> }}
          columns={[
            { id: 'kind', header: t('pages.documents.columns.kind'), cell: (row) => t(`documents.kinds.${row.kind}`) },
            { id: 'date', header: t('pages.documents.columns.date'), cell: (row) => <span className="whitespace-nowrap">{formatDate(row.date)}</span> },
            // 0 — the PDF is not built yet: the download waits for it (202), the list does not claim an empty file.
            {
              id: 'size',
              header: t('pages.documents.columns.size'),
              cell: (row) => (row.size_bytes ? formatFileSize(row.size_bytes) : t('documents.preparing')),
            },
            { id: 'deal', header: t('pages.documents.columns.deal'), cell: (row) => <DealLink deal={row.deal} /> },
          ]}
          actions={{
            header: t('common.actions'),
            cell: (row) => <DocumentButton documentId={row.id} fileName={row.file_name ?? `${row.number}.pdf`} label={row.title} />,
          }}
        />
      )}
    </>
  );
}
