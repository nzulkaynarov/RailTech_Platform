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
  count: null,
  ...patch,
});

function mockHome(body: Partial<Home>) {
  portalServer.use(
    http.get('*/api/portal/v1/home', () =>
      HttpResponse.json({ can_act: true, unread: 0, actions: [], in_progress: [], contact: null, ...body }),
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

  it('договор ждёт подписи клиента — строка называет действие и ведёт прямо к договору (CONTRACT-SIGN-1)', async () => {
    signedIn();
    window.localStorage.setItem('cabinet.language', 'ru');
    mockHome({ actions: [action({ kind: 'contract_sign', id: 403, number: 'D-2026-0029' })] });
    renderApp('/');
    const list = await screen.findByRole('list', { name: 'Что от вас нужно' });
    expect(within(list).getByText('Подпишите договор')).toBeInTheDocument();
    expect(within(list).getByRole('link', { name: /^Открыть договор/ })).toHaveAttribute('href', '/contracts?focus=403');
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


describe('дела, по которым от клиента ничего не нужно, и непрочитанное от менеджера', () => {
  const work = (patch: Partial<Home['in_progress'][number]>): Home['in_progress'][number] => ({
    kind: 'quote', id: 7, number: 'KP-7', subject: 'Насосы', step: 'quote_expired', next_date: null, ...patch,
  });

  it('КП с истёкшим сроком остаётся на главной строкой «В работе у нас» со ссылкой на предложение', async () => {
    signedIn();
    mockHome({ in_progress: [work({})] });
    renderApp('/');
    const block = await screen.findByRole('region', { name: 'В работе у нас' });
    const row = within(block).getByText('KP-7').closest('li') as HTMLElement;
    expect(row).toHaveTextContent('Срок предложения истёк');
    expect(within(row).getByRole('link', { name: 'Насосы' })).toHaveAttribute('href', '/quotes/7');
  });

  it('договор с замечанием и счёт с платёжкой на проверке — в «В работе у нас», с их ссылками', async () => {
    signedIn();
    mockHome({
      in_progress: [
        work({ kind: 'contract', id: 3, number: 'D-3', step: 'contract_remark' }),
        work({ kind: 'invoice', id: 4, number: 'S-4', step: 'proof_checking' }),
      ],
    });
    renderApp('/');
    const block = await screen.findByRole('region', { name: 'В работе у нас' });
    expect(within(block).getByText('D-3').closest('li')).toHaveTextContent('Замечания к договору на рассмотрении у нас');
    expect(within(block).getAllByRole('link').map((link) => link.getAttribute('href'))).toEqual(['/contracts?focus=3', '/invoices?focus=4']);
    expect(within(block).getByText('S-4').closest('li')).toHaveTextContent('Оплату проверяем');
  });

  it('непрочитанное от менеджера: строка действия, счётчик на «Написать», «ничего не нужно» нет', async () => {
    signedIn();
    mockHome({
      unread: 2,
      contact: { name: 'Анна Тестова', phone: null },
      actions: [action({ kind: 'messages_unread', id: null, number: null, count: 2 })],
    });
    renderApp('/');
    const list = await screen.findByRole('list', { name: 'Что от вас нужно' });
    const row = within(list).getAllByRole('listitem')[0];
    expect(row).toHaveTextContent('Новых сообщений от менеджера: 2');
    expect(within(row).getByRole('link', { name: /^Ответить/ })).toHaveAttribute('href', '/messages');
    expect(screen.queryByText('Сейчас от вас ничего не нужно')).not.toBeInTheDocument();
    const card = screen.getByRole('region', { name: 'Ваш менеджер' });
    expect(within(card).getByRole('link', { name: 'Написать 2' })).toHaveAttribute('href', '/messages');
  });

  it('наблюдатель с непрочитанным: действия нет, кнопки «Написать» нет (счётчик — в меню «Сообщения»)', async () => {
    signedIn('viewer');
    mockHome({ can_act: false, unread: 1, contact: { name: 'Анна Тестова', phone: null } });
    renderApp('/');
    await screen.findByText(i18n.getFixedT('uz')('home.viewer.title'));
    expect(screen.queryByRole('list', { name: i18n.getFixedT('uz')('home.actionsLabel') })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: `${i18n.getFixedT('uz')('home.contact.write')} 1` })).not.toBeInTheDocument();
  });
});

describe('длинная тема не прячет сумму, число позиций и срок', () => {
  const LONG = `${'Проба 62 (вторая проба, условия из настроек): шайбы пружинные M12 — 500 шт, '.repeat(3)}доставка до площадки`.slice(0, 200);

  it('сумма, позиции и срок — отдельными строками, обрезается только тема (в моке длинная тема у проекта «Чирчик»)', async () => {
    signedIn();
    mockHome({
      actions: [
        action({
          kind: 'invoice_pay', id: 9, number: 'INV-9', subject: LONG, lines_count: 3,
          amount: { amount: '36400.00', currency: 'UZS' }, due_date: '2030-01-01',
        }),
      ],
    });
    renderApp('/');
    const list = await screen.findByRole('list', { name: 'Что от вас нужно' });
    const row = within(list).getByText('INV-9').closest('li') as HTMLElement;
    const subject = within(row).getByText(LONG);
    expect(subject.className).toMatch(/line-clamp-3/); // на телефоне три строки
    expect(subject.className).toMatch(/sm:line-clamp-2/); // на десктопе две
    const facts = within(row).getByText(/36\s?400/);
    expect(facts.className).not.toMatch(/line-clamp/); // сумма и позиции не обрезаются
    expect(facts).toHaveTextContent('3');
    expect(row).toHaveTextContent('2030');
  });

  it('наблюдатель: вместо кнопки «Написать» то же объяснение, что на странице сообщений', async () => {
    signedIn('viewer');
    mockHome({ can_act: false, contact: { name: 'Анна Тестова', phone: null } });
    renderApp('/');
    const card = await screen.findByRole('region', { name: i18n.getFixedT('uz')('home.contact.title') });
    expect(within(card).queryByRole('link')).not.toBeInTheDocument(); // нет ссылки на /messages: тупика нет
    expect(card.querySelector('span.text-sm.text-muted-foreground')?.textContent).toMatch(/\S/); // есть объяснение
    expect(screen.queryByRole('link', { name: i18n.getFixedT('uz')('home.contact.write') })).not.toBeInTheDocument();
  });
});
