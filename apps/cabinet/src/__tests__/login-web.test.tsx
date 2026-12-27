import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { axe } from 'vitest-axe';

import i18n from '@/i18n';
import indexHtml from '../../index.html?raw';
import { portalServer } from '@/mocks/server';
import { renderApp, signedIn } from '@/test/render';
import { captureBody, expectNoAxeViolations, requestLog } from '@/test/screens';

afterEach(() => {
  delete (window as unknown as { Telegram?: unknown }).Telegram;
  delete (window as unknown as { __cabinetMagicToken?: string }).__cabinetMagicToken;
});

describe('вход с веба', () => {
  it('без сессии кабинет ведёт на страницу входа одной формой', async () => {
    const { router } = renderApp('/quotes');

    expect(await screen.findByRole('heading', { level: 1, name: 'Вход в кабинет' })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/login');
    expect(screen.getByRole('button', { name: 'Получить код' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Клиентам' })).toHaveAttribute('href', '/new-client');
  });

  it('по адресу предложения без сессии страница входа говорит, чем его открыть — ru, uz, en', async () => {
    const notices = {
      ru: 'Чтобы открыть коммерческое предложение, войдите в кабинет или откройте личную ссылку из письма или сообщения. Нет ни того, ни другого — напишите вашему менеджеру.',
      uz: 'Tijorat taklifini oçiş uçun kabinetga kiring yoki xat yoxud xabardagi şaxsiy havolani oçing. Ikkalasi ham yöq bölsa, menejeringizga yozing.',
      en: 'To open the quote, sign in to your account or open the personal link from the email or message. If you have neither, write to your manager.',
    };
    const { router } = renderApp('/quotes/301');

    expect(await screen.findByText(notices.ru)).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/login');
    for (const language of ['uz', 'en'] as const) {
      await i18n.changeLanguage(language);
      expect(await screen.findByText(notices[language])).toBeInTheDocument();
    }
    await i18n.changeLanguage('ru');
  });

  it('обычный вход и другие адреса — без подсказки про предложение', async () => {
    renderApp('/quotes');

    await screen.findByRole('heading', { level: 1, name: 'Вход в кабинет' });
    expect(screen.queryByText(/Чтобы открыть коммерческое предложение/)).not.toBeInTheDocument();
  });

  it('«Войти»: magic-link → «Проверьте почту»', async () => {
    const user = userEvent.setup();
    let sentBody: unknown;
    portalServer.events.on('request:start', async ({ request }) => {
      if (request.url.endsWith('/auth/magic-link')) sentBody = await request.clone().json();
    });
    const { router } = renderApp('/login');

    await user.type(await screen.findByLabelText('E-mail'), 'a.karimov@toshlog.example');
    await user.click(screen.getByRole('button', { name: 'Получить код' }));

    expect(await screen.findByRole('heading', { level: 1, name: 'Проверьте почту' })).toBeInTheDocument();
    expect(screen.getByText(/a\.karimov@toshlog\.example/)).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/login/sent');
    expect(sentBody).toEqual({ email: 'a.karimov@toshlog.example' });
    portalServer.events.removeAllListeners();
  });

  it('«Войти»: ответ для любого адреса ведёт на один экран, адрес не раскрывается (FX-3)', async () => {
    const user = userEvent.setup();
    const { router } = renderApp('/login');

    await user.type(await screen.findByLabelText('E-mail'), 'unknown@example.com');
    await user.click(screen.getByRole('button', { name: 'Получить код' }));

    expect(await screen.findByRole('heading', { level: 1, name: 'Проверьте почту' })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/login/sent');
    expect(screen.queryByText(/не зарегистрирован/)).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Я покупаю — клиентам' })).toHaveAttribute(
      'href',
      '/new-client?email=unknown%40example.com',
    );
    expect(screen.getByRole('link', { name: 'Я поставляю — партнёрам' })).toHaveAttribute(
      'href',
      '/become-partner?email=unknown%40example.com',
    );
  });

  it.each([
    ['ru', 'Получить код', 'Проверьте почту'],
    ['uz', 'Kodni oliş', 'Poçtani tekşiring'],
    ['en', 'Get a code', 'Check your e-mail'],
  ])('заголовок после запроса не утверждает, что адрес есть (%s)', async (lang, submit, title) => {
    window.localStorage.setItem('cabinet.language', lang);
    await i18n.changeLanguage(lang);
    const user = userEvent.setup();
    renderApp('/login');
    await user.type(await screen.findByLabelText('E-mail'), 'a@example.com');
    await user.click(screen.getByRole('button', { name: submit }));
    expect(await screen.findByRole('heading', { level: 1, name: title })).toBeInTheDocument();
    window.localStorage.removeItem('cabinet.language');
    await i18n.changeLanguage('ru');
  });

  it('на странице входа «Клиентам» и «Партнёрам» видны без запроса', async () => {
    renderApp('/login');
    expect(await screen.findByRole('link', { name: 'Клиентам' })).toHaveAttribute('href', '/new-client');
    expect(screen.getByRole('link', { name: 'Партнёрам' })).toHaveAttribute('href', '/become-partner');
  });

  it('ошибка API показывается текстом из словаря по коду detail', async () => {
    portalServer.use(
      http.post('*/api/portal/v1/auth/magic-link', () => HttpResponse.json({ detail: 'VALIDATION_ERROR' }, { status: 422 })),
    );
    const user = userEvent.setup();
    renderApp('/login');
    await user.type(await screen.findByLabelText('E-mail'), 'x@y.uz');
    await user.click(screen.getByRole('button', { name: 'Получить код' }));
    expect(await screen.findByText('Проверьте заполненные поля.')).toBeInTheDocument();
  });

  it('ссылка из письма: /auth/magic#token=… → POST /auth/magic {token} → сессия → кабинет', async () => {
    const log = requestLog();
    const body = captureBody('/auth/magic');
    const { router } = renderApp('/auth/magic#token=demo-token-test-link-xx');
    expect(await screen.findByRole('heading', { level: 1, name: 'Что от вас нужно' })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/');
    expect(body.current).toEqual({ token: 'demo-token-test-link-xx' });
    // Токен не в пути и не в GET: `GET /auth/magic/{token}` снят из контракта 0.3.0.
    expect(log).toContain('POST /auth/magic');
    expect(log.filter((entry) => entry.startsWith('GET /auth/magic/'))).toEqual([]);
  });

  it('POST /auth/magic по контракту FIX-15: Idempotency-Key, JSON, cookie сессии, в теле ровно {token}', async () => {
    let seen: { key: string | null; type: string | null; credentials: string; body: unknown } | null = null;
    portalServer.events.on('request:start', async ({ request }) => {
      if (new URL(request.url).pathname.endsWith('/auth/magic') && request.method === 'POST') {
        seen = {
          key: request.headers.get('Idempotency-Key'),
          type: request.headers.get('Content-Type'),
          credentials: request.credentials,
          body: await request.clone().json(),
        };
      }
    });
    renderApp('/auth/magic#token=demo-token-test-link-xx');
    expect(await screen.findByRole('heading', { level: 1, name: 'Что от вас нужно' })).toBeInTheDocument();
    expect(seen).toEqual({
      key: expect.stringMatching(/^[\w-]{8,}$/),
      type: 'application/json',
      credentials: 'include',
      body: { token: 'demo-token-test-link-xx' },
    });
  });

  it('422 VALIDATION_ERROR (обрезанная или битая ссылка) — «Ссылка не действует» и путь запросить новую, а не «проверьте поля»', async () => {
    portalServer.use(http.post('*/api/portal/v1/auth/magic', () => HttpResponse.json({ detail: 'VALIDATION_ERROR' }, { status: 422 })));
    renderApp('/auth/magic#token=bad');
    expect(await screen.findByRole('heading', { level: 1, name: 'Ссылка не действует' })).toBeInTheDocument();
    expect(screen.queryByText('Проверьте заполненные поля.')).not.toBeInTheDocument();
    expect(screen.getByText('Ссылка повреждена или открыта не полностью. Отправим новую на ваш адрес.')).toBeInTheDocument();
    expect(screen.queryByText(/Срок ссылки истёк/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Отправить новую ссылку' })).toBeInTheDocument();
  });

  it('тексты ошибок входа есть на uz и en', async () => {
    window.localStorage.setItem('cabinet.language', 'uz');
    await i18n.changeLanguage('uz');
    const uz = renderApp('/auth/magic#token=forbidden-test-link-xx');
    expect(await screen.findByText('Kiriş yopilgan, menejerga murojaat qiling.')).toBeInTheDocument();
    uz.unmount();
    await i18n.changeLanguage('en');
    renderApp('/auth/magic#token=throttled-test-link-xx');
    expect(await screen.findByText('Too many sign-in attempts. Try again in 13 min.')).toBeInTheDocument();
  });

  describe('токен входа не остаётся в SDK Telegram', () => {
    const STORE_KEY = '__telegram__initParams';
    const seed = () => {
      // Telegram SDK при загрузке разбирает весь location.hash в sessionStorage и в память WebView.initParams.
      window.sessionStorage.setItem(STORE_KEY, JSON.stringify({ token: 'secret-token-1', tgWebAppPlatform: 'web' }));
      (window as unknown as { Telegram: unknown }).Telegram = { WebView: { initParams: { token: 'secret-token-1', tgWebAppPlatform: 'web' } } };
    };
    const leaks = () => {
      const stored = window.sessionStorage.getItem(STORE_KEY) ?? '';
      const memory = JSON.stringify((window as unknown as { Telegram?: unknown }).Telegram ?? {});
      return { stored, memory, found: /secret-token-1|throttled|demo-token/.test(stored + memory) };
    };

    it('после успешного входа токена нет ни в sessionStorage, ни в window.Telegram; прочие параметры SDK целы', async () => {
      seed();
      renderApp('/auth/magic#token=demo-token-test-link-xx');
      expect(await screen.findByRole('heading', { level: 1, name: 'Что от вас нужно' })).toBeInTheDocument();
      expect(leaks().found).toBe(false);
      expect(JSON.parse(window.sessionStorage.getItem(STORE_KEY) ?? '{}')).toEqual({ tgWebAppPlatform: 'web' });
      expect((window as unknown as { Telegram: { WebView: { initParams: object } } }).Telegram.WebView.initParams).toEqual({ tgWebAppPlatform: 'web' });
    });

    it('токен снят ещё до первого запроса и после неудачного обмена (429)', async () => {
      seed();
      let atRequest: ReturnType<typeof leaks> | null = null;
      portalServer.events.on('request:start', ({ request }) => {
        if (new URL(request.url).pathname.endsWith('/auth/magic') && request.method === 'POST') atRequest = leaks();
      });
      renderApp('/auth/magic#token=throttled-test-link-xx');
      expect(await screen.findByRole('heading', { level: 1, name: 'Не удалось войти' })).toBeInTheDocument();
      expect(atRequest).not.toBeNull();
      expect(atRequest!.found).toBe(false);
      expect(leaks().found).toBe(false);
    });

    it('токен, пойманный до запуска SPA (index.html убирает фрагмент до SDK), обменивается и не остаётся в window', async () => {
      (window as unknown as { __cabinetMagicToken?: string }).__cabinetMagicToken = 'demo-token-test-link-xx';
      const body = captureBody('/auth/magic');
      renderApp('/auth/magic');
      expect(await screen.findByRole('heading', { level: 1, name: 'Что от вас нужно' })).toBeInTheDocument();
      expect(body.current).toEqual({ token: 'demo-token-test-link-xx' });
      expect((window as unknown as { __cabinetMagicToken?: string }).__cabinetMagicToken).toBeUndefined();
    });

    it('index.html: сохраняющий токен скрипт стоит раньше Telegram SDK и сразу убирает фрагмент', () => {
      const sdk = indexHtml.indexOf('telegram-web-app.js');
      const guard = indexHtml.indexOf('__cabinetMagicToken');
      expect(guard).toBeGreaterThan(-1);
      expect(guard).toBeLessThan(sdk);
      expect(indexHtml).toMatch(/history\.replaceState\([^)]*location\.pathname \+ location\.search/);
    });
  });

  it('старая ссылка с токеном в пути больше не поддерживается: маршрута нет, обмена нет', async () => {
    const log = requestLog();
    const { router } = renderApp('/auth/magic/legacy-token-test-link-xx');
    expect(await screen.findByRole('heading', { level: 1, name: 'Вход в кабинет' })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/login');
    expect(log.filter((entry) => entry.includes('legacy-token') || entry.startsWith('POST /auth/magic'))).toEqual([]);
  });

  it('просроченная ссылка (410) — «Ссылка не действует», фрагмент убран из адреса, путь к новой', async () => {
    const { router } = renderApp('/auth/magic#token=expired-test-link-xx');
    expect(await screen.findByRole('heading', { level: 1, name: 'Ссылка не действует' })).toBeInTheDocument();
    expect(screen.getByText('Срок ссылки истёк или она уже была открыта. Отправим новую на ваш адрес.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Отправить новую ссылку' })).toBeInTheDocument();
    expect(router.state.location.hash).toBe('');
  });

  describe('«Отправить новую ссылку» на странице просроченной ссылки (CAB-LINK)', () => {
    afterEach(() => {
      window.localStorage.removeItem('cabinet.loginEmail');
      portalServer.events.removeAllListeners();
    });

    it('адрес из прошлого запроса подставлен: одно нажатие шлёт новую ссылку тем же запросом и ведёт на «проверьте почту»', async () => {
      window.localStorage.setItem('cabinet.loginEmail', 'a.karimov@toshlog.example');
      const user = userEvent.setup();
      const body = captureBody('/auth/magic-link');
      const { router } = renderApp('/auth/magic#token=expired-test-link-xx');

      expect(await screen.findByLabelText('E-mail')).toHaveValue('a.karimov@toshlog.example');
      await user.click(screen.getByRole('button', { name: 'Отправить новую ссылку' }));

      expect(await screen.findByRole('heading', { level: 1, name: 'Проверьте почту' })).toBeInTheDocument();
      expect(router.state.location.pathname).toBe('/login/sent');
      expect(body.current).toEqual({ email: 'a.karimov@toshlog.example' });
    });

    it('ссылку открыли на другом устройстве (адреса нет) — клиент вводит адрес здесь же, не уходя на другую страницу', async () => {
      const user = userEvent.setup();
      const { router } = renderApp('/auth/magic#token=expired-test-link-xx');

      const field = await screen.findByLabelText('E-mail');
      expect(field).toHaveValue('');
      await user.type(field, 'new.device@toshlog.example');
      await user.click(screen.getByRole('button', { name: 'Отправить новую ссылку' }));

      expect(await screen.findByRole('heading', { level: 1, name: 'Проверьте почту' })).toBeInTheDocument();
      expect(router.state.location.pathname).toBe('/login/sent');
    });

    it('сервер ответил 429 — текст про лимит, остаёмся на странице; повтор не обходит лимит', async () => {
      window.localStorage.setItem('cabinet.loginEmail', 'throttled@toshlog.example');
      const user = userEvent.setup();
      const { router } = renderApp('/auth/magic#token=expired-test-link-xx');

      await user.click(await screen.findByRole('button', { name: 'Отправить новую ссылку' }));

      expect(await screen.findByRole('alert')).toHaveTextContent(/Слишком много попыток/);
      expect(router.state.location.pathname).toBe('/auth/magic');
    });

    it('страница без нарушений axe, текст не называет срок числом', async () => {
      renderApp('/auth/magic#token=expired-test-link-xx');
      await screen.findByRole('button', { name: 'Отправить новую ссылку' });
      expect(screen.getByRole('main')).not.toHaveTextContent(/\d+\s*мин/);
      await expectNoAxeViolations();
    });
  });

  it('ссылка без токена — «Ссылка не действует», запросов нет', async () => {
    const log = requestLog();
    renderApp('/auth/magic');
    expect(await screen.findByRole('heading', { level: 1, name: 'Ссылка не действует' })).toBeInTheDocument();
    expect(screen.getByText('Ссылка повреждена или открыта не полностью. Отправим новую на ваш адрес.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Отправить новую ссылку' })).toBeInTheDocument();
    expect(log.filter((entry) => entry.startsWith('POST /auth/magic'))).toEqual([]);
  });

  it('403 FORBIDDEN (компания в архиве) — «Доступ закрыт, обратитесь к менеджеру»', async () => {
    renderApp('/auth/magic#token=forbidden-test-link-xx');
    expect(await screen.findByRole('heading', { level: 1, name: 'Доступ закрыт' })).toBeInTheDocument();
    expect(screen.getByText('Доступ закрыт, обратитесь к менеджеру.')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Запросить новую ссылку' })).not.toBeInTheDocument();
  });

  it('429 на обмене токена с Retry-After — «Повторите через N мин»', async () => {
    renderApp('/auth/magic#token=throttled-test-link-xx');
    expect(await screen.findByRole('heading', { level: 1, name: 'Не удалось войти' })).toBeInTheDocument();
    expect(screen.getByText('Слишком много попыток входа. Повторите через 13 мин.')).toBeInTheDocument();
  });

  it('429 без Retry-After — «попробуйте позже», без выдуманного срока', async () => {
    renderApp('/auth/magic#token=throttled-noheader-test-link');
    expect(await screen.findByRole('heading', { level: 1, name: 'Не удалось войти' })).toBeInTheDocument();
    expect(screen.getByText('Слишком много попыток входа, попробуйте позже.')).toBeInTheDocument();
  });

  it('токен короче 16 символов мок отклоняет 422 по контракту — «Ссылка не действует»', async () => {
    const log = requestLog();
    renderApp('/auth/magic#token=short');
    expect(await screen.findByRole('heading', { level: 1, name: 'Ссылка не действует' })).toBeInTheDocument();
    expect(screen.getByText('Ссылка повреждена или открыта не полностью. Отправим новую на ваш адрес.')).toBeInTheDocument();
    expect(log).toContain('POST /auth/magic');
  });

  it('ссылка открыта повторно при живой сессии (410) — «Вы уже вошли» и «В кабинет», а не тупик', async () => {
    signedIn();
    const user = userEvent.setup();
    const { router } = renderApp('/auth/magic#token=expired-test-link-xx');
    expect(await screen.findByRole('heading', { level: 1, name: 'Вы уже вошли' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Запросить новую ссылку' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('link', { name: 'В кабинет' }));
    expect(await screen.findByRole('heading', { level: 1, name: 'Что от вас нужно' })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/');
  });

  it('ссылка без токена при живой сессии тоже ведёт «В кабинет»', async () => {
    signedIn();
    renderApp('/auth/magic');
    expect(await screen.findByRole('link', { name: 'В кабинет' })).toHaveAttribute('href', '/');
  });

  it('без сессии повторная ссылка (410) по-прежнему «Ссылка не действует» и новый запрос', async () => {
    renderApp('/auth/magic#token=expired-test-link-xx');
    expect(await screen.findByRole('heading', { level: 1, name: 'Ссылка не действует' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'В кабинет' })).not.toBeInTheDocument();
  });

  it('обрыв связи при обмене: токен не теряется, «Повторить» отправляет тот же токен и входит', async () => {
    const user = userEvent.setup();
    const sent: unknown[] = [];
    portalServer.events.on('request:start', async ({ request }) => {
      if (new URL(request.url).pathname.endsWith('/auth/magic') && request.method === 'POST') sent.push(await request.clone().json());
    });
    portalServer.use(http.post('*/api/portal/v1/auth/magic', () => HttpResponse.error(), { once: true }));
    const { router } = renderApp('/auth/magic#token=retry-test-link-xx');
    expect(await screen.findByText('Нет связи с сервером. Проверьте подключение.')).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/auth/magic');
    await user.click(screen.getByRole('button', { name: 'Повторить' }));
    expect(await screen.findByRole('heading', { level: 1, name: 'Что от вас нужно' })).toBeInTheDocument();
    expect(sent).toEqual([{ token: 'retry-test-link-xx' }, { token: 'retry-test-link-xx' }]);
  });

  it.each([
    // часовой предел писем: без `Retry-After` — называем ссылку из уже присланного письма и менеджера
    [429, 'TOO_MANY_REQUESTS', 'Писем со ссылкой входа на этот адрес уже отправлено много. Откройте ссылку из последнего письма — она действует час после отправки — или напишите менеджеру.'],
    [403, 'FORBIDDEN', 'Доступ закрыт, обратитесь к менеджеру.'],
  ])('«Войти»: %i %s — понятный текст под полем', async (status, code, text) => {
    portalServer.use(http.post('*/api/portal/v1/auth/magic-link', () => HttpResponse.json({ detail: code }, { status })));
    const user = userEvent.setup();
    renderApp('/login');
    await user.type(await screen.findByLabelText('E-mail'), 'x@y.uz');
    await user.click(screen.getByRole('button', { name: 'Получить код' }));
    expect(await screen.findByText(text)).toBeInTheDocument();
  });

  it('«Войти»: 429 с Retry-After — «Повторите через N сек/мин» под полем', async () => {
    const user = userEvent.setup();
    renderApp('/login');
    await user.type(await screen.findByLabelText('E-mail'), 'throttled@y.uz');
    await user.click(screen.getByRole('button', { name: 'Получить код' }));
    expect(await screen.findByText('Слишком много попыток входа. Повторите через 45 сек.')).toBeInTheDocument();
  });

  it('«Я новый клиент»: форма запроса, отдельной кнопки Telegram под ней нет (форма — new-client.test)', async () => {
    renderApp('/new-client');
    expect(await screen.findByRole('heading', { level: 1, name: 'Я новый клиент' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Отправить заявку' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Написать в Telegram' })).not.toBeInTheDocument();
  });

  describe('путь нового клиента на странице входа (D1-9)', () => {
    afterEach(async () => {
      window.localStorage.removeItem('cabinet.language');
      await i18n.changeLanguage('ru');
    });

    it('«Мы отправили письмо»: текст не утверждает, что адрес есть, и ведёт нового клиента к запросу', async () => {
      const user = userEvent.setup();
      renderApp('/login');
      await user.type(await screen.findByLabelText('E-mail'), 'neznakomets@example.com');
      await user.click(screen.getByRole('button', { name: 'Получить код' }));

      expect(await screen.findByRole('heading', { level: 1, name: 'Проверьте почту' })).toBeInTheDocument();
      expect(
        screen.getByText(/Если адрес neznakomets@example\.com есть среди контактов компаний, с которыми мы работаем, код уже в письме\./),
      ).toBeInTheDocument();
      expect(screen.queryByText(/приглашён|приглашени/)).not.toBeInTheDocument();
      expect(screen.getByRole('link', { name: 'Другая почта' })).toHaveAttribute('href', '/login');
      expect(screen.getByRole('link', { name: 'Я покупаю — клиентам' })).toHaveAttribute(
        'href',
        '/new-client?email=neznakomets%40example.com',
      );
    });

    it('«Клиентам» на входе открывает форму запроса', async () => {
      const user = userEvent.setup();
      const { router } = renderApp('/login');
      await user.click(await screen.findByRole('link', { name: 'Клиентам' }));
      expect(router.state.location.pathname).toBe('/new-client');
      expect(await screen.findByRole('heading', { level: 1, name: 'Я новый клиент' })).toBeInTheDocument();
    });

    it.each([
      ['ru', 'Контакты компаний, с которыми мы работаем, входят по коду из письма — пароль не нужен.'],
      ['en', 'Contacts of companies we work with sign in by a code from the e-mail — no password needed.'],
      ['uz', 'Biz bilan işlaydigan kompaniyalar kontaktlari xatdagi kod orqali kiradi — parol kerak emas.'],
    ])('LOGIN-TRUTH: подзаголовок входа не говорит «только по приглашению» (%s)', async (lang, text) => {
      window.localStorage.setItem('cabinet.language', lang);
      await i18n.changeLanguage(lang);
      renderApp('/login');
      expect(await screen.findByText(text)).toBeInTheDocument();
      expect(screen.queryByText(/приглашени|invitation|taklifnoma/i, { selector: 'p' })).toBeNull();
    });

    it('«Войти через Telegram»: подпись по факту — работает, если Telegram подключён в кабинете', async () => {
      renderApp('/login');
      const link = await screen.findByRole('link', { name: 'Войти через Telegram' });
      const hint = screen.getByText('Работает, если Telegram уже подключён в кабинете.');
      expect(link).toHaveAccessibleDescription('Работает, если Telegram уже подключён в кабинете.');
      expect(hint).toBeInTheDocument();
    });

    it.each([
      ['uz', 'Kod bilan kiriş', 'Mijozlarga', 'Telegram kabinetda ulangan bölsa işlaydi.'],
      ['en', 'Log in with a code', 'For clients', 'Works if Telegram is already connected in your account.'],
    ])('uz и en: заголовок кода, ссылка клиентам на входе и подпись Telegram (%s)', async (lang, title, link, hint) => {
      window.localStorage.setItem('cabinet.language', lang);
      await i18n.changeLanguage(lang);
      const sent = renderApp('/login/code');
      expect(await screen.findByRole('heading', { level: 1, name: title })).toBeInTheDocument();
      sent.unmount();
      renderApp('/login');
      expect(await screen.findByRole('link', { name: link })).toHaveAttribute('href', '/new-client');
      expect(await screen.findByText(hint)).toBeInTheDocument();
    });

    it('axe: «Вход по коду» и подпись Telegram без нарушений', async () => {
      const { container, router } = renderApp('/login/code');
      await screen.findByRole('heading', { level: 1, name: 'Вход по коду' });
      expect((await axe(container)).violations).toEqual([]);
      await router.navigate('/login');
      await screen.findByText('Работает, если Telegram уже подключён в кабинете.');
      expect((await axe(container)).violations).toEqual([]);
    });
  });

  it('выход: POST /auth/logout → страница входа', async () => {
    signedIn();
    const user = userEvent.setup();
    const { router } = renderApp('/profile');
    await user.click(await screen.findByRole('button', { name: 'Выйти из кабинета' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
    expect(await screen.findByRole('heading', { level: 1, name: 'Вход в кабинет' })).toBeInTheDocument();
  });

  it('axe: страница входа и «Я новый клиент» без нарушений', async () => {
    const { container, router } = renderApp('/login');
    await screen.findByRole('heading', { level: 1, name: 'Вход в кабинет' });
    expect((await axe(container)).violations).toEqual([]);

    await router.navigate('/new-client');
    await screen.findByRole('heading', { level: 1, name: 'Я новый клиент' });
    expect((await axe(container)).violations).toEqual([]);
  });
});
