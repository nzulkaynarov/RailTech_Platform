import { useId, useState, type FormEvent } from 'react';
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import { loginErrorText, loginLetterErrorText } from '@/api/errors';
import { exchangeLoginCode, requestMagicLink, type Me } from '@/api/portal';
import { isPortalMock } from '@/app/links';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { useNow } from '@/hooks/useNow';
import { forgetLoginEmail, rememberLoginEmail } from '@/session/loginEmail';
import { ME_QUERY_KEY, afterSignIn } from '@/session/session';
import { clock, isCodeComplete, secondsLeft } from './loginCode';
import { CodeInput } from './CodeInput';
import { AuthLayout } from './AuthLayout';

type SentState = { email?: string; sentAt?: number } | null;

/**
 * «Если адрес зарегистрирован, мы отправим письмо» (`/login/sent`) и «Вход по коду» (`/login/code`), B-MAIL-1. Письмо может идти несколько минут, а
 * ссылка — открыться на другом устройстве, поэтому в письме и код из 6 цифр: клиент вводит его здесь (как Slack, Notion,
 * Stripe), `autocomplete="one-time-code"` подставляет код с телефона. «Отправить ещё раз» — через 60 секунд после письма
 * (сервер всё равно держит лимит 5 писем в час на адрес). Ответ `POST /auth/magic-link` один для любого адреса (FX-3), поэтому текст не
 * утверждает, что адрес есть. Код из приглашения вводится на `/login/code` без нового письма.
 */
export function LoginSentPage({ mode = 'sent' }: { mode?: 'sent' | 'code' }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const state = useLocation().state as SentState;
  const noLetterId = useId();
  const emailId = useId();
  const codeErrorId = useId();
  const resendErrorId = useId();
  const [email, setEmail] = useState(state?.email ?? '');
  const [code, setCode] = useState('');
  const [sentAt, setSentAt] = useState<number | null>(mode === 'sent' ? (state?.sentAt ?? null) : null);
  const [resent, setResent] = useState(false);
  const [codeFocus, setCodeFocus] = useState(0);
  const now = useNow(1000);
  const wait = sentAt === null ? 0 : secondsLeft(sentAt, now);
  const emailQuery = email.trim() ? `?email=${encodeURIComponent(email.trim())}` : '';

  const signIn = useMutation({
    mutationFn: () => exchangeLoginCode(email.trim(), code),
    onSuccess: (me) => {
      queryClient.setQueryData<Me | null>(ME_QUERY_KEY, afterSignIn(me));
      forgetLoginEmail();
      navigate('/', { replace: true });
    },
    // Неверный код: ячейки пустые, фокус в первой — человек сразу набирает заново, текст ошибки остаётся.
    onError: () => {
      setCode('');
      setCodeFocus((n) => n + 1);
    },
  });
  const resend = useMutation({
    mutationFn: () => requestMagicLink(email.trim()),
    onSuccess: () => {
      rememberLoginEmail(email.trim());
      setSentAt(Date.now());
      setResent(true);
      setCode('');
      signIn.reset();
    },
  });

  // Пришли на экран отправки без адреса (перезагрузка, закладка) — это вход по коду с полем адреса.
  if (mode === 'sent' && !state?.email) return <Navigate to="/login/code" replace />;

  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (isCodeComplete(code)) signIn.mutate();
  };
  const title = mode === 'sent' ? t('auth.sent.title') : t('auth.code.title');

  return (
    <AuthLayout title={title} aside>
      <div className="flex flex-col gap-4">
        <div className="flex flex-col gap-2">
          <h1 className="text-3xl leading-tight font-bold">{title}</h1>
          <p className="text-base break-words text-muted-foreground">
            {mode === 'sent' ? t('auth.sent.text', { email: state?.email }) : t('auth.code.text')}
            {mode === 'sent' ? (
              <>
                {' '}
                <Link
                  to="/login"
                  state={{ email: state?.email }}
                  className="font-medium text-primary underline-offset-4 hover:underline"
                >
                  {t('auth.sent.back')}
                </Link>
              </>
            ) : null}
          </p>
        </div>
        <form className="flex flex-col gap-4" onSubmit={onSubmit} aria-label={t('auth.code.form')}>
          {mode === 'code' ? (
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
              />
            </div>
          ) : null}
          <CodeInput
            value={code}
            onChange={setCode}
            legend={t('auth.code.label')}
            invalid={signIn.isError}
            describedBy={signIn.isError ? codeErrorId : undefined}
            focusSignal={codeFocus}
          />
          {signIn.isError ? (
            <Alert variant="destructive" id={codeErrorId}>
              <AlertDescription>{loginErrorText(signIn.error, t)}</AlertDescription>
            </Alert>
          ) : null}
          <Button type="submit" className="h-11 w-full" disabled={signIn.isPending || !isCodeComplete(code)}>
            {signIn.isPending ? t('auth.code.signingIn') : t('auth.code.submit')}
          </Button>
        </form>

        <div className="flex flex-col gap-2 text-sm text-muted-foreground">
          <p>
            {wait > 0 ? (
              t('auth.sent.resendIn', { time: clock(wait) })
            ) : (
              <Button
                type="button"
                variant="link"
                className="h-auto p-0 text-sm"
                disabled={resend.isPending || !email.trim()}
                aria-describedby={resend.isError ? resendErrorId : undefined}
                onClick={() => resend.mutate()}
              >
                {t('auth.sent.resend')}
              </Button>
            )}
            {wait > 0 ? ' ' : <br />}
            {t('auth.sent.orLink')}
          </p>
          <p className="min-h-5 text-xs" role="status">
            {resent && !resend.isError ? t('auth.sent.resent') : ''}
          </p>
          {resend.isError ? (
            <Alert variant="destructive" id={resendErrorId}>
              <AlertDescription>{loginLetterErrorText(resend.error, t)}</AlertDescription>
            </Alert>
          ) : null}
        </div>

        {isPortalMock() ? (
          <Button asChild variant="secondary">
            <Link
              to={{ pathname: '/auth/magic', hash: '#token=demo-token-mock-link' }}
              onClick={() => {
                sessionStorage.setItem(
                  'cabinet.mock.session',
                  JSON.stringify({ role: 'actor', auth_method: 'magic_link', dataset: 'demo' }),
                );
              }}
            >
              {t('auth.sent.mockLink')}
            </Link>
          </Button>
        ) : null}

        <section className="flex flex-col gap-3 rounded-lg border border-border bg-background p-4" aria-labelledby={noLetterId}>
          <h2 id={noLetterId} className="text-base font-semibold">
            {t('auth.sent.noLetter')}
          </h2>
          <p className="text-sm text-muted-foreground">{t('auth.sent.noLetterText')}</p>
          <Button asChild variant="outline" className="h-auto min-h-9 whitespace-normal">
            <Link to={`/new-client${emailQuery}`}>{t('auth.sent.buyer')}</Link>
          </Button>
          <Button asChild variant="outline" className="h-auto min-h-9 whitespace-normal">
            <Link to={`/become-partner${emailQuery}`}>{t('auth.sent.supplier')}</Link>
          </Button>
        </section>
      </div>
    </AuthLayout>
  );
}
