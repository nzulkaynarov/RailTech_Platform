import { Link } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { CheckCircle2, ChevronRight, Eye, MessageSquare, Plus } from 'lucide-react';

import type { Home, HomeWork } from '@/api/portal';
import { useHome } from '@/api/queries';
import { ActionRow } from '@/components/home/ActionRow';
import { OnboardingChecklist } from '@/components/onboarding/OnboardingChecklist';
import { CompactList } from '@/components/list/CompactList';
import { PageHeader } from '@/components/PageHeader';
import { ErrorState } from '@/components/QueryStates';
import { ToneBadge } from '@/components/StatusBadge';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { useNow } from '@/hooks/useNow';
import { formatDate } from '@/lib/format';
import { workPath } from '@/lib/home';
import { CanAct, NoRightText } from '@/session/CanAct';
import { useCanAct, useHasModule } from '@/session/useMe';

/**
 * Главная кабинета «Что от вас нужно» (CAB-HOME-1, доски 72/73/75): первый экран контрагента — что ждёт его решения, что у нас
 * в работе и кто отвечает. Клиент и партнёр — одна страница: состав задаёт ответ сервера по модулям сессии. Все данные — из
 * `GET /home`; срока, суммы и количества, которых сервер не прислал, на экране нет.
 */
export function HomePage() {
  const { t } = useTranslation();
  const home = useHome();
  const now = useNow();
  const hasRequests = useHasModule('catalog_requests');
  const total = home.data?.actions.length ?? 0;

  return (
    <>
      <PageHeader
        title={t('home.title')}
        badge={total > 0 ? <ToneBadge tone="warning">{total}</ToneBadge> : null}
        actions={
          hasRequests ? (
            <CanAct>
              <Button asChild variant="outline">
                <Link to="/requests/new">
                  <Plus aria-hidden="true" />
                  {t('home.newRequest')}
                </Link>
              </Button>
            </CanAct>
          ) : null
        }
      />
      {home.isPending ? (
        <HomeSkeleton />
      ) : home.isError ? (
        <ErrorState error={home.error} onRetry={() => void home.refetch()} />
      ) : (
        <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
          <div className="flex min-w-0 flex-col gap-6">
            <Actions data={home.data} now={now} hasRequests={hasRequests} />
            <InProgress items={home.data.in_progress} />
          </div>
          <div className="flex min-w-0 flex-col gap-4">
            <ContactCard contact={home.data.contact} unread={home.data.unread} />
            <OnboardingChecklist />
          </div>
        </div>
      )}
    </>
  );
}

/** Сколько действий видно сразу; остальные — по «Показать все», чтобы «В работе у нас» не уезжало за экран. */
const ACTIONS_LIMIT = 6;

function Actions({ data, now, hasRequests }: { data: Home; now: number; hasRequests: boolean }) {
  const { t } = useTranslation();
  if (data.actions.length > 0) {
    return (
      // «Show all» belongs to this list: it sits next to it, not between two blocks of the page
      <div className="flex flex-col gap-2">
        <CompactList
          label={t('home.actionsLabel')}
          limit={ACTIONS_LIMIT}
          className="gap-3"
          items={data.actions.map((action, index) => (
            <ActionRow key={`${action.kind}-${action.id ?? 'all'}`} action={action} primary={index === 0} now={now} />
          ))}
        />
      </div>
    );
  }
  if (!data.can_act) {
    return (
      <section className="flex flex-col items-start gap-2 rounded-lg border border-dashed bg-card/60 p-5">
        <Eye className="size-5 text-muted-foreground" aria-hidden="true" />
        <h2 className="text-base font-semibold">{t('home.viewer.title')}</h2>
        <NoRightText className="text-sm text-muted-foreground" />
      </section>
    );
  }
  return (
    <section className="flex flex-col items-center gap-3 rounded-lg border border-dashed bg-card/60 px-4 py-8 text-center">
      <span className="flex size-10 items-center justify-center rounded-full bg-success/10 text-success" aria-hidden="true">
        <CheckCircle2 className="size-5" />
      </span>
      <h2 className="text-base font-semibold">{t('home.empty.title')}</h2>
      <div className="flex flex-wrap justify-center gap-2">
        {hasRequests ? (
          <CanAct>
            <Button asChild variant="outline">
              <Link to="/requests/new">
                <Plus aria-hidden="true" />
                {t('home.newRequest')}
              </Link>
            </Button>
          </CanAct>
        ) : null}
        <WriteButton label={t('home.writeUs')} unread={data.unread} />
      </div>
    </section>
  );
}

/**
 * «Написать» — только тому, кто может писать менеджеру. Без права кнопки нет: вместо неё то же объяснение и тот же
 * компонент, что на странице сообщений («Написать менеджеру могут: …»), без тупика.
 */
function WriteButton({ label, unread }: { label: string; unread: number }) {
  const hasMessages = useHasModule('messages');
  const canAct = useCanAct();
  if (!hasMessages) return null;
  if (!canAct) return <NoRightText className="text-sm text-muted-foreground" holdersKey="noRight.messages" />;
  return (
    <Button asChild variant="outline">
      <Link to="/messages">
        <MessageSquare aria-hidden="true" />
        {label}
        {unread > 0 ? <ToneBadge tone="warning">{unread}</ToneBadge> : null}
      </Link>
    </Button>
  );
}

function InProgress({ items }: { items: HomeWork[] }) {
  const { t } = useTranslation();
  if (items.length === 0) return null;
  return (
    <section aria-labelledby="home-work" className="@container rounded-lg border bg-card p-4 sm:p-5">
      <h2 id="home-work" className="text-base font-semibold">
        {t('home.inProgress.title')}
      </h2>
      {/* the columns are one grid for all rows: number and status take what their text needs, the subject — the rest */}
      <ul className="mt-2 grid grid-cols-[minmax(0,1fr)_auto] divide-y @xl:grid-cols-[max-content_minmax(0,1fr)_fit-content(12rem)_auto]">
        {items.map((item) => (
          <li
            key={`${item.kind}-${item.id}`}
            className="relative col-span-full grid grid-cols-subgrid items-center gap-x-4 py-3 hover:bg-accent/30"
          >
            <div className="grid min-w-0 gap-y-0.5 @xl:contents">
              <span className="font-mono text-sm whitespace-nowrap text-muted-foreground">{item.number}</span>
              <span className="line-clamp-3 min-w-0 text-sm font-medium wrap-break-word">
                <Link
                  to={workPath(item)}
                  className="rounded-sm outline-none after:absolute after:inset-0 hover:underline focus-visible:after:ring-2 focus-visible:after:ring-ring"
                >
                  {item.subject ?? item.number}
                </Link>
              </span>
              <span className="text-sm text-muted-foreground">
                {t(`home.inProgress.step.${item.step}`)}
                {item.next_date ? ` · ${t('home.due', { date: formatDate(item.next_date) })}` : ''}
              </span>
            </div>
            <ChevronRight className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
          </li>
        ))}
      </ul>
    </section>
  );
}

function ContactCard({ contact, unread }: { contact: Home['contact']; unread: number }) {
  const { t } = useTranslation();
  const initials = contact?.name
    .split(/\s+/)
    .map((part) => part[0])
    .slice(0, 2)
    .join('')
    .toUpperCase();
  return (
    <section aria-labelledby="home-contact" className="flex flex-col gap-3 rounded-lg border bg-card p-4 sm:p-5">
      <h2 id="home-contact" className="text-base font-semibold">
        {t('home.contact.title')}
      </h2>
      <div className="flex items-center gap-3">
        {contact ? (
          <>
            <span className="flex size-10 shrink-0 items-center justify-center rounded-full bg-accent text-sm font-semibold text-primary" aria-hidden="true">
              {initials}
            </span>
            <div className="flex min-w-0 flex-col">
              <p className="text-sm font-medium break-words">{contact.name}</p>
              {contact.phone ? (
                <a
                  href={`tel:${contact.phone.replace(/[^\d+]/g, '')}`}
                  className="w-fit rounded-sm text-sm text-muted-foreground underline-offset-4 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring"
                >
                  {contact.phone}
                </a>
              ) : null}
            </div>
          </>
        ) : (
          <p className="text-sm text-muted-foreground">{t('home.contact.none')}</p>
        )}
      </div>
      <WriteButton label={t('home.contact.write')} unread={unread} />
    </section>
  );
}

function HomeSkeleton() {
  const { t } = useTranslation();
  return (
    <div role="status" aria-busy="true" className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]" data-testid="home-loading">
      <span className="sr-only">{t('common.loading')}</span>
      <div className="flex flex-col gap-3">
        {[0, 1, 2].map((index) => (
          <Skeleton key={index} className="h-24 rounded-lg" />
        ))}
      </div>
      <Skeleton className="h-36 rounded-lg" />
    </div>
  );
}
