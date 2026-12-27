import { useEffect, useId, useState, type FormEvent } from 'react';
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { useMutation } from '@tanstack/react-query';
import { Eye, Send, Sparkles, UserCheck } from 'lucide-react';

import { loginLetterErrorText } from '@/api/errors';
import { requestMagicLink } from '@/api/portal';
import { useBotLink, isPortalMock } from '@/app/links';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { clearLegalDecline, peekLegalDecline } from '@/session/legalDecline';
import { rememberLoginEmail } from '@/session/loginEmail';
import { useMe } from '@/session/useMe';
import { AuthLayout } from './AuthLayout';

/**
 * Вход с веба (ARCHITECTURE §17): одна форма — почта и код (magic-link на e-mail) или Telegram через бота; тому, у кого
 * доступа нет, внизу две ссылки на запрос (клиентам, партнёрам; M2-CAB-03). Регистрации нет. Макет «Путь лида в Кабинете».
 */
export function LoginPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const emailId = useId();
  const errorId = useId();
  const telegramHintId = useId();
  const state = useLocation().state as { email?: string; from?: string } | null;
  const [email, setEmail] = useState(state?.email ?? '');
  // Пришёл по адресу коммерческого предложения без сессии — сказать, чем его открыть
  const fromQuote = state?.from?.startsWith('/quotes/') ?? false;
  const me = useMe().data;
  const telegramLink = useBotLink();
  // Введённая почта уходит в форму заявки, как с экрана «Проверьте почту».
  const emailQuery = email.trim() ? `?email=${encodeURIComponent(email.trim())}` : '';
  // ДВ-5: пришёл после отказа принять оферту и политику — один раз объясняем, почему вышли
  const [declined] = useState(peekLegalDecline);
  useEffect(() => {
    clearLegalDecline();
  }, []);

  const magicLink = useMutation({
    mutationFn: (address: string) => requestMagicLink(address),
    // Ответ один для любого адреса (FX-3): экран не знает, зарегистрирован ли адрес.
    onSuccess: (_data, address) => {
      rememberLoginEmail(address);
      navigate('/login/sent', { state: { email: address, sentAt: Date.now() } });
    },
  });

  if (me) return <Navigate to="/" replace />;

  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    magicLink.mutate(email.trim());
  };

  return (
    <AuthLayout title={t('auth.login.title')} aside>
      {declined ? (
        <Alert>
          <AlertDescription>{t('legal.declined.loginNotice')}</AlertDescription>
        </Alert>
      ) : null}
      {fromQuote ? (
        <Alert>
          <AlertDescription>{t('auth.login.quoteNotice')}</AlertDescription>
        </Alert>
      ) : null}
      <div className="flex flex-col gap-4">
        <div className="flex flex-col gap-2">
          <h1 className="text-3xl leading-tight font-bold">{t('auth.login.title')}</h1>
          <p className="text-base text-muted-foreground">{t('auth.login.subtitle')}</p>
        </div>
        <form className="flex flex-col gap-4" onSubmit={onSubmit}>
          <div className="flex flex-col gap-2">
            <Label htmlFor={emailId}>{t('auth.login.email')}</Label>
            <Input
              id={emailId}
              type="email"
              inputMode="email"
              autoComplete="email"
              required
              placeholder={t('auth.login.emailPlaceholder')}
              className="h-11"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              aria-invalid={magicLink.isError || undefined}
              aria-describedby={magicLink.isError ? errorId : undefined}
            />
          </div>
          {magicLink.isError ? (
            <Alert variant="destructive" id={errorId}>
              <AlertDescription>{loginLetterErrorText(magicLink.error, t)}</AlertDescription>
            </Alert>
          ) : null}
          <Button type="submit" className="h-11 w-full" disabled={magicLink.isPending}>
            {magicLink.isPending ? t('auth.login.sending') : t('auth.login.submit')}
          </Button>
        </form>
        <Link
          to="/login/code"
          state={{ email: email.trim() }}
          className="text-center text-sm font-medium text-primary underline-offset-4 hover:underline"
        >
          {t('auth.login.haveCode')}
        </Link>
        {telegramLink ? (
          <>
            <p className="text-center text-xs text-muted-foreground">{t('auth.login.or')}</p>
            <Button asChild variant="outline" className="h-11 w-full">
              <a href={telegramLink} target="_blank" rel="noopener noreferrer" aria-describedby={telegramHintId}>
                <Send aria-hidden="true" />
                {t('auth.login.telegram')}
              </a>
            </Button>
            <p id={telegramHintId} className="text-center text-xs text-muted-foreground">
              {t('auth.login.telegramHint')}
            </p>
          </>
        ) : null}
        <p className="text-center text-sm text-muted-foreground">
          {t('auth.login.noAccess')}{' '}
          <Link to={`/new-client${emailQuery}`} className="font-medium text-primary underline-offset-4 hover:underline">
            {t('auth.login.forClients')}
          </Link>
          {' · '}
          <Link to={`/become-partner${emailQuery}`} className="font-medium text-primary underline-offset-4 hover:underline">
            {t('auth.login.forPartners')}
          </Link>
        </p>
      </div>
      {isPortalMock() ? (
        // Демо-вход только в dev с моком (VITE_PORTAL_MOCK=1): под своим заголовком после основных путей, чтобы его
        // кнопки «Войти как…» не путались с «Войти» по magic-link (CAB-FIX-2, K1).
        <Card className="border-primary/20 bg-accent/40">
          <CardHeader>
            <div className="flex items-center gap-2">
              <Sparkles className="size-5 shrink-0 text-primary" aria-hidden="true" />
              <CardTitle>
                <h2 className="text-base font-semibold text-primary">{t('auth.login.demoTitle')}</h2>
              </CardTitle>
            </div>
            <CardDescription>{t('auth.login.demoHint')}</CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-2.5">
            <Button
              type="button"
              className="h-auto min-h-9 w-full justify-start py-2 text-left whitespace-normal hover:bg-primary-hover"
              onClick={() => {
                sessionStorage.setItem(
                  'cabinet.mock.session',
                  JSON.stringify({ role: 'actor', auth_method: 'magic_link', dataset: 'demo' }),
                );
                window.location.href = '/';
              }}
            >
              <UserCheck className="size-4 shrink-0" aria-hidden="true" />
              {t('auth.login.demoActor')}
            </Button>
            <Button
              type="button"
              variant="outline"
              className="h-auto min-h-9 w-full justify-start bg-background py-2 text-left whitespace-normal text-foreground hover:bg-muted"
              onClick={() => {
                sessionStorage.setItem(
                  'cabinet.mock.session',
                  JSON.stringify({ role: 'viewer', auth_method: 'magic_link', dataset: 'demo' }),
                );
                window.location.href = '/';
              }}
            >
              <Eye className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
              {t('auth.login.demoViewer')}
            </Button>
          </CardContent>
        </Card>
      ) : null}
    </AuthLayout>
  );
}
