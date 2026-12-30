import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';

import { PortalApiError, type WhoCan } from '@/api/portal';
import { refusalText } from '@/api/errors';
import i18n from '@/i18n';
import { noRightLines } from '@/lib/noRight';
import { contactViewer, meFor } from '@/mocks/fixtures';
import { portalServer } from '@/mocks/server';
import { renderApp, signedIn } from '@/test/render';
import { expectNoAxeViolations, heading } from '@/test/screens';

const t = i18n.getFixedT('ru');
const person = (name: string) => ({ name });

const who = (parts: Partial<WhoCan>): WhoCan => ({ holders: [], pending: [], manager: null, ...parts });

describe('noRightLines: выход вместо причины (WAY-OUT)', () => {
  it('есть держатели права — называет их', () => {
    expect(noRightLines(who({ holders: [person('Анна Каримова'), person('Ольга Петрова')] }), t)).toEqual([
      'Кто может: Анна Каримова, Ольга Петрова',
    ]);
  });

  it('длинный список — три имени и «и ещё N»', () => {
    expect(noRightLines(who({ holders: ['А', 'Б', 'В', 'Г', 'Д'].map(person) }), t)).toEqual(['Кто может: А, Б, В и ещё 2']);
  });

  it('право держат только те, кто ещё не входил, — это не «никого»', () => {
    expect(noRightLines(who({ pending: [person('Фёдор Низов')] }), t)).toEqual(['Право есть, но в кабинет ещё не входили: Фёдор Низов']);
  });

  it('права нет ни у кого — вернёт менеджер, а без менеджера он не обещан', () => {
    const manager = { name: 'Илья Смирнов', phone: '+998 71 200-00-00' };
    expect(noRightLines(who({ manager }), t)).toEqual([
      'Сейчас права действовать нет ни у кого в компании.',
      'Вернёт его ваш менеджер: Илья Смирнов, +998 71 200-00-00.',
    ]);
    expect(noRightLines(who({ manager: { name: 'Илья Смирнов', phone: null } }), t)[1]).toBe('Вернёт его ваш менеджер: Илья Смирнов.');
    expect(noRightLines(who({}), t)).toEqual([
      'Сейчас права действовать нет ни у кого в компании.',
      'Чтобы вернуть право, свяжитесь с нашей компанией.',
    ]);
  });

  it('данных нет (гость по ссылке) — нейтральный отказ без имён и без «нет ни у кого»', () => {
    expect(noRightLines(null, t)).toEqual(['У вас нет права на это действие.']);
    expect(noRightLines(undefined, t)).toEqual(['У вас нет права на это действие.']);
  });
});

describe('refusalText: один переводчик отказа', () => {
  it('403 FORBIDDEN с who_can называет коллегу', () => {
    const error = new PortalApiError(403, 'FORBIDDEN', null, who({ holders: [person('Анна Каримова')] }));
    expect(refusalText(error, t)).toBe('Кто может: Анна Каримова');
  });

  it('403 без who_can и другие коды — текст по коду', () => {
    expect(refusalText(new PortalApiError(403, 'FORBIDDEN'), t)).toBe('У вас нет права на это действие.');
    expect(refusalText(new PortalApiError(403, 'MODULE_REQUIRED'), t)).toBe('Этот раздел вам недоступен.');
    expect(refusalText(new PortalApiError(409, 'NOT_IN_CONTRACT_SENT_STATUS'), t)).toBe(
      'Договор сейчас не ждёт вашего решения — обновите страницу.',
    );
  });
});

describe('отказ сервера в диалоге действия', () => {
  it('принять КП: сервер ответил 403 с who_can — диалог называет коллегу', async () => {
    const user = userEvent.setup();
    signedIn();
    window.localStorage.setItem('cabinet.language', 'ru');
    portalServer.use(
      http.post('*/api/portal/v1/quotes/:id/request-code', () =>
        HttpResponse.json({ detail: 'FORBIDDEN', who_can: who({ holders: [person('Нигора Рахимова')] }) }, { status: 403 }),
      ),
    );
    renderApp('/quotes/301');
    await heading('Коммерческое предложение KP-2026-0042');
    await user.click(screen.getByRole('button', { name: 'Принять' }));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Получить код' }));
    expect(await within(dialog).findByText('Кто может: Нигора Рахимова')).toBeInTheDocument();
  });
});

describe('«Написать менеджеру» без права', () => {
  it('кнопки нет: путь не ведёт к выключенному полю', async () => {
    signedIn('viewer');
    window.localStorage.setItem('cabinet.language', 'ru');
    renderApp('/quotes/301');
    await heading('Коммерческое предложение KP-2026-0042');
    expect(screen.queryByRole('link', { name: /Написать менеджеру/ })).not.toBeInTheDocument();
  });

  it('с правом — кнопка есть', async () => {
    signedIn();
    window.localStorage.setItem('cabinet.language', 'ru');
    renderApp('/quotes/301');
    await heading('Коммерческое предложение KP-2026-0042');
    expect(screen.getAllByRole('link', { name: /Написать менеджеру/ }).length).toBeGreaterThan(0);
  });
});

describe('экраны без права', () => {
  it('axe: карточка КП наблюдателя с открытой причиной', async () => {
    const user = userEvent.setup();
    signedIn('viewer');
    window.localStorage.setItem('cabinet.language', 'ru');
    renderApp('/quotes/301');
    await heading('Коммерческое предложение KP-2026-0042');
    await user.click(screen.getByRole('button', { name: 'Принять' }));
    await screen.findByTestId('no-right');
    await expectNoAxeViolations();
  });
});

describe('кнопка без права: клавиатура, описание, состояния who_can', () => {
  it('Tab доходит до кнопки, Enter открывает причину, Escape возвращает фокус, запросов на действие нет', async () => {
    const writes: string[] = [];
    portalServer.events.on('request:start', ({ request }) => {
      if (request.method !== 'GET') writes.push(request.url);
    });
    const user = userEvent.setup();
    signedIn('viewer');
    window.localStorage.setItem('cabinet.language', 'ru');
    renderApp('/quotes/301');
    await heading('Коммерческое предложение KP-2026-0042');
    const accept = screen.getByRole('button', { name: 'Принять' });
    for (let i = 0; i < 80 && document.activeElement !== accept; i += 1) await user.tab();
    expect(accept).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(await screen.findByTestId('no-right')).toHaveTextContent('Кто может: Алишер Каримов, Нигора Рахимова');
    await user.keyboard('{Escape}');
    expect(accept).toHaveFocus();
    expect(writes).toEqual([]);
  });

  it('причина привязана к кнопке через aria-describedby', async () => {
    signedIn('viewer');
    window.localStorage.setItem('cabinet.language', 'ru');
    renderApp('/quotes/301');
    await heading('Коммерческое предложение KP-2026-0042');
    const accept = screen.getByRole('button', { name: 'Принять' });
    expect(accept).toHaveAccessibleDescription('Кто может: Алишер Каримов, Нигора Рахимова');
  });

  it('гость: в /me нет who_can — нейтральный отказ, без «ни у кого» и без имён', async () => {
    const user = userEvent.setup();
    const guestMe = meFor(contactViewer, 'magic_link') as Partial<ReturnType<typeof meFor>>;
    delete guestMe.who_can;
    portalServer.use(http.get('*/api/portal/v1/me', () => HttpResponse.json(guestMe)));
    signedIn('viewer');
    window.localStorage.setItem('cabinet.language', 'ru');
    renderApp('/quotes/301');
    await heading('Коммерческое предложение KP-2026-0042');
    await user.click(screen.getByRole('button', { name: 'Принять' }));
    const reason = await screen.findByTestId('no-right');
    expect(reason).toHaveTextContent('У вас нет права на это действие.');
    expect(reason).not.toHaveTextContent(/ни у кого|Кто может/);
  });

  it('права нет ни у кого: причина называет менеджера с телефоном', async () => {
    const user = userEvent.setup();
    portalServer.use(
      http.get('*/api/portal/v1/me', () =>
        HttpResponse.json({
          ...meFor(contactViewer, 'magic_link'),
          who_can: who({ manager: { name: 'Илья Смирнов', phone: '+998 71 200-00-00' } }),
        }),
      ),
    );
    signedIn('viewer');
    window.localStorage.setItem('cabinet.language', 'ru');
    renderApp('/quotes/301');
    await heading('Коммерческое предложение KP-2026-0042');
    await user.click(screen.getByRole('button', { name: 'Принять' }));
    const reason = await screen.findByTestId('no-right');
    expect(reason).toHaveTextContent('Сейчас права действовать нет ни у кого в компании.');
    expect(reason).toHaveTextContent('Вернёт его ваш менеджер: Илья Смирнов, +998 71 200-00-00.');
    expect(reason).not.toHaveTextContent(/Назначьте|Назначить/);
  });
});
