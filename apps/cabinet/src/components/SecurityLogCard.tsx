import { useTranslation } from 'react-i18next';
import { Shield } from 'lucide-react';

import { useCompanySecurityLog, useEndSecurityEventSession } from '@/api/queries';
import { ListSkeleton } from '@/components/QueryStates';
import { ToneBadge } from '@/components/StatusBadge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { formatDateTime } from '@/lib/format';
import { toast } from '@/lib/toast';
import { useMe } from '@/session/useMe';

/**
 * The company security journal with ending a sign-in from a new device. It stands on «Company» for those who have that
 * section and in «Profile» → «Security» for those who do not; who sees what is decided by ERP: the administrator gets the
 * whole journal, a primary contact without those rights gets the new-device sign-ins only, and the card is named so.
 */
interface SecurityLogCardProps {
  /** Card title for the administrator; «Company security log» by default. */
  heading?: string;
  about?: string;
  className?: string;
}

export function SecurityLogCard({ heading, about, className }: SecurityLogCardProps) {
  const { t } = useTranslation();
  const securityLog = useCompanySecurityLog();
  const endSession = useEndSecurityEventSession();
  const full = useMe().data?.contact.is_admin === true;
  const title = full ? (heading ?? t('pages.company.securityLog.title')) : t('pages.company.securityLog.signInsTitle');

  return (
    <Card id="security" className={className}>
      <CardHeader>
        <CardTitle>
          <h2 className="flex items-center gap-2 text-base">
            <Shield className="size-4 text-primary" aria-hidden="true" />
            {title}
          </h2>
        </CardTitle>
        <CardDescription>
          {full
            ? (about ?? t('pages.company.securityLog.description'))
            : t('pages.company.securityLog.signInsDescription')}
        </CardDescription>
      </CardHeader>
      <CardContent>
        {securityLog.isPending ? (
          <ListSkeleton />
        ) : securityLog.isError ? (
          <p className="text-sm text-destructive">
            {t(full ? 'pages.company.securityLog.error' : 'pages.company.securityLog.signInsError')}
          </p>
        ) : !securityLog.data?.items?.length ? (
          <p className="text-sm text-muted-foreground">
            {t(full ? 'pages.company.securityLog.empty' : 'pages.company.securityLog.signInsEmpty')}
          </p>
        ) : (
          <ul
            className="flex flex-col divide-y divide-border text-sm"
            aria-label={full ? t('pages.company.securityLog.title') : title}
          >
            {securityLog.data.items.map((event) => (
              <li key={event.id} className="flex flex-col gap-1 py-3 first:pt-0 last:pb-0">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <ToneBadge
                      tone={
                        event.event_type === 'login'
                          ? 'info'
                          : 'neutral'
                      }
                      className="text-xs"
                    >
                      {t(`pages.company.securityLog.events.${event.event_type}`)}
                    </ToneBadge>
                    <span className="font-medium text-foreground">{event.actor_name}</span>
                    {event.target_name && (
                      <span className="text-xs text-muted-foreground">→ {event.target_name}</span>
                    )}
                  </div>
                  <time className="text-xs text-muted-foreground" dateTime={event.created_at}>
                    {formatDateTime(event.created_at)}
                  </time>
                </div>
                {event.details && <p className="text-xs text-muted-foreground">{event.details}</p>}
                {(event.ip_address || event.user_agent) && (
                  <p className="text-xs text-muted-foreground">
                    {[event.ip_address, event.user_agent].filter(Boolean).join(' · ')}
                  </p>
                )}
                {event.can_end_session ? (
                  <div className="flex flex-wrap items-center gap-2 pt-1">
                    <span className="text-xs text-muted-foreground">{t('pages.company.securityLog.notUs')}</span>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={endSession.isPending}
                      onClick={() =>
                        endSession.mutate(event.id, {
                          onSuccess: () => toast.success(t('pages.company.securityLog.ended')),
                          onError: () => toast.error(t('pages.company.securityLog.endFailed')),
                        })
                      }
                    >
                      {t('pages.company.securityLog.endSession')}
                    </Button>
                  </div>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
