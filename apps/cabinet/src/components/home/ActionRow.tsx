import { Link } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { Clock } from 'lucide-react';

import type { HomeAction } from '@/api/portal';
import { Button } from '@/components/ui/button';
import { formatDate, formatMoney, formatQuantity } from '@/lib/format';
import { ACTION_ICONS, actionPath, daysLeft } from '@/lib/home';
import { cn } from '@/lib/utils';

/** Срок действия: «до 28.11 · 3 дня»; три дня и меньше — цветом предупреждения, просрочка — цветом ошибки. Нет срока — нет и строки. */
function Due({ date, now }: { date: string; now: number }) {
  const { t } = useTranslation();
  const days = daysLeft(date, now);
  const left =
    days == null
      ? null
      : days < 0
        ? t('home.overdue', { count: -days })
        : days === 0
          ? t('home.dueToday')
          : t('home.dueDays', { count: days });
  const tone = days != null && days < 0 ? 'text-destructive font-medium' : days != null && days <= 3 ? 'text-warning font-medium' : 'text-muted-foreground';
  return (
    <span className={cn('inline-flex items-center gap-1.5 text-sm', tone)}>
      <Clock className="size-4 shrink-0" aria-hidden="true" />
      <span>
        {t('home.due', { date: formatDate(date) })}
        {left ? ` · ${left}` : ''}
      </span>
    </span>
  );
}

/**
 * Одно действие «Что от вас нужно» (CAB-HOME-1): что сделать словами, номер, что и сколько, срок и одна кнопка, которая ведёт
 * прямо к действию. Срок, сумма и количество — только из ответа сервера; нет данных — нет и места под них.
 */
export function ActionRow({ action, primary, now }: { action: HomeAction; primary: boolean; now: number }) {
  const { t } = useTranslation();
  const Icon = ACTION_ICONS[action.kind];
  const title =
    action.count != null
      ? t(`home.kind.${action.kind}`, { count: action.count })
      : t(`home.kind.${action.kind}`);
  // Сумма, число позиций и количество — отдельной строкой: они не обрезаются никогда; обрезается только тема
  const facts = [
    action.lines_count != null && action.lines_count > 1 ? t('home.lines', { count: action.lines_count }) : null,
    action.quantity ? formatQuantity(action.quantity, action.unit) : null,
    action.amount ? formatMoney(action.amount) : null,
  ].filter(Boolean);
  const label = t(`home.button.${action.kind}`);
  return (
    <li className="@container rounded-lg border bg-card">
      {/* the button stands beside the text only where the card is wide enough for both */}
      <div className="grid grid-cols-[2.5rem_minmax(0,1fr)] items-center gap-x-4 gap-y-3 p-4 @lg:grid-cols-[2.5rem_minmax(0,1fr)_auto] sm:px-5">
      <span className="hidden size-10 items-center justify-center rounded-lg bg-accent text-primary sm:flex" aria-hidden="true">
        <Icon className="size-5" />
      </span>
      <div className="col-span-2 flex min-w-0 flex-col gap-0.5 sm:col-span-1 sm:col-start-2">
        <p className="text-base font-semibold text-foreground">
          {title}
          {action.number ? <span className="ml-2 font-mono text-sm font-medium whitespace-nowrap text-muted-foreground">{action.number}</span> : null}
        </p>
        {action.subject ? (
          <p className="line-clamp-3 text-sm text-muted-foreground wrap-break-word sm:line-clamp-2">{action.subject}</p>
        ) : null}
        {facts.length > 0 ? <p className="text-sm text-muted-foreground">{facts.join(' · ')}</p> : null}
        {action.due_date ? <Due date={action.due_date} now={now} /> : null}
      </div>
      <Button
        asChild
        variant={primary ? 'default' : 'outline'}
        className="col-span-2 w-full @sm:col-span-1 @sm:col-start-2 @sm:w-44 @lg:col-start-3 @lg:row-start-1"
      >
        <Link to={actionPath(action)} aria-label={`${label}: ${title}${action.number ? ` ${action.number}` : ''}`}>
          {label}
        </Link>
      </Button>
      </div>
    </li>
  );
}
