import { configure, getConfig, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';

import { MOCK_MIN_FILL_SECONDS, mockCrmForm } from '@/mocks/crmForm';
import { portalServer } from '@/mocks/server';
import { renderApp } from '@/test/render';
import { expectNoAxeViolations, heading } from '@/test/screens';

/**
 * «Я новый клиент» (M2-CAB-03): форма → `POST {VITE_CRM_URL}/api/v1/leads/web` (мок CRM — MSW,
 * src/mocks/crmForm.ts). Тексты — настоящий ru.json.
 */
type User = ReturnType<typeof userEvent.setup>;
const RETRY_TIMEOUT = (MOCK_MIN_FILL_SECONDS + 2) * 1000;

async function openForm() {
  const user = userEvent.setup();
  const view = renderApp('/new-client');
  await heading('Я новый клиент');
  // Кнопка активна, когда токен формы получен.
  await waitFor(() => expect(screen.getByRole('button', { name: 'Отправить заявку' })).toBeEnabled());
  return { user, ...view };
}

async function fill(
  user: User,
  { name = 'Алишер', phone = '+998 90 123 45 67', email = 'a@rail.uz', text = 'Нужна интеграция POS', consent = true } = {},
) {
  if (name) await user.type(screen.getByLabelText('Как к вам обращаться'), name);
  if (phone) await user.type(screen.getByLabelText('Телефон (необязательно)'), phone);
  if (email) await user.type(screen.getByLabelText('E-mail'), email);
  if (text) await user.type(screen.getByLabelText('Что нужно'), text);
  if (consent) await user.click(screen.getByRole('checkbox', { name: /Даю согласие/ }));
}

function crmFails(reason: string, status = 422, field: string | null = null) {
  portalServer.use(
    http.post('*/api/v1/leads/web', () =>
      HttpResponse.json({ code: status === 429 ? 'rate_limited' : 'validation_failed', message: reason, details: { reason, field } }, { status }),
    ),
  );
}

// Отправка — несколько запросов к моку подряд; под параллельной нагрузкой дольше 1 с по умолчанию.
const defaultTimeout = getConfig().asyncUtilTimeout;
beforeAll(() => configure({ asyncUtilTimeout: 5000 }));
afterAll(() => configure({ asyncUtilTimeout: defaultTimeout }));

afterEach(() => {
  vi.unstubAllEnvs();
});

describe('«Я новый клиент»: форма запроса → лид CRM', () => {
  it('успех на почту: тело по контракту CRM, экран «Спасибо» только с текстом, без кнопок', async () => {
    const { user } = await openForm();
    await user.type(screen.getByLabelText('Компания (необязательно)'), 'ООО Профиль');
    await fill(user);
    await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));

    expect(await heading('Спасибо! Заявка отправлена')).toBeInTheDocument();
    expect(screen.getByText('Ответим на a@rail.uz.')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /Telegram/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Telegram/ })).not.toBeInTheDocument();
    expect(screen.queryByText(/рабочее время/)).not.toBeInTheDocument();

    expect(mockCrmForm().tokenRequests).toBe(1);
    expect(mockCrmForm().submissions).toEqual([
      {
        name: 'Алишер',
        company: 'ООО Профиль',
        phone: '+998 90 123 45 67',
        email: 'a@rail.uz',
        reply_to: 'email',
        text: 'Нужна интеграция POS',
        language: 'ru',
        consent: true,
        form_token: 'mock-form-1',
        website: null,
        form: 'cabinet_request',
        page: '/',
        referrer: null,
        utm: null,
        landing_language: 'ru',
      },
    ]);
    await expectNoAxeViolations();
  });

  it('согласие обязательно: без галочки запрос не уходит, поле помечено', async () => {
    const { user } = await openForm();
    await fill(user, { consent: false });
    await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));

    expect(
      await screen.findByText('Без согласия на обработку персональных данных мы не сможем ответить на заявку.'),
    ).toBeInTheDocument();
    const checkbox = screen.getByRole('checkbox', { name: /Даю согласие/ });
    expect(checkbox).toHaveAttribute('aria-invalid', 'true');
    expect(checkbox).toHaveFocus();
    expect(mockCrmForm().submissions).toEqual([]);
    await expectNoAxeViolations();

    // Галочка снимает ошибку, и запрос уходит.
    await user.click(checkbox);
    expect(screen.queryByText(/Без согласия/)).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));
    expect(await heading('Спасибо! Заявка отправлена')).toBeInTheDocument();
    // «Что дальше»: номер заявки; срок ответа клиенту не называем, даже если CRM его прислала.
    expect(screen.getByText('L-1001')).toBeInTheDocument();
    expect(screen.queryByText(/минут/)).not.toBeInTheDocument();
    expect(screen.getByText(/Ответим на a@rail\.uz/)).toBeInTheDocument();
  });

  it('e-mail обязателен: пустой — ошибка у поля «E-mail», телефон можно не заполнять', async () => {
    const { user } = await openForm();
    await fill(user, { email: '', phone: '' });
    await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));
    expect(await screen.findByText('Укажите e-mail.')).toBeInTheDocument();
    const email = screen.getByLabelText('E-mail');
    expect(email).toHaveAttribute('aria-invalid', 'true');
    expect(email).toHaveFocus();
    expect(screen.getByLabelText('Телефон (необязательно)')).not.toHaveAttribute('aria-invalid');
    expect(mockCrmForm().submissions).toEqual([]);

    await user.type(email, 'a@rail.uz');
    await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));
    expect(await heading('Спасибо! Заявка отправлена')).toBeInTheDocument();
    expect(mockCrmForm().submissions[0]).toMatchObject({ email: 'a@rail.uz', phone: null, reply_to: 'email' });
  });

  it.each([
    ['email_required', 'Укажите e-mail.', 'E-mail', { email: '' }],
    ['invalid_email', 'E-mail указан с ошибкой.', 'E-mail', { email: 'abc' }],
    ['invalid_phone', 'Номер не распознан — укажите его с кодом страны, например +998 90 123 45 67.', 'Телефон (необязательно)', { phone: '12345' }],
  ])('%s: текст ошибки стоит у своего поля и привязан к нему, общей плашки нет', async (_code, message, label, values) => {
    const { user } = await openForm();
    await fill(user, values);
    await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));
    const message_ = await screen.findByText(message);
    const input = screen.getByLabelText(label);
    expect(input).toHaveAttribute('aria-invalid', 'true');
    expect(input.getAttribute('aria-describedby')).toBe(message_.id);
    // Ошибка — в той же ячейке формы, что и поле, а не плашкой над кнопкой.
    expect(message_.parentElement).toBe(input.parentElement);
    expect(message_.closest('[role="alert"]')).toBe(message_);
    await expectNoAxeViolations();
  });

  it('под формой нет второй кнопки «Написать в Telegram»: выбор канала — единственный путь', async () => {
    await openForm();
    expect(screen.queryByRole('link', { name: 'Написать в Telegram' })).not.toBeInTheDocument();
    expect(screen.queryByText(/Удобнее переписываться/)).not.toBeInTheDocument();
  });

  it('«Куда прислать ответ»: группа с подписью, по умолчанию «На почту»', async () => {
    const { user } = await openForm();
    const group = screen.getByRole('group', { name: 'Куда прислать ответ' });
    expect(within(group).getByRole('radio', { name: 'На почту' })).toBeChecked();
    await user.click(within(group).getByRole('radio', { name: 'В Telegram' }));
    expect(within(group).getByRole('radio', { name: 'На почту' })).not.toBeChecked();
    await expectNoAxeViolations();
  });

  it('«В Telegram» и ссылка в ответе: кнопка «Открыть Telegram» ведёт на ссылку CRM', async () => {
    const { user } = await openForm();
    await fill(user);
    await user.click(screen.getByRole('radio', { name: 'В Telegram' }));
    await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));

    expect(await heading('Спасибо! Заявка отправлена')).toBeInTheDocument();
    expect(mockCrmForm().submissions[0].reply_to).toBe('telegram');
    expect(screen.getByText('Ответим в Telegram. Если не откроете бота — ответим на почту a@rail.uz.')).toBeInTheDocument();
    const open = screen.getByRole('link', { name: 'Открыть Telegram' });
    expect(open).toHaveAttribute('href', 'https://t.me/railtech_test_bot?start=lead_1001');
    expect(open).toHaveAttribute('target', '_blank');
    expect(window.location.href).not.toContain('lead_');
    await expectNoAxeViolations();
  });

  it('«В Telegram», но ссылки в ответе нет: экран как для почты, без ошибки и без кнопки', async () => {
    const { user } = await openForm();
    await fill(user, { text: 'Нужна интеграция #nolink' });
    await user.click(screen.getByRole('radio', { name: 'В Telegram' }));
    await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));

    expect(await heading('Спасибо! Заявка отправлена')).toBeInTheDocument();
    expect(screen.getByText('Ответим на a@rail.uz.')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /Telegram/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Telegram/ })).not.toBeInTheDocument();
  });

  it('чужая ссылка в ответе не становится кнопкой', async () => {
    portalServer.use(
      http.post('*/api/v1/leads/web', () =>
        HttpResponse.json({ lead_id: 5, request_number: 'L-0005', telegram_url: 'https://evil.example/x' }, { status: 202 }),
      ),
    );
    const { user } = await openForm();
    await fill(user);
    await user.click(screen.getByRole('radio', { name: 'В Telegram' }));
    await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));
    expect(await heading('Спасибо! Заявка отправлена')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Открыть Telegram' })).not.toBeInTheDocument();
  });

  it('honeypot: скрытое поле заполнил бот — ответ как обычно, CRM отбрасывает (lead_id null)', async () => {
    const { user } = await openForm();
    const trap = screen.getByLabelText('Не заполняйте это поле');
    expect(trap).toHaveAttribute('tabindex', '-1');
    expect(trap.closest('[aria-hidden="true"]')).not.toBeNull();
    await fill(user);
    await user.type(trap, 'http://spam.example');
    await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));

    expect(await heading('Спасибо! Заявка отправлена')).toBeInTheDocument();
    expect(mockCrmForm().submissions[0].website).toBe('http://spam.example');
  });

  it.each([
    ['form_too_fast', 'Нужна интеграция #fast', 'Форма отправлена слишком быстро — проверьте поля и отправьте ещё раз.'],
    [
      'rate_limited',
      'Нужна интеграция #limit',
      'Слишком много запросов с вашего адреса — попробуйте через час или напишите нам в Telegram.',
    ],
  ])('ошибка CRM %s → текст из словаря, форма остаётся', async (_code, text, message) => {
    const { user } = await openForm();
    await fill(user, { text });
    await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));
    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(screen.getByLabelText('Как к вам обращаться')).toHaveValue('Алишер');
  });

  it('invalid_phone от CRM помечает поле телефона', async () => {
    const { user } = await openForm();
    await fill(user, { phone: '12345' });
    await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));
    expect(
      await screen.findByText('Номер не распознан — укажите его с кодом страны, например +998 90 123 45 67.'),
    ).toBeInTheDocument();
    expect(screen.getByLabelText('Телефон (необязательно)')).toHaveAttribute('aria-invalid', 'true');
    await expectNoAxeViolations();
  });

  it('+998 без одной цифры CRM отклоняет как неверный номер', async () => {
    const { user } = await openForm();
    await fill(user, { phone: '+998 90 118 90 0' });
    await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));
    expect(
      await screen.findByText('Номер не распознан — укажите его с кодом страны, например +998 90 123 45 67.'),
    ).toBeInTheDocument();
  });

  it.each(['email_required', 'contact_required'])('%s с сервера — ошибка у поля «E-mail»', async (reason) => {
    crmFails(reason, 422, reason === 'email_required' ? 'email' : 'phone');
    const { user } = await openForm();
    await fill(user);
    await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));
    expect(await screen.findByText('Укажите e-mail.')).toBeInTheDocument();
    expect(screen.getByLabelText('E-mail')).toHaveAttribute('aria-invalid', 'true');
  });

  it('consent_required с сервера — тем же текстом, что и проверка формы', async () => {
    const { user } = await openForm();
    await fill(user);

    crmFails('consent_required', 422, 'consent');
    await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));
    expect(
      await screen.findByText('Без согласия на обработку персональных данных мы не сможем ответить на заявку.'),
    ).toBeInTheDocument();
  });

  it('неизвестный код CRM — общий текст по статусу, без сырого кода', async () => {
    crmFails('something_new', 422);
    const { user } = await openForm();
    await fill(user);
    await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));
    expect(await screen.findByText('Проверьте поля формы.')).toBeInTheDocument();
  });

  it('form_token_expired: тихо берёт новый токен и повторяет один раз', async () => {
    const { user } = await openForm();
    await fill(user, { text: 'Форма открыта давно #expired' });
    await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));

    // Повтор ждёт `min_fill_seconds` нового токена (в моке — 1 с).
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Спасибо! Заявка отправлена' }, { timeout: RETRY_TIMEOUT }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Форма устарела/)).not.toBeInTheDocument();
    expect(mockCrmForm().tokenRequests).toBe(2);
    expect(mockCrmForm().submissions.map((body) => body.form_token)).toEqual(['mock-form-1', 'mock-form-2']);
  });

  it('повтор тоже отклонён — второй попытки нет, показывается текст', async () => {
    crmFails('form_token_expired', 422, 'form_token');
    const { user } = await openForm();
    await fill(user);
    await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));
    expect(
      await screen.findByText('Форма устарела — обновите страницу и отправьте заявку ещё раз.', {}, { timeout: RETRY_TIMEOUT }),
    ).toBeInTheDocument();
    expect(mockCrmForm().tokenRequests).toBe(2);
  });

  it('CRM недоступна при открытии — понятный текст, «Повторить», отправка выключена', async () => {
    portalServer.use(http.get('*/api/v1/leads/web/token', () => HttpResponse.error(), { once: true }));
    const user = userEvent.setup();
    renderApp('/new-client');
    expect(
      await screen.findByText('Форма сейчас недоступна. Повторите попытку или напишите нам в Telegram.'),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Отправить заявку' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Повторить' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Отправить заявку' })).toBeEnabled());
  });

  it('язык запроса — текущий язык интерфейса', async () => {
    const { user } = await openForm();
    await user.click(screen.getByRole('button', { name: 'English' }));
    await heading('I am a new client');
    await user.type(screen.getByLabelText('Your name'), 'Alisher');
    await user.type(screen.getByLabelText('E-mail'), 'a@rail.uz');
    await user.type(screen.getByLabelText('What do you need'), 'POS');
    await user.click(screen.getByRole('checkbox', { name: /I agree/ }));
    await user.click(screen.getByRole('button', { name: 'Send request' }));
    await heading('Thank you! Your request has been sent');
    expect(mockCrmForm().submissions[0]).toMatchObject({ language: 'en', phone: null, email: 'a@rail.uz', reply_to: 'email' });
  });

  it('адрес CRM не задан в сборке — вместо формы «Написать в Telegram»', async () => {
    vi.stubEnv('VITE_CRM_URL', '');
    vi.stubEnv('DEV', false);
    renderApp('/new-client');
    await heading('Я новый клиент');
    expect(screen.getByText('Форма заявки недоступна')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Отправить заявку' })).not.toBeInTheDocument();
    expect(await screen.findByRole('link', { name: 'Написать в Telegram' })).toHaveAttribute(
      'href',
      'https://t.me/railtech_test_bot?start=web',
    );
    expect(mockCrmForm().tokenRequests).toBe(0);
    await expectNoAxeViolations();
  });
});
