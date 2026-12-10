import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';

import { useAppName } from '@/i18n/operator';

import { LanguageSwitcher } from '@/components/LanguageSwitcher';
import { BrandMark } from '@/components/shell/BrandMark';
import { Link } from 'react-router-dom';

import { useLegalPolicy } from '@/api/queries';
import { usePageTitle } from '@/hooks/usePageTitle';

/** Статичная иллюстрация на вымышленных данных, без цифр и имён: что лежит в кабинете. */
function AuthAside() {
  const { t } = useTranslation();
  const rows = [
    { label: t('auth.aside.quote'), status: t('auth.aside.quoteStatus') },
    { label: t('auth.aside.invoice'), status: t('auth.aside.invoiceStatus') },
  ];
  return (
    <aside className="hidden flex-1 basis-[520px] flex-col justify-center gap-6 border-l border-border bg-secondary p-12 lg:flex">
      <p className="max-w-md text-2xl leading-snug font-semibold">{t('auth.aside.title')}</p>
      <div
        className="max-w-md rounded-lg border border-border bg-background p-4"
        aria-hidden="true"
      >
        <p className="mb-3 text-xs font-semibold tracking-wide text-muted-foreground uppercase">{t('auth.aside.caption')}</p>
        <ul className="flex flex-col gap-2">
          {rows.map((row) => (
            <li key={row.label} className="flex items-center justify-between gap-3 rounded-md border border-border px-3 py-2 text-sm">
              <span className="flex items-center gap-2 font-medium">
                {row.label}
                <span className="h-2 w-16 rounded-full bg-border" />
              </span>
              <span className="text-muted-foreground">{row.status}</span>
            </li>
          ))}
        </ul>
      </div>
    </aside>
  );
}

/**
 * Каркас публичных экранов веба (вход, «письмо отправлено», «Я новый клиент»): марка и название оператора, язык,
 * карточка и строка против фишинга (ДВ-3: мы не просим пароль и код).
 */
export function AuthLayout({
  title,
  children,
  aside = false,
}: {
  title: string;
  children: ReactNode;
  /** Экраны входа: справа спокойная панель (на узком экране скрыта — форма первая). */
  aside?: boolean;
}) {
  const { t } = useTranslation();
  const appName = useAppName();
  usePageTitle(title);
  // ДВ-5: ссылка на действующую политику — пока она не опубликована, ссылки нет
  const policy = useLegalPolicy().data?.policy;
  return (
    <div className="flex min-h-dvh bg-muted text-foreground">
      <div className="flex min-w-0 flex-1 basis-[520px] flex-col">
      <header className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
        <div className="flex items-center gap-3">
          <BrandMark />
          <div>
            <p className="text-sm font-semibold">{appName}</p>
            <p className="text-xs text-muted-foreground">{t('app.tagline')}</p>
          </div>
        </div>
        <LanguageSwitcher />
      </header>
      <main id="main" className="flex flex-1 items-start justify-center px-4 pt-4 pb-10 md:items-center">
        <div className={aside ? 'flex w-full max-w-sm flex-col gap-4' : 'flex w-full max-w-md flex-col gap-4'}>
          {children}
          <p className="rounded-md bg-background px-3 py-2 text-xs text-muted-foreground">{t('auth.antiPhishing')}</p>
          {policy ? (
            <p className="text-center text-xs text-muted-foreground">
              <Link to="/privacy" className="underline underline-offset-4 hover:text-foreground">
                {t('legal.policyLink')}
              </Link>
            </p>
          ) : null}
        </div>
      </main>
      </div>
      {aside ? <AuthAside /> : null}
    </div>
  );
}
