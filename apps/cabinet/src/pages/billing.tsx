import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { AlertTriangle, CalendarCheck, CalendarX2, CheckCircle2, ClipboardCheck, Download, FileSignature, PenLine, Receipt, Undo2, Wallet } from 'lucide-react';
import { toast } from '@/lib/toast';

import type { Act, Contract, Invoice, PaymentProof } from '@/api/portal';
import { useAcceptAct, useActs, useContracts, useDeclineContractRenewal, useInvoices, useRestoreContractRenewal, useReturnAct, useSignContract, useSubmitContractRemarks, useSubmitPaymentProof } from '@/api/queries';
import { ActionDialog } from '@/components/ActionDialog';
import { BillingNavTabs } from '@/components/BillingNavTabs';
import { ContractNextStep } from '@/components/ContractNextStep';
import { ConsequenceCallout } from '@/components/ConsequenceCallout';
import { DateField } from '@/components/DateField';
import { DealLink, SummaryNote } from '@/components/Details';
import { DocumentButton, DocumentMenuItem } from '@/components/DocumentButton';
import { downloadContractDocx } from '@/lib/download';
import { EmptyState } from '@/components/EmptyState';
import { Field, FieldPair } from '@/components/FieldPair';
import { FileField } from '@/components/FileField';
import { PageHeader } from '@/components/PageHeader';
import { ErrorState, ListSkeleton } from '@/components/QueryStates';
import { ReasonDialog } from '@/components/ReasonDialog';
import { ResponsiveList } from '@/components/ResponsiveList';
import { StatusBadge } from '@/components/StatusBadge';
import { TimeLeft } from '@/components/TimeLeft';
import { ManagerMenuItem } from '@/components/TelegramLinkButton';
import { CompactList } from '@/components/list/CompactList';
import { RowMenu, RowMenuAction } from '@/components/list/RowMenu';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import { DESKTOP_QUERY, WIDE_QUERY, useMediaQuery } from '@/hooks/useMediaQuery';
import { useNow } from '@/hooks/useNow';
import { EMPTY_VALUE, businessToday, currencyLabel, formatDate, formatDateTime, formatTime, formatMoney, sumByCurrency } from '@/lib/format';
import { invoiceOpen, invoiceView, parseAmount, PROOF_COMMENT_MAX } from '@/lib/invoice';
import { dealContext } from '@/lib/messages';
import { contractAwaitsClient } from '@/lib/status';
import { editionProblem, scanProblem, type UploadProblem } from '@/lib/upload';
import { CanAct, GatedAction } from '@/session/CanAct';

/**
 * Договоры, счета и акты (B2B `ContractsPage`, `InvoicesPage`, `ActsPage`, `RejectActDialog`) — проекция
 * клиента: подписать договор (простая подпись подтверждением, DECISIONS 2026-10-13), видеть остаток и
 * просрочку счёта, принять акт или вернуть его с причиной. Действия — только при `can_act`.
 */

/** Пункт меню строки: скачать документ или пометка «файл готовится», если ERP ещё не выпустил PDF. */
function RowDocumentItem({ documentId, number }: { documentId: number | null | undefined; number: string }) {
  const { t } = useTranslation();
  if (documentId === null || documentId === undefined) {
    return (
      <RowMenuAction icon={Download} disabled onSelect={() => undefined}>
        {t('documents.notIssued')}
      </RowMenuAction>
    );
  }
  return <DocumentMenuItem documentId={documentId} fileName={`${number}.pdf`} />;
}

// --- договоры ------------------------------------------------------------------------------------

/** Срок договора (ДС-1) второй строкой под номером: «до 31.12.2026 · продлится сам»; без срока — ничего. Считает ERP. */
function ContractTermLine({ term }: { term: Contract['term'] }) {
  const { t } = useTranslation();
  if (!term) return null;
  return (
    <span className="text-xs font-normal text-muted-foreground">
      {term.valid_until ? t('pages.contracts.term.until', { date: formatDate(term.valid_until) }) : t('pages.contracts.term.open')}
      {' · '}
      {t(`pages.contracts.term.state.${term.state}`)}
    </span>
  );
}

/** Moment of a signature in a narrow column: the date and the time are two whole lines, not three broken ones. */
function SignedAt({ value }: { value: string | null | undefined }) {
  if (!value) return <>{EMPTY_VALUE}</>;
  return (
    <span className="inline-flex flex-wrap justify-end gap-x-1 lg:flex-col lg:justify-start">
      <span className="whitespace-nowrap">{formatDate(value)}</span>
      <span className="whitespace-nowrap text-muted-foreground">{formatTime(value)}</span>
    </span>
  );
}

export function ContractsPage() {
  const { t } = useTranslation();
  const contracts = useContracts();
  const sign = useSignContract();
  const decline = useDeclineContractRenewal();
  const restore = useRestoreContractRenewal();
  const desktop = useMediaQuery(DESKTOP_QUERY);
  // from 1280 the status pill is one line; a narrower table has no width for it and the pill wraps
  const wide = useMediaQuery(WIDE_QUERY);
  const [target, setTarget] = useState<Contract | null>(null);
  const [remarking, setRemarking] = useState<Contract | null>(null);
  const [declining, setDeclining] = useState<Contract | null>(null);
  const awaiting = (contracts.data ?? []).filter((item) => contractAwaitsClient(item.status)).length;
  const toSign = (contracts.data ?? []).filter((item) => item.awaits_client_signature).length;

  const close = () => {
    setTarget(null);
    sign.reset();
  };

  return (
    <>
      <PageHeader title={t('pages.contracts.title')} icon={FileSignature} />
      <BillingNavTabs />
      {contracts.isPending ? (
        <ListSkeleton />
      ) : contracts.isError ? (
        <ErrorState error={contracts.error} onRetry={() => void contracts.refetch()} />
      ) : contracts.data.length === 0 ? (
        <EmptyState icon={FileSignature} title={t('pages.contracts.emptyTitle')} text={t('pages.contracts.emptyText')} />
      ) : (
        <>
          {awaiting > 0 ? <SummaryNote icon={PenLine}>{t('pages.contracts.awaiting', { count: awaiting })}</SummaryNote> : null}
          {toSign > 0 ? <SummaryNote icon={FileSignature}>{t('pages.contracts.awaitingSignature', { count: toSign })}</SummaryNote> : null}
          <ResponsiveList<Contract>
            label={t('pages.contracts.title')}
            rows={contracts.data}
            getRowId={(row) => row.id}
            title={{
              header: t('pages.contracts.columns.contract'),
              className: 'min-w-32',
              cell: (row) => (
                <span className="flex flex-col">
                  <span className="font-medium whitespace-nowrap">{row.number}</span>
                  {row.deal ? (
                    <span className="text-xs font-normal">
                      <DealLink deal={row.deal} numberOnly={desktop} />
                    </span>
                  ) : null}
                  <ContractTermLine term={row.term} />
                </span>
              ),
            }}
            columns={[
              {
                id: 'status',
                header: t('pages.contracts.columns.status'),
                whole: wide,
                cell: (row) => (
                  <div className="flex flex-col items-start gap-1">
                    <StatusBadge entity="contract" code={row.status} nowrap={wide} />
                    {row.remark ? (
                      <span className="max-w-56 text-xs whitespace-normal text-muted-foreground">
                        {row.remark.state === 'review'
                          ? t('pages.contracts.remarks.review')
                          : t('pages.contracts.remarks.answered', { text: row.remark.response ?? '' })}
                      </span>
                    ) : null}
                    <ContractNextStep contract={row} />
                  </div>
                ),
              },
              {
                id: 'client',
                header: t('pages.contracts.columns.client'),
                cell: (row) => <SignedAt value={row.signed_by_client_at} />,
              },
              {
                id: 'company',
                header: t('pages.contracts.columns.company'),
                cell: (row) => <SignedAt value={row.signed_by_company_at} />,
              },
            ]}
            actions={{
              header: t('common.actions'),
              cell: (row) => (
                <>
                  {/* the main action first: in the row and in the phone column */}
                  {contractAwaitsClient(row.status) && row.remark?.state !== 'review' ? (
                    <GatedAction>
                      <Button size="sm" onClick={() => setTarget(row)} aria-label={t('pages.contracts.signNamed', { number: row.number })}>
                        {t('pages.contracts.sign')}
                      </Button>
                    </GatedAction>
                  ) : null}
                  {contractAwaitsClient(row.status) && row.remark?.state !== 'review' ? (
                    <GatedAction>
                      <Button size="sm" variant="outline" onClick={() => setRemarking(row)} aria-label={t('pages.contracts.remarks.openNamed', { number: row.number })}>
                        {t('pages.contracts.remarks.open')}
                      </Button>
                    </GatedAction>
                  ) : null}
                  {row.document_id !== null && row.document_id !== undefined ? (
                    <DocumentButton
                      documentId={row.document_id}
                      fileName={`${row.number}.pdf`}
                      label={row.number}
                      variant={row.awaits_client_signature ? 'default' : contractAwaitsClient(row.status) ? 'ghost' : 'outline'}
                      text={row.awaits_client_signature ? t('pages.contracts.downloadToSign') : undefined}
                    />
                  ) : null}
                  {row.term?.can_decline ? (
                    <CanAct>
                      <Button
                        size="sm"
                        variant="ghost"
                        title={t('pages.contracts.term.declineHint')}
                        onClick={() => setDeclining(row)}
                        aria-label={t('pages.contracts.term.declineNamed', { number: row.number })}
                      >
                        <CalendarX2 aria-hidden="true" />
                        {t('pages.contracts.term.decline')}
                      </Button>
                    </CanAct>
                  ) : null}
                  <RowMenu name={row.number}>
                    {row.document_id === null || row.document_id === undefined ? (
                      <RowDocumentItem documentId={row.document_id} number={row.number} />
                    ) : null}
                    {row.can_download_docx ? (
                      <RowMenuAction icon={Download} onSelect={() => void downloadContractDocx(row.id, `${row.number}.docx`)}>
                        {t('pages.contracts.remarks.docx')}
                      </RowMenuAction>
                    ) : null}
                    {row.term?.can_restore ? (
                      <CanAct>
                        <RowMenuAction
                          icon={CalendarCheck}
                          onSelect={() =>
                            restore.mutate(row.id, {
                              onSuccess: (next) => toast.success(t('pages.contracts.term.restored', { number: next.number })),
                            })
                          }
                        >
                          {t('pages.contracts.term.restore')}
                        </RowMenuAction>
                      </CanAct>
                    ) : null}
                    <ManagerMenuItem context={dealContext(row.deal)} label={t('manager.aboutContract', { number: row.number })} />
                  </RowMenu>
                </>
              ),
            }}
          />
        </>
      )}
      <ContractRemarksDialog contract={remarking} onClose={() => setRemarking(null)} />
      <ActionDialog
        open={declining !== null}
        onOpenChange={(open) => {
          if (!open) {
            setDeclining(null);
            decline.reset();
          }
        }}
        title={t('pages.contracts.term.declineTitle', { number: declining?.number ?? '' })}
        description={t('pages.contracts.term.declineText', {
          until: declining?.term?.valid_until ? formatDate(declining.term.valid_until) : '',
          notice: declining?.term?.last_notice_date ? formatDate(declining.term.last_notice_date) : '',
        })}
        confirmLabel={t('pages.contracts.term.decline')}
        pending={decline.isPending}
        error={decline.error}
        onSubmit={() =>
          declining &&
          decline.mutate(declining.id, {
            onSuccess: (next) => {
              toast.success(t('pages.contracts.term.declined', { number: next.number }));
              setDeclining(null);
            },
          })
        }
      />
      <ActionDialog
        open={target !== null}
        onOpenChange={(open) => !open && close()}
        title={t('pages.contracts.signTitle', { number: target?.number ?? '' })}
        description={t('pages.contracts.signText')}
        confirmLabel={t('pages.contracts.signConfirm')}
        pending={sign.isPending}
        error={sign.error}
        onSubmit={() =>
          target &&
          sign.mutate(target.id, {
            onSuccess: (signed) => {
              toast.success(
                signed.status === 'signed'
                  ? t('pages.contracts.signedBoth', { number: signed.number })
                  : t('pages.contracts.signedClient', { number: signed.number }),
              );
              close();
            },
          })
        }
      />
    </>
  );
}

/** «Есть замечания» (ДП-1): одно окно — что изменить и, при желании, своя редакция (Word или Excel); файл — вложение. */
function ContractRemarksDialog({ contract, onClose }: { contract: Contract | null; onClose: () => void }) {
  const { t } = useTranslation();
  const id = useId();
  const submit = useSubmitContractRemarks();
  const [comment, setComment] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [problem, setProblem] = useState<UploadProblem | 'commentMissing' | null>(null);

  const close = () => {
    setComment('');
    setFile(null);
    setProblem(null);
    submit.reset();
    onClose();
  };
  const choose = (picked: File | null) => {
    submit.reset();
    const found = picked ? editionProblem(picked) : null;
    setProblem(found);
    setFile(picked && !found ? picked : null);
  };
  const send = () => {
    if (!contract) return;
    if (!comment.trim()) return setProblem('commentMissing');
    setProblem(null);
    submit.mutate(
      { id: contract.id, comment: comment.trim(), file },
      {
        onSuccess: () => {
          toast.success(t('pages.contracts.remarks.sent', { number: contract.number }));
          close();
        },
      },
    );
  };

  return (
    <ActionDialog
      open={contract !== null}
      onOpenChange={(open) => !open && close()}
      title={t('pages.contracts.remarks.title', { number: contract?.number ?? '' })}
      description={t('pages.contracts.remarks.text')}
      confirmLabel={t('pages.contracts.remarks.confirm')}
      pending={submit.isPending}
      error={submit.error}
      message={problem ? t(`pages.contracts.remarks.problem.${problem}`) : null}
      onSubmit={send}
    >
      <div className="flex flex-col gap-4">
        <div className="flex flex-col gap-2">
          <Label htmlFor={`${id}-comment`}>{t('pages.contracts.remarks.comment')}</Label>
          <Textarea id={`${id}-comment`} value={comment} rows={4} maxLength={4000} onChange={(event) => setComment(event.target.value)} />
        </div>
        <div className="flex flex-col gap-2">
          <Label htmlFor={`${id}-file`}>{t('pages.contracts.remarks.file')}</Label>
          <FileField id={`${id}-file`} value={file} accept=".docx,.xlsx" describedBy={`${id}-file-hint`} invalid={problem === 'tooLarge' || problem === 'badType'} onChange={choose} />
          <p id={`${id}-file-hint`} className="text-xs text-muted-foreground">
            {t('pages.contracts.remarks.fileHint')}
          </p>
        </div>
      </div>
    </ActionDialog>
  );
}

// --- счета ------------------------------------------------------------------------------------

export function InvoicesPage() {
  const { t } = useTranslation();
  const invoices = useInvoices();
  const now = useNow();
  const views = new Map((invoices.data ?? []).map((invoice) => [invoice.id, invoiceView(invoice, now)]));
  const desktop = useMediaQuery(DESKTOP_QUERY);
  const open = (invoices.data ?? []).filter((invoice) => invoice.status !== 'paid' && invoice.status !== 'cancelled');
  const toPay = sumByCurrency(open.map((invoice) => views.get(invoice.id)?.remaining).filter((money) => money !== null && money !== undefined));
  const overdue = open.filter((invoice) => views.get(invoice.id)?.overdueDays).length;
  const [paying, setPaying] = useState<Invoice | null>(null);

  return (
    <>
      <PageHeader title={t('pages.invoices.title')} icon={Receipt} />
      <BillingNavTabs />
      {invoices.isPending ? (
        <ListSkeleton />
      ) : invoices.isError ? (
        <ErrorState error={invoices.error} onRetry={() => void invoices.refetch()} />
      ) : invoices.data.length === 0 ? (
        <EmptyState icon={Receipt} title={t('pages.invoices.emptyTitle')} text={t('pages.invoices.emptyText')} />
      ) : (
        <>
          <div className="mb-4 grid gap-3 sm:grid-cols-2">
            <Card className="py-4">
              <CardContent className="flex items-start gap-3 px-4">
                <Wallet className="mt-0.5 size-5 shrink-0 text-muted-foreground" aria-hidden="true" />
                <div className="min-w-0">
                  <p className="text-sm text-muted-foreground">{t('pages.invoices.toPay')}</p>
                  {toPay.length ? (
                    toPay.map((money) => (
                      <p key={money.currency} className="text-lg font-semibold tabular-nums wrap-break-word">
                        {formatMoney(money)}
                      </p>
                    ))
                  ) : (
                    <p className="text-lg font-semibold">{t('pages.invoices.nothingToPay')}</p>
                  )}
                </div>
              </CardContent>
            </Card>
            <Card className="py-4">
              <CardContent className="flex items-start gap-3 px-4">
                {overdue ? (
                  <AlertTriangle className="mt-0.5 size-5 shrink-0 text-destructive" aria-hidden="true" />
                ) : (
                  <CheckCircle2 className="mt-0.5 size-5 shrink-0 text-success" aria-hidden="true" />
                )}
                <div>
                  <p className="text-sm text-muted-foreground">{t('pages.invoices.overdueTitle')}</p>
                  <p className="text-lg font-semibold">
                    {overdue ? t('pages.invoices.overdueCount', { count: overdue }) : EMPTY_VALUE}
                  </p>
                </div>
              </CardContent>
            </Card>
          </div>
          <ResponsiveList<Invoice>
            label={t('pages.invoices.title')}
            rows={invoices.data}
            getRowId={(row) => row.id}
            title={{
              header: t('pages.invoices.columns.invoice'),
              cell: (row) => (
                <span className="flex min-w-0 flex-col gap-1">
                  <span className="font-medium whitespace-nowrap">{row.number}</span>
                  {/* проект — под номером, а не отдельной колонкой: таблица помещается на 1280 без прокрутки (СЦ-7, N9) */}
                  <span className="text-xs font-normal">
                    <DealLink deal={row.deal} numberOnly={desktop} />
                  </span>
                </span>
              ),
              className: 'min-w-0 max-w-52',
            }}
            detail={(row) => (row.proofs.length ? <ProofList invoice={row} /> : null)}
            columns={[
              {
                id: 'status',
                header: t('pages.invoices.columns.status'),
                cell: (row) => <StatusBadge entity="invoice" code={views.get(row.id)?.displayStatus ?? row.status} nowrap />,
              },
              { id: 'total', header: t('pages.invoices.columns.total'), cell: (row) => formatMoney(row.total), className: 'text-right tabular-nums whitespace-nowrap' },
              { id: 'paid', header: t('pages.invoices.columns.paid'), cell: (row) => formatMoney(row.paid), className: 'text-right tabular-nums whitespace-nowrap' },
              {
                id: 'remaining',
                emptyFor: (row) => row.status === 'cancelled',
                header: t('pages.invoices.columns.remaining'),
                // отменённый счёт не ждёт денег: остатка и срока у него нет
                cell: (row) => (row.status === 'cancelled' ? null : <span className="font-medium">{formatMoney(views.get(row.id)?.remaining)}</span>),
                className: 'text-right tabular-nums whitespace-nowrap',
              },
              {
                id: 'due',
                emptyFor: (row) => row.status === 'cancelled',
                header: t('pages.invoices.columns.due'),
                cell: (row) => {
                  if (row.status === 'cancelled') return null;
                  const days = views.get(row.id)?.overdueDays;
                  return (
                    <span className="inline-flex flex-wrap items-center justify-end gap-1 lg:flex-col lg:items-start lg:gap-0">
                      <span className="whitespace-nowrap">{formatDate(row.due_date)}</span>
                      {days ? <span className="text-xs font-medium text-destructive">{t('pages.invoices.lateDays', { count: days })}</span> : null}
                      {!days && invoiceOpen(row) ? <TimeLeft date={row.due_date} now={now} /> : null}
                    </span>
                  );
                },
              },
            ]}
            actions={{
              header: t('common.actions'),
              cell: (row) => (
                <>
                  {/* text only: with the icon the columns of a 1280 table do not fit and sums get cut */}
                  {invoiceOpen(row) ? (
                    <GatedAction>
                      <Button size="sm" variant="outline" onClick={() => setPaying(row)} aria-label={t('pages.invoices.payNamed', { number: row.number })}>
                        {t('pages.invoices.payButton')}
                      </Button>
                    </GatedAction>
                  ) : null}
                  <RowMenu name={row.number}>
                    <RowDocumentItem documentId={row.document_id} number={row.number} />
                    <ManagerMenuItem context={{ kind: 'invoice', id: row.id, number: row.number }} label={t('manager.aboutInvoice', { number: row.number })} />
                  </RowMenu>
                </>
              ),
            }}
          />
        </>
      )}
      <PaymentProofDialog invoice={paying} remaining={paying ? views.get(paying.id)?.remaining : null} onClose={() => setPaying(null)} />
    </>
  );
}

/**
 * Платёжки счёта со статусом проверки (`Invoice.proofs`): что клиент отправил и что с ней сделал менеджер. Блок во всю
 * ширину под строкой счёта, одна платёжка — одна строка; на узком экране части строки переносятся целиком.
 */
function ProofList({ invoice }: { invoice: Invoice }) {
  const { t } = useTranslation();
  return (
    <div className="flex flex-col gap-1 text-xs font-normal">
      <CompactList
        // the table: one pill column of the same width under every invoice, the text beside it
        className="gap-2 lg:grid lg:grid-cols-[11rem_minmax(0,1fr)] lg:gap-x-3 lg:gap-y-1"
        limit={2}
        label={t('pages.invoices.proofsLabel', { number: invoice.number })}
        items={invoice.proofs.map((proof) => (
          <li key={proof.id} className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-0.5 text-muted-foreground lg:col-span-full lg:grid lg:grid-cols-subgrid lg:items-start">
            <span className="lg:justify-self-start">
              <StatusBadge entity="proof" code={proof.status} nowrap />
            </span>
            {/* on the phone the parts stay in the stack of the row; in the table they wrap inside their own column */}
            <div data-slot="proof-text" className="contents lg:flex lg:min-w-0 lg:flex-wrap lg:gap-x-3 lg:gap-y-0.5 lg:pt-0.5">
              <span>{t('pages.invoices.proofLine', { date: formatDateTime(proof.submitted_at) })}</span>
              <span className="min-w-0 wrap-anywhere">{proof.file_name}</span>
              <ProofClaim proof={proof} />
              {proof.status === 'rejected' && proof.reject_reason ? (
                <span className="min-w-0 wrap-anywhere">{t('pages.invoices.proofRejected', { reason: proof.reject_reason })}</span>
              ) : null}
            </div>
          </li>
        ))}
      />
    </div>
  );
}

function ProofClaim({ proof }: { proof: PaymentProof }) {
  const { t } = useTranslation();
  if (proof.amount) {
    const amount = formatMoney(proof.amount);
    const text = proof.paid_on
      ? t('pages.invoices.proofClaimedDate', { amount, date: formatDate(proof.paid_on) })
      : t('pages.invoices.proofClaimed', { amount });
    return <span>{text}</span>;
  }
  if (proof.paid_on) return <span>{t('pages.invoices.proofPaidOn', { date: formatDate(proof.paid_on) })}</span>;
  return null;
}

type ProofProblem = 'fileMissing' | UploadProblem | 'amount' | 'future' | 'dateInvalid';

/**
 * «Я оплатил» (SPEC-v3 §3.1 шаг 8, §8): файл платёжного поручения обязателен, дата, сумма и комментарий — по желанию.
 * Файл — `POST /uploads`, затем `POST /invoices/{id}/proofs`. Платёжка не деньги: статус счёта меняет менеджер, когда
 * сверит поступление с выпиской (так и написано в «Что произойдёт»).
 */
function PaymentProofDialog({
  invoice,
  remaining,
  onClose,
}: {
  invoice: Invoice | null;
  remaining: Invoice['total'] | null | undefined;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const id = useId();
  const now = useNow();
  const submit = useSubmitPaymentProof();
  const [file, setFile] = useState<File | null>(null);
  const [paidOn, setPaidOn] = useState<string | null>('');
  const [amount, setAmount] = useState('');
  const [comment, setComment] = useState('');
  const [problem, setProblem] = useState<ProofProblem | null>(null);
  const today = businessToday(now);

  const close = () => {
    setFile(null);
    setPaidOn('');
    setAmount('');
    setComment('');
    setProblem(null);
    submit.reset();
    onClose();
  };

  const choose = (picked: File | null) => {
    submit.reset();
    if (!picked) {
      setFile(null);
      setProblem(null);
      return;
    }
    const found = scanProblem(picked);
    setProblem(found);
    setFile(found ? null : picked);
  };

  const send = () => {
    if (!invoice) return;
    if (!file) return setProblem(problem === 'tooLarge' || problem === 'badType' ? problem : 'fileMissing');
    const parsed = parseAmount(amount);
    if (parsed === 'invalid') return setProblem('amount');
    if (paidOn === null) return setProblem('dateInvalid');
    if (paidOn && paidOn > today) return setProblem('future');
    setProblem(null);
    submit.mutate(
      { id: invoice.id, file, paid_on: paidOn || null, amount: parsed, comment: comment.trim() || null },
      {
        onSuccess: () => {
          toast.success(t('pages.invoices.proofDialog.sent', { number: invoice.number }));
          close();
        },
      },
    );
  };

  const optional = <span className="font-normal text-muted-foreground">({t('pages.invoices.proofDialog.optional')})</span>;
  return (
    <ActionDialog
      open={invoice !== null}
      onOpenChange={(open) => !open && close()}
      title={t('pages.invoices.proofDialog.title', { number: invoice?.number ?? '' })}
      description={t('pages.invoices.proofDialog.text', { remaining: formatMoney(remaining) })}
      confirmLabel={t('pages.invoices.proofDialog.confirm')}
      pending={submit.isPending}
      error={submit.error}
      message={problem ? t(`pages.invoices.proofDialog.problem.${problem}`) : null}
      onSubmit={send}
    >
      <div className="flex flex-col gap-4">
        <div className="flex flex-col gap-2">
          <Label htmlFor={`${id}-file`}>{t('pages.invoices.proofDialog.file')}</Label>
          <FileField
            id={`${id}-file`}
            value={file}
            accept=".pdf,image/*"
            describedBy={`${id}-file-hint`}
            invalid={problem === 'fileMissing' || problem === 'tooLarge' || problem === 'badType'}
            onChange={choose}
          />
          <p id={`${id}-file-hint`} className="text-xs text-muted-foreground">
            {t('pages.invoices.proofDialog.fileHint')}
          </p>
        </div>
        <FieldPair>
          <Field>
            <Label htmlFor={`${id}-date`}>
              {t('pages.invoices.proofDialog.paidOn')} {optional}
            </Label>
            <DateField
              id={`${id}-date`}
              value={paidOn}
              describedBy={`${id}-date-hint`}
              invalid={problem === 'future' || problem === 'dateInvalid'}
              onChange={setPaidOn}
            />
            <p id={`${id}-date-hint`} className="text-xs text-muted-foreground">
              {t('pages.invoices.proofDialog.paidOnHint')}
            </p>
          </Field>
          <Field>
            <Label htmlFor={`${id}-amount`}>
              {t('pages.invoices.proofDialog.amount', { currency: invoice ? currencyLabel(invoice.total.currency) : '' })} {optional}
            </Label>
            <Input
              id={`${id}-amount`}
              inputMode="decimal"
              autoComplete="off"
              value={amount}
              aria-describedby={`${id}-amount-hint`}
              aria-invalid={problem === 'amount' ? true : undefined}
              onChange={(event) => setAmount(event.target.value)}
            />
            <p id={`${id}-amount-hint`} className="text-xs text-muted-foreground">
              {t('pages.invoices.proofDialog.amountHint')}
            </p>
          </Field>
        </FieldPair>
        <div className="flex flex-col gap-2">
          <Label htmlFor={`${id}-comment`}>
            {t('pages.invoices.proofDialog.comment')} {optional}
          </Label>
          <Textarea
            id={`${id}-comment`}
            rows={3}
            maxLength={PROOF_COMMENT_MAX}
            value={comment}
            placeholder={t('pages.invoices.proofDialog.commentPlaceholder')}
            onChange={(event) => setComment(event.target.value)}
          />
        </div>
        <ConsequenceCallout text={t('pages.invoices.proofDialog.consequence')} />
      </div>
    </ActionDialog>
  );
}

// --- акты ---------------------------------------------------------------------------------------

export function ActsPage() {
  const { t } = useTranslation();
  const acts = useActs();
  const giveBack = useReturnAct();
  const [target, setTarget] = useState<{ act: Act; action: 'accept' | 'return' } | null>(null);
  const awaiting = (acts.data ?? []).filter((act) => act.status === 'issued').length;

  const close = () => {
    setTarget(null);
    giveBack.reset();
  };

  return (
    <>
      <PageHeader title={t('pages.acts.title')} icon={ClipboardCheck} />
      <BillingNavTabs />
      {acts.isPending ? (
        <ListSkeleton />
      ) : acts.isError ? (
        <ErrorState error={acts.error} onRetry={() => void acts.refetch()} />
      ) : acts.data.length === 0 ? (
        <EmptyState icon={ClipboardCheck} title={t('pages.acts.emptyTitle')} text={t('pages.acts.emptyText')} />
      ) : (
        <>
          {awaiting > 0 ? <SummaryNote icon={ClipboardCheck}>{t('pages.acts.awaiting', { count: awaiting })}</SummaryNote> : null}
          <ResponsiveList<Act>
            label={t('pages.acts.title')}
            rows={acts.data}
            getRowId={(row) => row.id}
            title={{
              header: t('pages.acts.columns.act'),
              cell: (row) => (
                <span className="flex flex-col gap-0.5">
                  <span className="font-medium whitespace-nowrap">{row.number}</span>
                  {row.status === 'returned' && row.returned_reason ? (
                    <span className="font-normal text-muted-foreground">
                      {t('pages.acts.returnedReason', { reason: row.returned_reason })}
                    </span>
                  ) : null}
                </span>
              ),
            }}
            columns={[
              { id: 'status', header: t('pages.acts.columns.status'), cell: (row) => <StatusBadge entity="act" code={row.status} /> },
              { id: 'issued', header: t('pages.acts.columns.issued'), cell: (row) => formatDate(row.issued_at) },
              { id: 'deal', header: t('pages.acts.columns.deal'), cell: (row) => <DealLink deal={row.deal} /> },
            ]}
            actions={{
              header: t('common.actions'),
              cell: (row) => (
                <>
                  {row.status === 'issued' ? (
                    <GatedAction>
                      <Button size="sm" onClick={() => setTarget({ act: row, action: 'accept' })} aria-label={t('pages.acts.acceptNamed', { number: row.number })}>
                        <CheckCircle2 aria-hidden="true" />
                        {t('pages.acts.accept')}
                      </Button>
                    </GatedAction>
                  ) : null}
                  <RowMenu name={row.number}>
                    <RowDocumentItem documentId={row.document_id} number={row.number} />
                    {row.scan_document_id !== null && row.scan_document_id !== undefined ? (
                      <DocumentMenuItem
                        documentId={row.scan_document_id}
                        fileName={`${row.number}-scan.pdf`}
                        text={t('pages.acts.scan')}
                      />
                    ) : null}
                    <ManagerMenuItem context={{ kind: 'act', id: row.id, number: row.number }} label={t('manager.aboutAct', { number: row.number })} />
                    {row.status === 'issued' ? (
                      <CanAct>
                        <RowMenuAction icon={Undo2} onSelect={() => setTarget({ act: row, action: 'return' })}>
                          {t('pages.acts.return')}
                        </RowMenuAction>
                      </CanAct>
                    ) : null}
                  </RowMenu>
                </>
              ),
            }}
          />
        </>
      )}
      <AcceptActDialog act={target?.action === 'accept' ? target.act : null} onClose={close} />
      <ReasonDialog
        target={target?.act.id ?? null}
        open={target?.action === 'return'}
        onOpenChange={(open) => !open && close()}
        title={t('pages.acts.returnTitle', { number: target?.act.number ?? '' })}
        description={t('pages.acts.returnText')}
        label={t('pages.acts.returnReason')}
        placeholder={t('pages.acts.returnPlaceholder')}
        confirmLabel={t('pages.acts.returnConfirm')}
        pending={giveBack.isPending}
        error={giveBack.error}
        onConfirm={(reason) =>
          target &&
          giveBack.mutate(
            { id: target.act.id, reason },
            {
              onSuccess: (act) => {
                toast.success(t('pages.acts.returnedToast', { number: act.number }));
                close();
              },
            },
          )
        }
      />
    </>
  );
}

/**
 * Приёмка акта. Скан подписанного экземпляра необязателен: с ним — `POST /uploads`, затем
 * `POST /acts/{id}/accept {upload_id}` (ERP кладёт скан в `scan_document_id`), без него — приёмка без тела.
 */
function AcceptActDialog({ act, onClose }: { act: Act | null; onClose: () => void }) {
  const { t } = useTranslation();
  const id = useId();
  const accept = useAcceptAct();
  const [scan, setScan] = useState<File | null>(null);
  const [problem, setProblem] = useState<UploadProblem | null>(null);

  const close = () => {
    setScan(null);
    setProblem(null);
    accept.reset();
    onClose();
  };

  const choose = (file: File | null) => {
    accept.reset();
    if (!file) {
      setScan(null);
      setProblem(null);
      return;
    }
    const found = scanProblem(file);
    setProblem(found);
    setScan(found ? null : file);
  };

  return (
    <ActionDialog
      open={act !== null}
      onOpenChange={(open) => !open && close()}
      title={t('pages.acts.acceptTitle', { number: act?.number ?? '' })}
      description={t('pages.acts.acceptText')}
      confirmLabel={t('pages.acts.acceptConfirm')}
      pending={accept.isPending}
      error={accept.error}
      message={problem ? t(`pages.acts.scanProblem.${problem}`) : null}
      onSubmit={() =>
        act &&
        !problem &&
        accept.mutate(
          { id: act.id, scan },
          {
            onSuccess: (accepted) => {
              toast.success(t('pages.acts.acceptedToast', { number: accepted.number }));
              close();
            },
          },
        )
      }
    >
      <div className="flex flex-col gap-2">
        <Label htmlFor={id}>{t('pages.acts.scanLabel')}</Label>
        <FileField id={id} value={scan} accept=".pdf,image/*" describedBy={`${id}-hint`} invalid={Boolean(problem)} onChange={choose} />
        <p id={`${id}-hint`} className="text-xs text-muted-foreground">
          {t('pages.acts.scanHint')}
        </p>
      </div>
    </ActionDialog>
  );
}
