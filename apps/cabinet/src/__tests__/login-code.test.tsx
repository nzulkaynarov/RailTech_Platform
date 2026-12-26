import { act, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { axe } from 'vitest-axe';

import { portalServer } from '@/mocks/server';
import { codeDigits, secondsLeft } from '@/pages/auth/loginCode';
import { renderApp } from '@/test/render';
import { captureBody } from '@/test/screens';

/**
 * B-MAIL-1: вход по коду из письма. Письмо может идти несколько минут, ссылка — открыться на другом устройстве;
 * код вводится на экране «Мы отправили письмо» или «Вход по коду» (приглашение), «Отправить ещё раз» — через 60 с.
 */

async function sendLetter(user: ReturnType<typeof userEvent.setup>, address = 'a.karimov@toshlog.example') {
  renderApp('/login');
  await user.type(await screen.findByLabelText('E-mail'), address);
  await user.click(screen.getByRole('button', { name: 'Получить код' }));
  return screen.findByRole('heading', { level: 1, name: 'Проверьте почту' });
}

function codeForm() {
  return screen.getByRole('form', { name: 'Вход по коду из письма' });
}

describe('вход по коду из письма', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it('код из письма: POST /auth/code {email, code} → сессия → кабинет', async () => {
    const user = userEvent.setup();
    const body = captureBody('/auth/code');
    await sendLetter(user);

    const field = within(codeForm()).getByLabelText('Цифра 1');
    expect(field).toHaveAttribute('autocomplete', 'one-time-code');
    expect(field).toHaveAttribute('inputmode', 'numeric');
    await user.type(field, '42 91 73');
    expect(within(codeForm()).getAllByLabelText(/^Цифра \d$/).map((cell) => (cell as HTMLInputElement).value)).toEqual([
      '4', '2', '9', '1', '7', '3',
    ]);
    await user.click(within(codeForm()).getByRole('button', { name: 'Войти' }));

    expect(await screen.findByRole('heading', { level: 1, name: 'Что от вас нужно' })).toBeInTheDocument();
    expect(body.current).toEqual({ email: 'a.karimov@toshlog.example', code: '429173' });
  });

  it('неверный код — понятный текст, поле остаётся', async () => {
    const user = userEvent.setup();
    await sendLetter(user);
    await user.type(within(codeForm()).getByLabelText('Цифра 1'), '000000');
    await user.click(within(codeForm()).getByRole('button', { name: 'Войти' }));

    expect(
      await within(codeForm()).findByText('Код неверный или устарел. Проверьте письмо или отправьте новый код.'),
    ).toBeInTheDocument();
    const first = within(codeForm()).getByLabelText('Цифра 1');
    expect(first).toHaveAttribute('aria-invalid', 'true');
    // ячейки пустые, фокус в первой: новый код набирается сразу
    expect(within(codeForm()).getAllByLabelText(/^Цифра \d$/).map((cell) => (cell as HTMLInputElement).value)).toEqual([
      '', '', '', '', '', '',
    ]);
    expect(first).toHaveFocus();
  });

  it('«Клиентам» и «Партнёрам» на входе переносят введённую почту в форму заявки', async () => {
    const user = userEvent.setup();
    renderApp('/login');
    await user.type(await screen.findByLabelText('E-mail'), 'new.buyer@firm.example');
    expect(screen.getByRole('link', { name: 'Клиентам' })).toHaveAttribute(
      'href',
      '/new-client?email=new.buyer%40firm.example',
    );
    expect(screen.getByRole('link', { name: 'Партнёрам' })).toHaveAttribute(
      'href',
      '/become-partner?email=new.buyer%40firm.example',
    );
  });

  it('вставка целого кода заполняет все ячейки, Backspace возвращается назад', async () => {
    const user = userEvent.setup();
    await sendLetter(user);
    const first = within(codeForm()).getByLabelText('Цифра 1');
    await user.click(first);
    await user.paste('Код: 429 173');
    const cells = () => within(codeForm()).getAllByLabelText(/^Цифра \d$/).map((cell) => (cell as HTMLInputElement).value);
    expect(cells()).toEqual(['4', '2', '9', '1', '7', '3']);
    expect(within(codeForm()).getByRole('button', { name: 'Войти' })).toBeEnabled();
    await user.keyboard('{Backspace}');
    expect(cells()).toEqual(['4', '2', '9', '1', '7', '']);
    await user.keyboard('{Backspace}');
    expect(cells()).toEqual(['4', '2', '9', '1', '', '']);
    await user.keyboard('{Backspace}');
    expect(cells()).toEqual(['4', '2', '9', '', '', '']);
  });

  it('правка цифры в середине: Backspace стирает только свою ячейку, новая цифра заменяет', async () => {
    const user = userEvent.setup();
    await sendLetter(user);
    await user.click(within(codeForm()).getByLabelText('Цифра 1'));
    await user.paste('345678');
    const cells = () => within(codeForm()).getAllByLabelText(/^Цифра \d$/).map((cell) => (cell as HTMLInputElement).value);
    await user.click(within(codeForm()).getByLabelText('Цифра 3'));
    await user.keyboard('{Backspace}');
    expect(cells()).toEqual(['3', '4', '', '6', '7', '8']);
    expect(within(codeForm()).getByRole('button', { name: 'Войти' })).toBeDisabled();
    await user.keyboard('0');
    expect(cells()).toEqual(['3', '4', '0', '6', '7', '8']);
    await user.click(within(codeForm()).getByLabelText('Цифра 4'));
    await user.keyboard('9');
    expect(cells()).toEqual(['3', '4', '0', '9', '7', '8']);
    expect(within(codeForm()).getByRole('button', { name: 'Войти' })).toBeEnabled();
  });

  it('пять неверных подряд — блок со своим текстом, не общий «лимит входа»', async () => {
    const user = userEvent.setup();
    await sendLetter(user);
    await user.type(within(codeForm()).getByLabelText('Цифра 1'), '111111');
    await user.click(within(codeForm()).getByRole('button', { name: 'Войти' }));

    expect(
      await within(codeForm()).findByText(
        'Пять неверных кодов подряд — этот код больше не действует. Нажмите «Отправить ещё раз», чтобы получить новый.',
      ),
    ).toBeInTheDocument();
  });

  it('дневная граница неверных кодов — совет войти по ссылке из письма, а не «отправить ещё раз»', async () => {
    const user = userEvent.setup();
    portalServer.use(http.post('*/api/portal/v1/auth/code', () => HttpResponse.json({ detail: 'LOGIN_CODE_DAY_LIMIT' }, { status: 429 })));
    await sendLetter(user);
    await user.type(within(codeForm()).getByLabelText('Цифра 1'), '222222');
    await user.click(within(codeForm()).getByRole('button', { name: 'Войти' }));

    expect(
      await within(codeForm()).findByText(
        'Сегодня неверных кодов было слишком много — вход кодом закрыт до завтра. Войдите по ссылке из письма.',
      ),
    ).toBeInTheDocument();
  });

  it('«Отправить ещё раз» доступна через 60 с, отправляет новое письмо и снова ждёт 60 с', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const requests: unknown[] = [];
    portalServer.events.on('request:start', async ({ request }) => {
      if (request.url.endsWith('/auth/magic-link')) requests.push(await request.clone().json());
    });
    await sendLetter(user);

    expect(screen.getByText(/Отправить код ещё раз — через \d:\d\d\./)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Отправить код ещё раз' })).not.toBeInTheDocument();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(61_000);
    });
    const ready = screen.getByRole('button', { name: 'Отправить код ещё раз' });
    expect(ready).toBeEnabled();
    // кнопка и «Или нажмите ссылку в письме.» — на разных строках, не сливаются в одну фразу
    expect(ready.nextElementSibling?.tagName).toBe('BR');
    await user.click(ready);

    expect(
      await screen.findByText('Если адрес есть среди контактов, новое письмо уже в пути. Код из прежнего больше не действует.'),
    ).toBeInTheDocument();
    expect(screen.getByText(/Отправить код ещё раз — через \d:\d\d\./)).toBeInTheDocument();
    expect(requests).toEqual([{ email: 'a.karimov@toshlog.example' }, { email: 'a.karimov@toshlog.example' }]);
    portalServer.events.removeAllListeners();
  });

  it('«Письма нет?»: два запроса, почта переносится в форму', async () => {
    const user = userEvent.setup();
    await sendLetter(user, 'new.person@example.com');
    expect(screen.getByRole('heading', { level: 2, name: 'Письма нет?' })).toBeInTheDocument();
    expect(screen.getByText('Оставьте заявку — почту мы уже запомнили. Менеджер ответит вам.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Я покупаю — клиентам' })).toHaveAttribute('href', '/new-client?email=new.person%40example.com');
    expect(screen.getByRole('link', { name: 'Я поставляю — партнёрам' })).toHaveAttribute('href', '/become-partner?email=new.person%40example.com');
    expect(screen.getByText(/Или нажмите ссылку в письме\./)).toBeInTheDocument();
  });

  it('«Уже есть код из письма?» — вход по коду приглашения без нового письма', async () => {
    const user = userEvent.setup();
    let letters = 0;
    portalServer.use(
      http.post('*/api/portal/v1/auth/magic-link', () => {
        letters += 1;
        return new HttpResponse(null, { status: 200 });
      }),
    );
    const { router } = renderApp('/login');
    await user.type(await screen.findByLabelText('E-mail'), 'n.saidova@toshlog.example');
    await user.click(screen.getByRole('link', { name: 'Уже есть код из письма? Войти по коду' }));

    expect(await screen.findByRole('heading', { level: 1, name: 'Вход по коду' })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/login/code');
    expect(within(codeForm()).getByLabelText('E-mail')).toHaveValue('n.saidova@toshlog.example');
    expect(screen.getByRole('button', { name: 'Отправить код ещё раз' })).toBeEnabled();
    await user.type(within(codeForm()).getByLabelText('Цифра 1'), '734002');
    await user.click(within(codeForm()).getByRole('button', { name: 'Войти' }));
    expect(await screen.findByRole('heading', { level: 1, name: 'Что от вас нужно' })).toBeInTheDocument();
    expect(letters).toBe(0);
  });

  it('axe: «Мы отправили письмо» с ошибкой кода без нарушений', async () => {
    const user = userEvent.setup();
    await sendLetter(user);
    await user.type(within(codeForm()).getByLabelText('Цифра 1'), '000000');
    await user.click(within(codeForm()).getByRole('button', { name: 'Войти' }));
    await within(codeForm()).findByText(/Код неверный/);
    expect((await axe(document.body)).violations).toEqual([]);
  });

  it('хелперы: только цифры, не больше шести; таймер считает вниз до нуля', () => {
    expect(codeDigits('Код: 12-34 56 7')).toBe('123456');
    expect(secondsLeft(0, 0)).toBe(60);
    expect(secondsLeft(0, 59_001)).toBe(1);
    expect(secondsLeft(0, 60_000)).toBe(0);
  });
});
