import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';

import type { Home } from '@/api/portal';
import { portalServer } from '@/mocks/server';
import i18n from '@/i18n';
import { renderApp, signedIn } from '@/test/render';
import { expectNoAxeViolations, heading } from '@/test/screens';

/** Главная «Что от вас нужно» (CAB-HOME-1, доски 72/73/75): `/` — главная, а не переход в «Запросы». */
const PARTNER = {
  roles: ['partner' as const],
  modules: ['my_products', 'catalog_requests', 'letters', 'messages', 'profile'],
};

const action = (patch: Partial<Home['actions'][number]>): Home['actions'][number] => ({
  kind: 'quote_accept',
  id: 1,
  number: 'KP-1',
  subject: null,
  lines_count: null,
  amount: null,
  quantity: null,
  unit: null,
  due_date: null,
  deal_id: null,
  count: null,
  ...patch,
});

function mockHome(body: Partial<Home>) {
  portalServer.use(
    http.get('*/api/portal/v1/home', () =>
      HttpResponse.json({ can_act: true, actions: [], in_progress: [], contact: null, ...body }),
    ),
  );
}

describe('главная «Что от вас нужно»', () => {
  it('«/» открывает главную, «Главная» — первый пункт меню; старого блока над списком заявок нет', async () => {
    signedIn();
    renderApp('/');
    await heading('Что от вас нужно');
    const nav = screen.getByRole('navigation', { name: 'Разделы кабинета' });
    expect(within(nav).getAllByRole('link')[0]).toHaveTextContent('Главная');
    expect(screen.queryByRole('region', { name: 'Требует вашего решения' })).not.toBeInTheDocument();
  });

  it('каждое действие — слова, номер, что и сколько, срок и одна кнопка прямо к действию', async () => {
    signedIn();
    renderApp('/');
    await heading('Что от вас нужно');
    const list = await screen.findByRole('list', { name: 'Что от вас нужно' });
    const quote = within(list).getByText('KP-2026-0042').closest('li') as HTMLElement;
    expect(within(quote).getByText('Примите предложение')).toBeInTheDocument();
    expect(within(quote).getByRole('link', { name: /^Ответить/ })).toHaveAttribute('href', '/quotes/301');
    const invoice = within(list).getByText('S-2026-0124').closest('li') as HTMLElement;
    expect(within(invoice).getByText('Оплатите счёт')).toBeInTheDocument();
    expect(within(invoice).getByRole('link', { name: /^Оплатить/ })).toHaveAttribute('href', expect.stringMatching(/^\/invoices\?focus=\d+$/));
    expect(within(invoice).getByText(/просрочено на/)).toBeInTheDocument();
    await expectNoAxeViolations();
  });

  it('порядок сервера (по сроку, без срока — в конце) сохраняется; срока и суммы, которых нет в данных, на экране нет', async () => {
    signedIn();
    mockHome({
      actions: [
        action({ kind: 'invoice_pay', id: 3, number: 'INV-SOON', due_date: '2000-01-01', amount: { amount: '100.00', currency: 'UZS' } }),
        action({ kind: 'quote_accept', id: 2, number: 'KP-LATE', due_date: '2099-12-31' }),
        action({ kind: 'contract_accept', id: 5, number: 'SC-5' }),
      ],
    });
    renderApp('/');
    const list = await screen.findByRole('list', { name: 'Что от вас нужно' });
    const rows = within(list).getAllByRole('listitem');
    expect(rows.map((row) => /KP-LATE|INV-SOON|SC-5/.exec(row.textContent ?? '')?.[0])).toEqual(['INV-SOON', 'KP-LATE', 'SC-5']);
    const noDeadline = rows[2];
    expect(within(noDeadline).queryByText(/^до /)).not.toBeInTheDocument();
    expect(noDeadline.textContent).not.toMatch(/сум|UZS/);
  });

  it('нечего решать — «Сейчас от вас ничего не нужно», «Новая заявка» и «Написать нам»', async () => {
    signedIn('actor', 'empty');
    renderApp('/');
    expect(await screen.findByText('Сейчас от вас ничего не нужно')).toBeInTheDocument();
    const main = screen.getByRole('main');
    expect(within(main).getAllByRole('link', { name: 'Новая заявка' }).length).toBeGreaterThan(0);
    expect(within(main).getByRole('link', { name: 'Написать нам' })).toHaveAttribute('href', '/messages');
  });

  it('«Ваш менеджер»: имя, рабочий телефон из данных и «Написать»', async () => {
    signedIn();
    mockHome({ contact: { name: 'Анна Тестова', phone: '+998 71 200-00-00' } });
    renderApp('/');
    const card = await screen.findByRole('region', { name: 'Ваш менеджер' });
    expect(within(card).getByText('Анна Тестова')).toBeInTheDocument();
    expect(within(card).getByRole('link', { name: '+998 71 200-00-00' })).toHaveAttribute('href', 'tel:+998712000000');
    expect(within(card).getByRole('link', { name: 'Написать' })).toHaveAttribute('href', '/messages');
  });

  it('«В работе у нас»: номер, шаг и ближайшая дата — только настоящая', async () => {
    signedIn();
    mockHome({
      in_progress: [
        { kind: 'request', id: 9, number: 'RQ-9', subject: 'Насосы, 6 шт.', step: 'delivery', next_date: '2030-05-03' },
        { kind: 'request', id: 10, number: 'RQ-10', subject: 'Арматура', step: 'received', next_date: null },
      ],
    });
    renderApp('/');
    const block = await screen.findByRole('region', { name: 'В работе у нас' });
    const first = within(block).getByText('RQ-9').closest('li') as HTMLElement;
    expect(within(first).getByText(/В пути · до .*2030/)).toBeInTheDocument();
    expect(within(first).getByRole('link', { name: 'Насосы, 6 шт.' })).toHaveAttribute('href', '/requests/9');
    const second = within(block).getByText('RQ-10').closest('li') as HTMLElement;
    expect(second.textContent).not.toMatch(/ до /);
  });

  it('наблюдатель: действий нет, вместо них объяснение; сервер действий ему не присылает', async () => {
    signedIn('viewer');
    mockHome({ can_act: false });
    renderApp('/');
    expect(await screen.findByText(i18n.getFixedT('uz')('home.viewer.title'))).toBeInTheDocument();
    expect(screen.queryByRole('list', { name: 'Что от вас нужно' })).not.toBeInTheDocument();
    expect(screen.queryByText('Сейчас от вас ничего не нужно')).not.toBeInTheDocument();
  });

  it('партнёр: запрос цены и заказ ведут прямо к карточке; «Новая заявка» не обязательна', async () => {
    signedIn('actor', 'demo', PARTNER);
    renderApp('/');
    await heading('Что от вас нужно');
    const list = await screen.findByRole('list', { name: 'Что от вас нужно' });
    const links = within(list).getAllByRole('link').map((link) => link.getAttribute('href'));
    expect(links.some((href) => /^\/partner\/orders\?view=rfq&rfqId=\d+$/.test(href ?? ''))).toBe(true);
    expect(links.some((href) => /^\/partner\/orders\?orderId=\d+$/.test(href ?? ''))).toBe(true);
    expect(within(list).queryByText(/Примите предложение/)).not.toBeInTheDocument();
  });

  it('ошибка загрузки — видимое состояние с «Повторить», а не «ничего не нужно»', async () => {
    signedIn();
    const user = userEvent.setup();
    portalServer.use(http.get('*/api/portal/v1/home', () => HttpResponse.json({ detail: 'INTERNAL' }, { status: 500 }), { once: true }));
    renderApp('/');
    expect(await screen.findByRole('button', { name: 'Повторить' })).toBeInTheDocument();
    expect(screen.queryByText('Сейчас от вас ничего не нужно')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Повторить' }));
    expect(await screen.findByRole('list', { name: 'Что от вас нужно' })).toBeInTheDocument();
  });

  it('«Первые шаги» не вытесняют действия: действия выше в порядке страницы', async () => {
    signedIn();
    renderApp('/');
    const list = await screen.findByRole('list', { name: 'Что от вас нужно' });
    const steps = screen.queryByRole('region', { name: /Первые шаги/ });
    if (steps) expect(list.compareDocumentPosition(steps) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});

describe('кнопка поставки открывает именно эту поставку', () => {
  it('«Проверить поставку» → /deliveries?focus=<id>: строка выделена и стоит первой в своей группе', async () => {
    signedIn('actor', 'demo');
    const user = userEvent.setup();
    const { router } = renderApp('/');
    const list = await screen.findByRole('list', { name: 'Что от вас нужно' });
    const more = screen.queryByRole('button', { name: /^Показать все/ });
    if (more) await user.click(more);
    const row = within(list).getByText(/Редуктор червячный NMRV 063/).closest('li') as HTMLElement;
    await user.click(within(row).getByRole('link', { name: /^Проверить поставку/ }));
    expect(router.state.location.pathname).toBe('/deliveries');
    const focused = await waitFor(() => {
      const el = document.querySelector('[data-focused-row="true"]');
      expect(el).not.toBeNull();
      return el as HTMLElement;
    });
    expect(focused).toHaveTextContent('Редуктор червячный NMRV 063');
  });
});

describe('партнёр: что и сколько в строке, свои заказы и ответы на запросы цены в «В работе у нас»', () => {
  it('«Подтвердите заказ»: первая позиция, количество и сумма из заказа', async () => {
    signedIn('actor', 'demo', { roles: ['partner'], modules: ['my_products', 'catalog_requests', 'profile'] });
    renderApp('/');
    const list = await screen.findByRole('list', { name: 'Что от вас нужно' });
    const row = within(list).getByText('PO-2026-0041').closest('li') as HTMLElement;
    expect(row).toHaveTextContent('Муфта кабельная медная');
    expect(row).toHaveTextContent(/10\s*шт/);
    expect(row).toHaveTextContent(/1\s?505\s?000/);
  });

  it('«В работе у нас»: подтверждённый заказ и запрос цены «Сравниваем ответы»', async () => {
    signedIn('actor', 'demo', { roles: ['partner'], modules: ['my_products', 'catalog_requests', 'profile'] });
    renderApp('/');
    const block = await screen.findByRole('region', { name: 'В работе у нас' });
    const order = within(block).getByText('PO-2026-0042').closest('li') as HTMLElement;
    expect(within(order).getByText(/Заказ подтверждён/)).toBeInTheDocument();
    const rfq = within(block).getByText('RFQ-8502').closest('li') as HTMLElement;
    expect(within(rfq).getByText('Сравниваем ответы')).toBeInTheDocument();
    expect(within(rfq).getByRole('link')).toHaveAttribute('href', '/partner/orders?view=rfq&rfqId=8502');
  });
});
