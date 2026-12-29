import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Download, Loader2, Mail } from 'lucide-react';

import { apiErrorKey } from '@/api/errors';
import { isPortalApiError } from '@/api/portal';
import type { LetterDirection, PortalLetter } from '@/api/portal';
import { useLetters } from '@/api/queries';
import { DealLink } from '@/components/Details';
import { EmptyState, NoMatchState } from '@/components/EmptyState';
import { ListToolbar } from '@/components/list/ListToolbar';
import { PageHeader } from '@/components/PageHeader';
import { ErrorState, ListSkeleton } from '@/components/QueryStates';
import { ResponsiveList } from '@/components/ResponsiveList';
import { ToneBadge } from '@/components/StatusBadge';
import { Button } from '@/components/ui/button';
import { downloadLetter } from '@/lib/download';
import { formatDate } from '@/lib/format';
import type { StatusTone } from '@/lib/status';

/**
 * «Письма» (ЛИД-8, ADR-0026): официальная переписка компании с нами — наши исходящие (ИСХ) с файлом и квитанции о
 * регистрации её писем (ВХ) с номером, датой и ответом. Только своя компания; фильтр — направление, поиск — номер и тема.
 */

const DIRECTIONS: (LetterDirection | undefined)[] = [undefined, 'out', 'in'];

const STATE_TONE: Record<PortalLetter['state'], StatusTone> = {
  registered: 'info',
  answered: 'success',
  sent: 'neutral',
};

/** Почему файл письма не скачался: 404 — у письма нет файла (и не будет), 503 — хранилище писем недоступно или PDF ещё строится, 409 — PDF построить не удалось; остальное — общий текст. */
function fileErrorKey(error: unknown): string {
  if (isPortalApiError(error, 404)) return 'pages.letters.fileUnavailable';
  if (isPortalApiError(error, 503) && error.code === 'LETTER_FILE_UNAVAILABLE') return 'pages.letters.fileRetryLater';
  if (isPortalApiError(error, 409) && error.code === 'LETTER_FILE_FAILED') return 'pages.letters.fileFailed';
  return apiErrorKey(error);
}

function LetterFileButton({ letter }: { letter: PortalLetter }) {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const queryClient = useQueryClient();
  const [reason, setReason] = useState<string | null>(null);
  const download = async () => {
    setBusy(true);
    setReason(null);
    try {
      await downloadLetter(letter.id, `${letter.number.replace('/', '-')}.pdf`);
    } catch (error) {
      setReason(t(fileErrorKey(error)));
      // Файла нет — список узнаёт это от API (`has_file`), и кнопка пропадает, остаётся причина.
      if (isPortalApiError(error, 404)) void queryClient.invalidateQueries({ queryKey: ['letters'] });
    } finally {
      setBusy(false);
    }
  };
  return (
    <span className="flex flex-col items-start gap-1 md:items-end">
      <Button
        type="button"
        size="sm"
        variant="outline"
        disabled={busy}
        onClick={() => void download()}
        aria-label={t('documents.downloadNamed', { name: letter.number })}
      >
        {busy ? <Loader2 className="motion-safe:animate-spin" aria-hidden="true" /> : <Download aria-hidden="true" />}
        {t('documents.download')}
      </Button>
      {reason ? (
        <span role="alert" className="max-w-56 whitespace-normal text-xs text-destructive">
          {reason}
        </span>
      ) : null}
    </span>
  );
}

export function LettersPage() {
  const { t } = useTranslation();
  const [direction, setDirection] = useState<LetterDirection | undefined>(undefined);
  const [query, setQuery] = useState('');
  const q = query.trim();
  const letters = useLetters({ direction, q: q || undefined });

  return (
    <>
      <PageHeader title={t('pages.letters.title')} icon={Mail} />
      <ListToolbar
        filterLabel={t('pages.letters.filter')}
        options={DIRECTIONS.map((option) => ({
          value: option ?? '',
          label: option ? t(`pages.letters.direction.${option}`) : t('common.all'),
        }))}
        value={direction ?? ''}
        onChange={(next) => setDirection((next || undefined) as typeof direction)}
        search={{ value: query, onChange: setQuery, placeholder: t('pages.letters.searchPlaceholder'), label: t('pages.letters.searchLabel') }}
      />
      {letters.isPending ? (
        <ListSkeleton />
      ) : letters.isError ? (
        <ErrorState error={letters.error} onRetry={() => void letters.refetch()} />
      ) : letters.data.length === 0 ? (
        q || direction ? (
          <NoMatchState
            title={t('pages.letters.noMatchTitle')}
            text={t('pages.letters.noMatchText')}
            resetLabel={t('common.reset')}
            onReset={() => {
              setQuery('');
              setDirection(undefined);
            }}
          />
        ) : (
          <EmptyState icon={Mail} title={t('pages.letters.emptyTitle')} text={t('pages.letters.emptyText')} />
        )
      ) : (
        <ResponsiveList<PortalLetter>
          label={t('pages.letters.title')}
          rows={letters.data}
          getRowId={(row) => row.id}
          title={{
            header: t('pages.letters.columns.letter'),
            cell: (row) => (
              <span className="flex flex-col">
                <span className="font-medium">{row.subject}</span>
                <span className="font-mono text-xs text-muted-foreground" translate="no">
                  {row.number}
                </span>
              </span>
            ),
          }}
          columns={[
            {
              id: 'direction',
              header: t('pages.letters.columns.direction'),
              cell: (row) => t(`pages.letters.direction.${row.direction}`),
            },
            {
              id: 'date',
              header: t('pages.letters.columns.date'),
              cell: (row) => formatDate(row.date),
            },
            {
              id: 'state',
              header: t('pages.letters.columns.state'),
              cell: (row) => (
                <span className="flex flex-col gap-1">
                  <ToneBadge tone={STATE_TONE[row.state]}>{t(`pages.letters.state.${row.state}`)}</ToneBadge>
                  {row.reply_number ? (
                    <span className="text-xs text-muted-foreground">
                      {t(row.direction === 'in' ? 'pages.letters.answeredBy' : 'pages.letters.replyTo', {
                        number: row.reply_number,
                      })}
                    </span>
                  ) : null}
                </span>
              ),
            },
            {
              id: 'deal',
              header: t('pages.letters.columns.deal'),
              cell: (row) => <DealLink deal={row.deal} />,
            },
          ]}
          actions={{
            header: t('common.actions'),
            cell: (row) => {
              if (row.has_file) return <LetterFileButton letter={row} />;
              return row.direction === 'out' ? (
                <span className="text-xs text-muted-foreground">{t('pages.letters.fileUnavailable')}</span>
              ) : null;
            },
          }}
        />
      )}
    </>
  );
}
