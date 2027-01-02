import { useTranslation } from 'react-i18next';

import { Badge } from '@/components/ui/badge';
import type { ClientRequest, Contract, QuoteListItem } from '@/api/portal';
import { quoteExpired } from '@/lib/quotes';
import { cn } from '@/lib/utils';
import { contractAwaitsClient, statusLabelKey, statusTone, type StatusCode, type StatusEntity, type StatusTone } from '@/lib/status';

/**
 * Тон → семантические токены темы кабинета (`packages/ui-tokens`, shadcnThemes.cabinet): текст статуса на его 10 %
 * заливке — пары «text-X на bg-X/10» поверх холста и рамки проверяет `contrast.test.mjs` (≥ 4.5:1, светлая и тёмная).
 */
const TONE_CLASS: Record<StatusTone, string> = {
  success: 'border-success/30 bg-success/10 text-success',
  warning: 'border-warning/30 bg-warning/10 text-warning',
  danger: 'border-destructive/30 bg-destructive/10 text-destructive',
  info: 'border-info/30 bg-info/10 text-info',
  neutral: 'border-border bg-muted text-muted-foreground',
};

export function ToneBadge({ tone, children, className, nowrap }: { tone: StatusTone; children: React.ReactNode; className?: string; nowrap?: boolean }) {
  return (
    <Badge variant="outline" className={cn('rounded-full px-2.5 py-0.5 text-xs font-medium', nowrap ? 'whitespace-nowrap' : 'whitespace-normal', TONE_CLASS[tone], className)}>
      {children}
    </Badge>
  );
}

/** Бейдж статуса сущности контракта: подпись из `status.<entity>.<code>`, тон из `lib/status`. */
export function StatusBadge<E extends StatusEntity>({ entity, code, nowrap }: { entity: E; code: StatusCode<E>; nowrap?: boolean }) {
  const { t } = useTranslation();
  return (
    <ToneBadge tone={statusTone(entity, code)} nowrap={nowrap}>
      {t(statusLabelKey(entity, code))}
    </ToneBadge>
  );
}

/** Статус карточки партнёра; у отложенной сотрудником — настоящее название статуса из справочника. */
export function PartnerStatusBadge({ product }: { product: { status: StatusCode<'partner'>; status_name?: string | null } }) {
  const { t } = useTranslation();
  return (
    <ToneBadge tone={statusTone('partner', product.status)}>{product.status_name || t(statusLabelKey('partner', product.status))}</ToneBadge>
  );
}

/** Contract status: while the client's remarks wait for our answer it does not say «awaits your agreement». */
export function ContractStatusBadge({ contract, nowrap }: { contract: Pick<Contract, 'status' | 'awaits_client_acceptance'>; nowrap?: boolean }) {
  const { t } = useTranslation();
  // The server's fact (`contract_awaits_client_acceptance`): with the client by status, yet our move.
  if (contractAwaitsClient(contract.status) && contract.awaits_client_acceptance === false) {
    return (
      <ToneBadge tone="info" nowrap={nowrap}>
        {t('pages.contracts.remarks.badge')}
      </ToneBadge>
    );
  }
  return <StatusBadge entity="contract" code={contract.status} nowrap={nowrap} />;
}

/**
 * Статус КП в любом списке (КП, запрос, проект): «ждёт решения» с прошедшим сроком `valid_until` — «Срок истёк»
 * (ERP переводит в `expired` не сразу, а принять такое КП уже нельзя).
 */
export function QuoteStatusBadge({ quote, now }: { quote: Pick<QuoteListItem, 'status' | 'valid_until'>; now: number }) {
  return <StatusBadge entity="quote" code={quoteExpired(quote, now) ? 'expired' : quote.status} />;
}

/**
 * Статус запроса: для закрытых запросов (closed) отображает честный исход won/cancelled (B-CABFIX-2).
 */
export function RequestStatusBadge({ request }: { request: Pick<ClientRequest, 'status' | 'outcome'> }) {
  const { t } = useTranslation();
  if (request.status === 'closed' && request.outcome) {
    const tone = request.outcome === 'won' ? 'success' : 'neutral';
    const key = request.outcome === 'won' ? 'status.request.outcome_won' : 'status.request.outcome_cancelled';
    return <ToneBadge tone={tone}>{t(key)}</ToneBadge>;
  }
  return <StatusBadge entity="request" code={request.status} />;
}
