import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import type { LucideIcon } from 'lucide-react';

import type { DealRef } from '@/api/portal';
import { cn } from '@/lib/utils';
import { dealLabelKey } from '@/lib/dealStage';
import { EMPTY_VALUE } from '@/lib/format';
import { useCanAct, useHasModule } from '@/session/useMe';

/** Пары «подпись — значение» карточки объекта; на телефоне — столбиком, от `sm` — в две колонки. */
export function DetailList({ items, className }: { items: Array<{ label: string; value: ReactNode } | null | false>; className?: string }) {
  return (
    <dl className={cn('grid gap-3 text-sm sm:grid-cols-2', className)}>
      {items.filter(Boolean).map((item) => {
        const { label, value } = item as { label: string; value: ReactNode };
        return (
          <div key={label} className="min-w-0">
            <dt className="text-muted-foreground">{label}</dt>
            <dd className="font-medium break-words">{value}</dd>
          </div>
        );
      })}
    </dl>
  );
}

/**
 * Ссылка на сделку — цель deep-link бота (`deal_<id>`), собирает всё по сделке. Клиент видит номер
 * (`deal.number`), а не внутренний id; название (`deal.title`) — по запросу, рядом с номером.
 * `stackTitle` — для строки-заголовка с переносом (`flex-wrap`): на телефоне название уходит на свою строку
 * без разделителя «·» (иначе точка висела в начале строки — D-7 FIX-51), от `sm` — «№ · название» в одну строку.
 */
export function DealLink({
  deal,
  showTitle = false,
  stackTitle = false,
  keepNumber = false,
  numberOnly = false,
}: {
  deal: DealRef | null | undefined;
  showTitle?: boolean;
  stackTitle?: boolean;
  /** Номер проекта не рвётся по дефису: в узкой ячейке переносится только слово перед ним. */
  keepNumber?: boolean;
  /** Узкая колонка таблицы: виден только номер одной строкой, полная подпись — имя ссылки и подсказка. */
  numberOnly?: boolean;
}) {
  const { t } = useTranslation();
  // Страница проекта собирает КП, договоры, счета и акты: без модуля `quotes` (партнёр) номер — просто текст
  const canOpen = useHasModule('quotes');
  if (!deal) return <>{EMPTY_VALUE}</>;
  const full = numberOnly ? t(dealLabelKey(deal.stage), { number: deal.number }) : undefined;
  const label = numberOnly ? (
    <span className="whitespace-nowrap">{deal.number}</span>
  ) : keepNumber ? (
    t(dealLabelKey(deal.stage), { number: '\u0001' })
      .split('\u0001')
      .flatMap((part, index) => (index === 0 ? [part] : [<span key="n" className="whitespace-nowrap">{deal.number}</span>, part]))
  ) : (
    t(dealLabelKey(deal.stage), { number: deal.number })
  );
  return (
    <>
      {canOpen ? (
        <Link
          to={`/deals/${deal.id}`}
          aria-label={full}
          title={full}
          className="relative z-10 rounded-sm text-primary underline underline-offset-4 outline-none hover:no-underline focus-visible:ring-2 focus-visible:ring-ring"
        >
          {label}
        </Link>
      ) : (
        <span title={full}>{label}</span>
      )}
      {showTitle && deal.title ? (
        stackTitle ? (
          <>
            {' '}
            <span aria-hidden="true" className="hidden font-normal text-muted-foreground sm:inline">
              ·
            </span>{' '}
            <span className="basis-full font-normal text-muted-foreground sm:basis-auto">{deal.title}</span>
          </>
        ) : (
          <span className="font-normal text-muted-foreground"> · {deal.title}</span>
        )
      ) : null}
    </>
  );
}

/** Плашка-сводка над списком («2 КП ждут вашего решения»). */
export function SummaryNote({ icon: Icon, children }: { icon: LucideIcon; children: ReactNode }) {
  // Оранжевый — «ждёт вашего решения»: наблюдатель решить не может, ему это сведение (Ш-35).
  const canAct = useCanAct();
  return (
    <p
      className={cn(
        'mb-4 flex items-start gap-2 rounded-lg border px-3 py-2 text-sm',
        canAct ? 'border-warning/30 bg-warning/10 text-warning' : 'bg-muted/40 text-muted-foreground',
      )}
    >
      <Icon className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <span>{children}</span>
    </p>
  );
}

/** Подпись секции внутри экрана (h2). */
export function SectionTitle({ children, actions }: { children: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
      <h2 className="text-base font-semibold">{children}</h2>
      {actions}
    </div>
  );
}
