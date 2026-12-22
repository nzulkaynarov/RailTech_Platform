import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';

import { PortalApiError, type WhoCan } from '@/api/portal';
import { refusalText } from '@/api/errors';
import i18n from '@/i18n';
import { noRightLines } from '@/lib/noRight';
import { portalServer } from '@/mocks/server';
import { renderApp, signedIn } from '@/test/render';
import { expectNoAxeViolations, heading } from '@/test/screens';

const t = i18n.getFixedT('ru');
const person = (name: string) => ({ name });

describe('noRightLines: причина и выход (WAY-OUT)', () => {
  it('есть держатели права — называет их', () => {
    const who: WhoCan = { holders: [person('Анна Каримова'), person('Ольга Петрова')], grantors: [] };
    expect(noRightLines(who, t)).toEqual(['Кто может: Анна Каримова, Ольга Петрова']);
  });

  it('держателей нет — называет, кто выдаст право', () => {
    const who: WhoCan = { holders: [], grantors: [person('Фёдор Низов')] };
    expect(noRightLines(who, t)).toEqual(['Права действовать нет ни у кого в компании.', 'Назначить может: Фёдор Низов']);
  });

  it('держателей нет, а контакт сам администратор — право выдают себе в «Команде»', () => {
    expect(noRightLines({ holders: [], grantors: [] }, t, { isAdmin: true })).toEqual([
      'Права действовать нет ни у кого в компании.',
      'Назначьте его себе в разделе «Команда».',
    ]);
  });

  it('длинный список — три имени и «и ещё N»', () => {
    const who: WhoCan = { holders: ['А', 'Б', 'В', 'Г', 'Д'].map(person), grantors: [] };
    expect(noRightLines(who, t)).toEqual(['Кто может: А, Б, В и ещё 2']);
  });

  it('никого не назвать нельзя — одна причина без выдумок', () => {
    expect(noRightLines(null, t)).toEqual(['Права действовать нет ни у кого в компании.']);
  });
});

describe('refusalText: один переводчик отказа', () => {
  it('403 FORBIDDEN с who_can называет коллегу', () => {
    const error = new PortalApiError(403, 'FORBIDDEN', null, { holders: [person('Анна Каримова')], grantors: [] });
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
        HttpResponse.json({ detail: 'FORBIDDEN', who_can: { holders: [person('Нигора Рахимова')], grantors: [] } }, { status: 403 }),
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
