import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';

import { setMockLegal } from '@/mocks/handlers';
import { portalServer } from '@/mocks/server';
import { renderApp, signedIn } from '@/test/render';
import { expectNoAxeViolations } from '@/test/screens';

/**
 * ДК-1, ДК-2 · документ по ссылке из письма (`/d/<токен>`): гость видит один документ и ничего от кабинета; отозванная,
 * просроченная и неизвестная ссылки показывают только причину; любое действие — диалог кода на адрес получателя, код — вход:
 * после него действие выполняется само (оферта и политика — между кодом и действием); вошедший контакт кода не видит;
 * права не шире контакта.
 */
const LIVE = 'live-token-0123456789';
const VIEWER = 'viewer-token-0123456789';
const FOREIGN = 'foreign-token-0123456789';
const open = (token = LIVE) => renderApp(`/d/${token}`);
const quoteHeading = () => screen.findByRole('heading', { level: 1, name: 'Коммерческое предложение QT-0118' });

describe('документ по ссылке: адрес не контакт компании (В-1)', () => {
  it('гость видит документ и PDF; действий, «Открыть кабинет» и строки про код нет — одна нейтральная строка', async () => {
    open('nocontact-token-0123456789');
    await quoteHeading();
    expect(screen.getByRole('button', { name: 'Скачать PDF: предложение QT-0118' })).toBeEnabled();
    expect(screen.getByText('Чтобы ответить по документу — напишите отправителю')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Принять|Вернуть|Задать вопрос|Открыть кабинет/ })).not.toBeInTheDocument();
    expect(screen.queryByText(/Любое действие — после кода/)).not.toBeInTheDocument();
    await expectNoAxeViolations();
  });
});

describe('документ по ссылке: контакт без входа в кабинет (CLIENT-TRUTH-2)', () => {
  it('контакт есть, кабинета нет: «Открыть кабинет» и строки про код не видно, одна нейтральная строка', async () => {
    open('nocabinet-token-0123456789');
    await quoteHeading();
    expect(screen.getByRole('button', { name: 'Скачать PDF: предложение QT-0118' })).toBeEnabled();
    expect(screen.getByText('Чтобы ответить по документу — напишите отправителю')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Открыть кабинет/ })).not.toBeInTheDocument();
    expect(screen.queryByText(/Любое действие — после кода/)).not.toBeInTheDocument();
    await expectNoAxeViolations();
  });

  it('контакт с кабинетом: «Открыть кабинет» на месте', async () => {
    open();
    await quoteHeading();
    expect(await screen.findByRole('button', { name: 'Открыть кабинет' })).toBeEnabled();
  });
});

describe('документ по ссылке: гость', () => {
  it('видит один документ — состав, факты, «Скачать PDF» — и ни одного раздела кабинета', async () => {
    const seen: string[] = [];
    portalServer.events.on('request:start', ({ request }) => void seen.push(new URL(request.url).pathname));
    open();

    await quoteHeading();
    expect(screen.getByText('ООО «РейлТех»')).toBeInTheDocument();
    expect(screen.getByText('ООО «Восток Транс»')).toBeInTheDocument();
    expect(screen.getAllByText(/с НДС/).length).toBeGreaterThan(0);
    expect(screen.getByText(/Вы смотрите один документ, присланный на p\*\*\*@vostok-trans\.uz/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Скачать PDF: предложение QT-0118' })).toBeEnabled();
    expect(screen.getByText(/Любое действие — после кода, который придёт на p\*\*\*@vostok-trans\.uz/)).toBeInTheDocument();
    expect(screen.queryByRole('navigation', { name: 'Разделы кабинета' })).not.toBeInTheDocument();
    expect(seen.some((path) => /\/(me|quotes|requests|company|contracts)$/.test(path))).toBe(false);
    await expectNoAxeViolations();
  });

  it('PDF скачивается по токену из тела запроса', async () => {
    const user = userEvent.setup();
    const bodies: unknown[] = [];
    portalServer.events.on('request:start', async ({ request }) => {
      if (request.url.endsWith('/doc-links/pdf')) bodies.push(await request.clone().json());
    });
    vi.mocked(window.URL.createObjectURL).mockClear();
    open();
    await quoteHeading();

    await user.click(screen.getByRole('button', { name: 'Скачать PDF: предложение QT-0118' }));

    await waitFor(() => expect(window.URL.createObjectURL).toHaveBeenCalledTimes(1));
    expect(bodies).toEqual([{ token: LIVE }]);
  });

  it.each([
    ['revoked-token-0123456789', 'Ссылка отозвана'],
    ['expired-token-0123456789', 'Срок ссылки истёк'],
    ['superseded-token-0123456789', 'Есть новая версия предложения'],
    ['unknown-token-0123456789', 'Ссылка не найдена'],
  ])('%s: только причина, ни документа, ни действий', async (token, title) => {
    open(token);

    expect(await screen.findByRole('heading', { level: 1, name: title })).toBeInTheDocument();
    expect(screen.queryByText('ООО «РейлТех»')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Принять предложение' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Скачать PDF/ })).not.toBeInTheDocument();
    await expectNoAxeViolations();
  });

  it('ссылку отозвали на открытой странице: вместо документа и ошибок — одно состояние (WAY-OUT-3)', async () => {
    const user = userEvent.setup();
    open();
    await quoteHeading();
    const revoked = () => HttpResponse.json({ detail: 'DOC_LINK_REVOKED', code: 'DOC_LINK_REVOKED' }, { status: 410 });
    portalServer.use(http.post('*/doc-links/open', revoked), http.post('*/doc-links/code', revoked));

    await user.click(screen.getByRole('button', { name: 'Принять предложение' }));

    expect(await screen.findByRole('heading', { level: 1, name: 'Ссылка отозвана' })).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.queryByText('ООО «РейлТех»')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Принять|Отправить ещё раз|Скачать PDF/ })).not.toBeInTheDocument();
    await expectNoAxeViolations();
  });

  it('принять: один диалог кода, верный код открывает сессию и принимает КП без повторного нажатия', async () => {
    const user = userEvent.setup();
    const calls: string[] = [];
    portalServer.events.on('request:start', ({ request }) => void calls.push(new URL(request.url).pathname.split('/doc-links/')[1] ?? ''));
    open();
    await quoteHeading();

    await user.click(screen.getByRole('button', { name: 'Принять предложение' }));
    const dialog = await screen.findByRole('dialog', { name: 'Подтвердите, что это вы' });
    expect(await within(dialog).findByText(/Код передан на p\*\*\*@vostok-trans\.uz\. Он действует 10 минут\./)).toBeInTheDocument();
    // адрес нельзя ввести или изменить
    expect(within(dialog).queryByRole('textbox', { name: /почт|e-?mail|адрес/i })).not.toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: /Отправить ещё раз через 0:4\d/ })).toBeDisabled();

    await user.type(within(dialog).getByLabelText('Код из письма'), '000000');
    await user.click(within(dialog).getByRole('button', { name: 'Принять предложение' }));
    expect(await within(dialog).findByText(/Код неверный или устарел/)).toBeInTheDocument();
    expect(calls).not.toContain('act');

    await user.clear(within(dialog).getByLabelText('Код из письма'));
    await user.type(within(dialog).getByLabelText('Код из письма'), '123456');
    await user.click(within(dialog).getByRole('button', { name: 'Принять предложение' }));

    expect(await screen.findByText('Предложение принято. Договор появится в вашем кабинете.')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    // код → вход → действие: ровно по одному запросу, без второго кода
    expect(calls.filter((path) => path === 'code')).toHaveLength(1);
    expect(calls.filter((path) => path === 'verify')).toHaveLength(2);
    expect(calls.filter((path) => path === 'act')).toHaveLength(1);
    expect(screen.getByText(/Вы вошли как/)).toBeInTheDocument();
  });

  it('Telegram привязан: диалог говорит «на почту и в Telegram» и не отсылает к «Спаму»; без него — как прежде', async () => {
    const user = userEvent.setup();
    open('tg-token-0123456789');
    await user.click(await screen.findByRole('button', { name: 'Принять предложение' }));
    const dialog = await screen.findByRole('dialog', { name: 'Подтвердите, что это вы' });
    expect(await within(dialog).findByText(/Код передан на p\*\*\*@vostok-trans\.uz и в Telegram\. Он действует 10 минут\./)).toBeInTheDocument();
    expect(within(dialog).getByLabelText('Код из письма или Telegram')).toBeInTheDocument();
    expect(within(dialog).getByText('Не пришло на почту? Код есть и в Telegram.')).toBeInTheDocument();
    expect(within(dialog).queryByText(/Спам/)).not.toBeInTheDocument();
    await expectNoAxeViolations();
  });

  it('Telegram не привязан: код только на почту, подсказка про «Спам» остаётся', async () => {
    const user = userEvent.setup();
    open();
    await user.click(await screen.findByRole('button', { name: 'Принять предложение' }));
    const dialog = await screen.findByRole('dialog', { name: 'Подтвердите, что это вы' });
    expect(await within(dialog).findByText(/Код передан на p\*\*\*@vostok-trans\.uz\. Он действует/)).toBeInTheDocument();
    expect(within(dialog).queryByText(/Telegram/)).not.toBeInTheDocument();
    expect(within(dialog).getByText('Не пришло? Проверьте «Спам».')).toBeInTheDocument();
  });

  it('пять неверных кодов подряд: код больше не действует, нужен новый', async () => {
    const user = userEvent.setup();
    open();
    await quoteHeading();
    await user.click(screen.getByRole('button', { name: 'Принять предложение' }));
    const dialog = await screen.findByRole('dialog', { name: 'Подтвердите, что это вы' });

    await user.type(await within(dialog).findByLabelText('Код из письма'), '111111');
    await user.click(within(dialog).getByRole('button', { name: 'Принять предложение' }));

    expect(await within(dialog).findByText(/Пять неверных кодов подряд/)).toBeInTheDocument();
  });

  it('вернуть с замечаниями: без текста не уходит; с текстом и кодом — «возвращено»', async () => {
    const user = userEvent.setup();
    open();
    await quoteHeading();
    await user.click(screen.getByRole('button', { name: 'Вернуть с замечаниями' }));
    const dialog = await screen.findByRole('dialog', { name: 'Подтвердите, что это вы' });

    await user.type(await within(dialog).findByLabelText('Код из письма'), '123456');
    await user.click(within(dialog).getByRole('button', { name: 'Вернуть с замечаниями' }));
    expect(await within(dialog).findByText(/Укажите причину/)).toBeInTheDocument();

    await user.type(within(dialog).getByLabelText('Что нужно исправить?'), 'Срок поставки велик');
    await user.click(within(dialog).getByRole('button', { name: 'Вернуть с замечаниями' }));

    expect(await screen.findByText('Предложение отклонено с замечаниями.')).toBeInTheDocument();
  });

  it('при первом входе между кодом и действием — оферта и политика; после «Принимаю» действие выполняется само', async () => {
    setMockLegal({ published: true, accepted: false });
    const user = userEvent.setup();
    open();
    await quoteHeading();
    await user.click(screen.getByRole('button', { name: 'Принять предложение' }));
    const dialog = await screen.findByRole('dialog', { name: 'Подтвердите, что это вы' });
    expect(within(dialog).getByText(/примете условия использования и политику/)).toBeInTheDocument();
    await user.type(await within(dialog).findByLabelText('Код из письма'), '123456');
    await user.click(within(dialog).getByRole('button', { name: 'Принять предложение' }));

    expect(await screen.findByRole('heading', { level: 1, name: 'Условия работы в кабинете' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Принимаю' }));

    expect(await screen.findByText('Предложение принято. Договор появится в вашем кабинете.')).toBeInTheDocument();
  });

  it('гость без акцепта (/me закрыт): оферта и политика принимаются, затем действие выполняется само', async () => {
    setMockLegal({ published: true, accepted: false });
    const user = userEvent.setup();
    open('guestonly-token-0123456789');
    await quoteHeading();
    await user.click(screen.getByRole('button', { name: 'Принять предложение' }));
    const dialog = await screen.findByRole('dialog', { name: 'Подтвердите, что это вы' });
    await user.type(await within(dialog).findByLabelText('Код из письма'), '123456');
    await user.click(within(dialog).getByRole('button', { name: 'Принять предложение' }));

    expect(await screen.findByRole('heading', { level: 1, name: 'Условия работы в кабинете' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Принимаю' }));

    expect(await screen.findByText(/Предложение принято\./)).toBeInTheDocument();
  });

  it('«Открыть кабинет»: тот же диалог кода, после него — свой кабинет', async () => {
    const user = userEvent.setup();
    const { router } = open();
    await quoteHeading();

    await user.click(screen.getByRole('button', { name: 'Открыть кабинет' }));
    const dialog = await screen.findByRole('dialog', { name: 'Подтвердите, что это вы' });
    await user.type(await within(dialog).findByLabelText('Код из письма'), '123456');
    await user.click(within(dialog).getByRole('button', { name: 'Открыть кабинет' }));

    await waitFor(() => expect(router.state.location.pathname).not.toMatch(/^\/d\//));
  });

  it('контакт без права решать: кнопки решения неактивны, причина написана рядом', async () => {
    open(VIEWER);
    await quoteHeading();

    for (const name of ['Принять предложение', 'Вернуть с замечаниями', 'Задать вопрос']) {
      expect(screen.getByRole('button', { name })).toBeDisabled();
    }
    expect(screen.getByText(/нет права принимать решения/)).toBeInTheDocument();
    await expectNoAxeViolations();
  });
});

describe('документ по ссылке: КП закрыто вместе с заявкой (ЛХ-2)', () => {
  it('клиент читает «Заявка закрыта» словами, а не ключ перевода; кнопок решения нет', async () => {
    open('closed-token-0123456789');
    await quoteHeading();

    expect(await screen.findByText('Заявка закрыта. Если вопрос актуален — напишите нам.')).toBeInTheDocument();
    expect(screen.queryByText(/docLink\.state/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Принять|Вернуть/ })).not.toBeInTheDocument();
    await expectNoAxeViolations();
  });
});

describe('документ по ссылке: принятое КП (CLIENT-TRUTH F4)', () => {
  it('без входа, но контакт приглашён: договор появится в его кабинете', async () => {
    open('done-token-0123456789');
    await quoteHeading();

    expect(await screen.findByText('Предложение принято. Договор появится в вашем кабинете.')).toBeInTheDocument();
  });

  it('вошедший контакт: договор появится в его кабинете', async () => {
    signedIn();
    open('done-token-0123456789');
    await quoteHeading();

    expect(await screen.findByText('Предложение принято. Договор появится в вашем кабинете.')).toBeInTheDocument();
  });
});

describe('документ по ссылке: клиент, которого в кабинет не звали (GUEST-TRUTH)', () => {
  it('ответить по коду можно, «Открыть кабинет» не предлагается', async () => {
    open('guestonly-token-0123456789');
    await quoteHeading();

    expect(await screen.findByRole('button', { name: 'Принять предложение' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: 'Открыть кабинет' })).not.toBeInTheDocument();
    expect(screen.getByText(/Любое действие — после кода/)).toBeInTheDocument();
    await expectNoAxeViolations();
  });

  it('после кода сессия есть, но договор «в кабинете» не обещаем — придёт ссылкой на почту', async () => {
    signedIn();
    open('guestonly-done-token-0123456789');
    await quoteHeading();

    expect(await screen.findByText('Предложение принято. Договор придёт ссылкой на вашу почту.')).toBeInTheDocument();
    expect(screen.queryByText(/появится в вашем кабинете/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Открыть кабинет' })).not.toBeInTheDocument();
  });

  it('после перезагрузки гость без имени: «Вы вошли — код не нужен», без пустого имени и тире', async () => {
    signedIn();
    open('guestonly-token-0123456789');
    await quoteHeading();

    expect(await screen.findByText('Вы вошли — код не нужен.')).toBeInTheDocument();
    expect(screen.queryByText(/Вы вошли как\s*—/)).not.toBeInTheDocument();
  });

  it('вошедшему без кабинета диалог принятия не обещает кабинет', async () => {
    signedIn();
    const user = userEvent.setup();
    open('guestonly-token-0123456789');
    await quoteHeading();

    await user.click(await screen.findByRole('button', { name: 'Принять предложение' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/Договор придёт ссылкой на вашу почту/)).toBeInTheDocument();
    expect(within(dialog).queryByText(/появится в вашем кабинете/)).not.toBeInTheDocument();
  });
});

describe('документ по ссылке: вошедший контакт', () => {
  it('код не нужен: вопрос уходит текстом, принять — после подтверждения', async () => {
    signedIn();
    const user = userEvent.setup();
    const calls: string[] = [];
    portalServer.events.on('request:start', ({ request }) => void calls.push(new URL(request.url).pathname.split('/doc-links/')[1] ?? ''));
    open();
    await quoteHeading();
    expect(await screen.findByText(/Вы вошли как .+ — код не нужен/)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Задать вопрос' }));
    let dialog = await screen.findByRole('dialog', { name: 'Задать вопрос' });
    expect(within(dialog).queryByLabelText('Код из письма')).not.toBeInTheDocument();
    await user.type(within(dialog).getByLabelText('Ваш вопрос'), 'Есть ли скидка?');
    await user.click(within(dialog).getByRole('button', { name: 'Задать вопрос' }));
    expect(await screen.findByText('Вопрос отправлен менеджеру')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: 'Принять предложение' }));
    dialog = await screen.findByRole('dialog', { name: 'Принять предложение?' });
    await user.click(within(dialog).getByRole('button', { name: 'Принять предложение' }));

    expect(await screen.findByText('Предложение принято. Договор появится в вашем кабинете.')).toBeInTheDocument();
    expect(calls).not.toContain('code');
    expect(calls).not.toContain('verify');
  });

  it('сессия другой компании — гостевой вид и «Выйти»: действий нет', async () => {
    signedIn();
    const user = userEvent.setup();
    open(FOREIGN);

    expect(await screen.findByText('Вы вошли в другой кабинет')).toBeInTheDocument();
    for (const name of ['Принять предложение', 'Вернуть с замечаниями', 'Задать вопрос', 'Открыть кабинет']) {
      expect(screen.getByRole('button', { name })).toBeDisabled();
    }
    expect(screen.getByRole('button', { name: 'Выйти' })).toBeEnabled();
    await user.click(screen.getByRole('button', { name: 'Выйти' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Принять предложение' })).toBeEnabled());
  });

  it('контакт без права действовать (сессия viewer, интерфейс на узбекском): кнопки неактивны с причиной', async () => {
    signedIn('viewer');
    open(VIEWER);

    expect(await screen.findByText(/qaror qabul qiliş huquqi yöq/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Taklifni qabul qiliş' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Savol beriş' })).toBeDisabled();
  });
});
