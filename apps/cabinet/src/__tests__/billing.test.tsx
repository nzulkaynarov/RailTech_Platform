import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { contractNextStepKey } from '@/lib/status';

import { setDownloadWait } from '@/lib/download';
import { DOC_PREPARING_ONCE, acts, contracts, invoices } from '@/mocks/fixtures';
import { portalServer } from '@/mocks/server';
import { renderApp, signedIn } from '@/test/render';
import { captureBody, captureText, expectNoAxeViolations, failWith, heading, openRowMenu, requestLog } from '@/test/screens';

function card(listName: string, title: string) {
  const list = screen.getByRole('list', { name: listName });
  const item = within(list)
    .getAllByRole('listitem')
    .find((li) => within(li).queryByText(title));
  if (!item) throw new Error(`нет карточки ${title}`);
  return item;
}

afterEach(() => setDownloadWait(null));

describe('Скачивание из меню строки', () => {
  it('202: меню закрыто, но «Документ готовится…» показано один раз, повтор того же файла не уходит, файл сохранён один раз', async () => {
    signedIn();
    let release: () => void = () => undefined;
    let waits = 0;
    setDownloadWait(() => {
      waits += 1;
      return new Promise<void>((resolve) => (release = resolve));
    });
    const user = userEvent.setup();
    // the document that renders on the first request (202); contracts have their own visible button now
    portalServer.use(http.get('*/acts', () => HttpResponse.json([{ ...acts[0], document_id: DOC_PREPARING_ONCE }])));
    renderApp('/acts');
    await screen.findByRole('list', { name: 'Акты' });
    const row = card('Акты', 'A-2026-0090');
    await openRowMenu(user, row, 'A-2026-0090');
    await user.click(await screen.findByRole('menuitem', { name: 'Скачать' }));
    expect(await screen.findByText('Документ готовится…')).toBeInTheDocument();
    // второй клик по тому же документу, пока он готовится
    await openRowMenu(user, row, 'A-2026-0090');
    await user.click(await screen.findByRole('menuitem', { name: 'Скачать' }));
    expect(screen.getAllByText('Документ готовится…')).toHaveLength(1);
    expect(window.URL.createObjectURL).not.toHaveBeenCalled();
    release();
    await vi.waitFor(() => expect(window.URL.createObjectURL).toHaveBeenCalledTimes(1));
    expect(waits).toBe(1);
    vi.mocked(window.URL.createObjectURL).mockClear();
  });
});

describe('Договоры', () => {
  it('статусы договора; «Принять редакцию» с подтверждением: клиент согласовал — подписывает не он, а скан у сотрудника (D2-5)', async () => {
    signedIn();
    const user = userEvent.setup();
    renderApp('/contracts');
    await heading('Договоры');
    expect(await screen.findByText('2 договора ждут вашего согласования')).toBeInTheDocument();

    const signed = card('Договоры', 'D-2026-0035');
    expect(within(signed).getByText('Подписан')).toBeInTheDocument();
    expect(within(signed).getByText('15:30')).toBeInTheDocument(); // date and time are two lines in the table and two spans on the phone
    expect(within(signed).queryByRole('button', { name: /Принять редакцию/ })).not.toBeInTheDocument();

    const pending = card('Договоры', 'D-2026-0029');
    expect(within(pending).getByText('Ждёт вашего согласования')).toBeInTheDocument();
    await openRowMenu(user, pending, 'D-2026-0029');
    expect(await screen.findByRole('menuitem', { name: 'Файл ещё не выпущен' })).toHaveAttribute('aria-disabled', 'true');
    await user.keyboard('{Escape}');
    await user.click(within(pending).getByRole('button', { name: 'Принять редакцию договора D-2026-0029' }));
    const dialog = await screen.findByRole('dialog', { name: 'Принять редакцию договора D-2026-0029' });
    expect(within(dialog).getByText(/Это не подпись: договор подписывают отдельно/)).toBeInTheDocument();
    await expectNoAxeViolations();
    await user.click(within(dialog).getByRole('button', { name: 'Принять редакцию' }));

    // согласие клиента не делает договор подписанным: сказано, чья подпись осталась; кнопки «согласовать» больше нет
    expect(await screen.findByText('Редакция договора D-2026-0029 принята. Осталось подписание.')).toBeInTheDocument();
    const agreed = card('Договоры', 'D-2026-0029');
    expect(within(agreed).getByText('Согласован')).toBeInTheDocument();
    expect(
      within(agreed).getByText('С нашей стороны договор подписан. Подпишите свой экземпляр и передайте его вашему менеджеру (Дилноза Каримова).'),
    ).toBeInTheDocument();
    expect(await screen.findByText('1 договор ждёт вашей подписи')).toBeInTheDocument();
    expect(within(agreed).queryByText('Подписан')).not.toBeInTheDocument();
    expect(within(agreed).queryByRole('button', { name: /Принять редакцию/ })).not.toBeInTheDocument();
    expect(await screen.findByText('1 договор ждёт вашего согласования')).toBeInTheDocument();
  });

  it('ждёт подписи клиента: главная кнопка — «Скачать на подпись», рядом сказано, кому передать (CONTRACT-SIGN-1)', async () => {
    signedIn();
    window.localStorage.setItem('cabinet.language', 'ru');
    const [first] = contracts;
    portalServer.use(
      http.get('*/contracts', () =>
        HttpResponse.json([
          {
            ...first,
            status: 'signed_by_client',
            signed_by_client_at: '2026-10-09T10:00:00+05:00',
            signed_by_company_at: '2026-10-09T17:10:00+05:00',
            awaits_client_acceptance: false,
            awaits_client_signature: true,
            handover_contact: null,
          },
        ]),
      ),
    );
    renderApp('/contracts');
    await screen.findByRole('list', { name: 'Договоры' });
    const row = card('Договоры', 'D-2026-0048');
    const download = within(row).getByRole('button', { name: 'Скачать на подпись: D-2026-0048' });
    expect(download).toHaveTextContent('Скачать на подпись');
    expect(within(row).getByText(/передайте его вашему менеджеру/)).toBeInTheDocument();
    expect(within(row).queryByRole('button', { name: /Принять редакцию/ })).not.toBeInTheDocument();
    await expectNoAxeViolations();
  });

  it('замечания у нас: не «ждёт вашего согласования» ни в строке, ни в счётчике, и принять нечего (SIGN-NEXT-1)', async () => {
    signedIn();
    window.localStorage.setItem('cabinet.language', 'ru');
    const [first] = contracts;
    portalServer.use(
      http.get('*/contracts', () =>
        HttpResponse.json([
          {
            ...first,
            awaits_client_acceptance: false,
            remark: { state: 'review', comment: 'Срок', response: null, file_name: null, created_at: '2026-10-09T10:00:00+05:00', answered_at: null },
          },
        ]),
      ),
    );
    renderApp('/contracts');
    await screen.findByRole('list', { name: 'Договоры' });
    const row = card('Договоры', 'D-2026-0048');
    expect(within(row).getByText('Замечания у нас')).toBeInTheDocument();
    expect(screen.queryByText('Ждёт вашего согласования')).not.toBeInTheDocument();
    expect(screen.queryByText(/договор ждёт вашего согласования/)).not.toBeInTheDocument();
    expect(within(row).queryByRole('button', { name: /Принять редакцию/ })).not.toBeInTheDocument();
    await expectNoAxeViolations();
  });

  it('409 — договор уже подписан: понятное сообщение', async () => {
    signedIn();
    failWith('post', '/contracts/402/sign', 409, 'CONTRACT_FINALIZED');
    const user = userEvent.setup();
    renderApp('/contracts');
    await heading('Договоры');
    await user.click(await screen.findByRole('button', { name: 'Принять редакцию договора D-2026-0048' }));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Принять редакцию' }));
    expect(await within(dialog).findByText('Договор уже согласован, подписан или отменён — обновите страницу.')).toBeInTheDocument();
  });

  it('can_act=false — «Принять редакцию» видна, недоступна и называет коллегу; скачать можно прямо в строке', async () => {
    signedIn('viewer');
    window.localStorage.setItem('cabinet.language', 'ru');
    const user = userEvent.setup();
    renderApp('/contracts');
    await screen.findByRole('list', { name: 'Договоры' });
    const sign = screen.getByRole('button', { name: 'Принять редакцию договора D-2026-0048' });
    expect(sign).toHaveAttribute('aria-disabled', 'true');
    await user.click(sign);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(await screen.findByTestId('no-right')).toHaveTextContent('Кто может: Алишер Каримов, Нигора Рахимова');
    await user.keyboard('{Escape}');
    expect(within(card('Договоры', 'D-2026-0048')).getByRole('button', { name: 'Скачать: D-2026-0048' })).toBeEnabled();
  });

  it('«Есть замечания» (ДП-1): одно окно, свою редакцию можно приложить; пока замечания на согласовании — принять редакцию нельзя', async () => {
    signedIn();
    window.localStorage.setItem('cabinet.language', 'ru');
    const user = userEvent.setup({ applyAccept: false });
    const sent = captureBody('/contracts/402/remarks');
    renderApp('/contracts');
    await heading('Договоры');
    await user.click(await screen.findByRole('button', { name: 'Есть замечания к договору D-2026-0048' }));
    const dialog = await screen.findByRole('dialog', { name: 'Замечания к договору D-2026-0048' });
    // без слов не уходит
    await user.click(within(dialog).getByRole('button', { name: 'Отправить замечания' }));
    expect(await within(dialog).findByText('Напишите, что изменить.')).toBeInTheDocument();
    expect(sent.current).toBeUndefined();
    // не Word и не Excel — отказ на месте
    await user.upload(within(dialog).getByLabelText('Ваша редакция (необязательно)'), new File(['x'], 'a.pdf', { type: 'application/pdf' }));
    expect(await within(dialog).findByText('Нужен файл Word (.docx) или Excel (.xlsx).')).toBeInTheDocument();
    await user.type(within(dialog).getByLabelText('Что изменить'), 'Предоплата 30 %');
    await user.upload(within(dialog).getByLabelText('Ваша редакция (необязательно)'), new File(['x'], 'our.docx'));
    await user.click(within(dialog).getByRole('button', { name: 'Отправить замечания' }));
    await vi.waitFor(() => expect(sent.current).toMatchObject({ comment: 'Предоплата 30 %' }));
    expect((sent.current as { upload_id?: string }).upload_id).toBeTruthy();
    const row = await vi.waitFor(() => {
      const found = card('Договоры', 'D-2026-0048');
      expect(within(found).getByText('Ваши замечания на согласовании у нас')).toBeInTheDocument();
      return found;
    });
    expect(within(row).queryByRole('button', { name: /Принять редакцию/ })).not.toBeInTheDocument();
    expect(within(row).queryByRole('button', { name: /Есть замечания/ })).not.toBeInTheDocument();
  });

  it('пусто', async () => {
    signedIn('actor', 'empty');
    renderApp('/contracts');
    expect(await screen.findByText('Договоров пока нет')).toBeInTheDocument();
  });
});

describe('Счета', () => {
  it('сумма, оплачено, остаток, срок; просрочка вычислена из due_date', async () => {
    signedIn();
    const user = userEvent.setup();
    renderApp('/invoices');
    await heading('Счета');
    await screen.findByRole('list', { name: 'Счета' });

    const overdue = card('Счета', 'S-2026-0124');
    // Статус ERP — issued, но срок 7 октября прошёл: клиент видит «Просрочен».
    expect(within(overdue).getByText('Просрочен')).toBeInTheDocument();
    // Одно слово о просрочке — статус; во сроке только счёт дней, без второго «просрочен».
    expect(within(overdue).queryByText(/просрочен на/)).toBeNull();
    expect(within(overdue).getByText('7 дней')).toBeInTheDocument();

    const partial = card('Счета', 'S-2026-0118');
    expect(within(partial).getByText('Оплачен частично')).toBeInTheDocument();
    expect(within(partial).getByText('27 500 000 сум')).toBeInTheDocument();
    expect(within(partial).getAllByText('13 750 000 сум')).toHaveLength(2);
    await openRowMenu(user, partial, 'S-2026-0118');
    expect(await screen.findByRole('menuitem', { name: 'Скачать' })).toBeInTheDocument();
    await user.keyboard('{Escape}');

    expect(screen.getByText('1 счёт просрочен')).toBeInTheDocument();
    // К оплате — по валютам, без смешивания сумов и долларов.
    expect(screen.getByText('23 550 000 сум')).toBeInTheDocument();
    expect(screen.getByText('12 500 USD', { selector: 'p' })).toBeInTheDocument();
    await expectNoAxeViolations();
  });

  it('пусто', async () => {
    signedIn('actor', 'empty');
    renderApp('/invoices');
    expect(await screen.findByText('Счетов пока нет')).toBeInTheDocument();
  });

  it('STAND21-FIX H5: у отменённого счёта нет остатка и срока оплаты', async () => {
    signedIn();
    const open = invoices.find((invoice) => invoice.number === 'S-2026-0124');
    if (!open) throw new Error('fixture');
    portalServer.use(
      http.get('*/api/portal/v1/invoices', () => HttpResponse.json([{ ...open, status: 'cancelled', due_date: '2026-12-15' }])),
    );
    renderApp('/invoices');
    await heading('Счета');
    await screen.findByRole('list', { name: 'Счета' });
    const row = card('Счета', 'S-2026-0124');
    expect(within(row).getByText('Отменён')).toBeInTheDocument();
    expect(within(row).queryByText('9 800 000 сум', { selector: '.font-medium' })).toBeNull();
    expect(within(row).queryByText(/15\.12\.2026|15 дек/)).toBeNull();
    expect(within(row).queryByText('Остаток')).toBeNull();
    expect(within(row).queryByText('Оплатить до')).toBeNull();
  });

  it('платёжки счёта со статусом: на проверке и подтверждённая', async () => {
    signedIn();
    renderApp('/invoices');
    await screen.findByRole('list', { name: 'Счета' });
    const pending = within(card('Счета', 'S-2026-0130')).getByRole('list', { name: 'Платёжные поручения по счёту S-2026-0130' });
    expect(within(pending).getByText('На проверке')).toBeInTheDocument();
    expect(within(pending).getByText('Вы указали: 12 500 USD, оплачено 13 окт. 2026 г.')).toBeInTheDocument();
    // СЦ-7 (N9): подпись и имя файла — отдельные узлы, слова подписи не режутся именем файла
    expect(within(pending).getByText(/^Платёжное поручение от /)).toBeInTheDocument();
    expect(within(pending).getByText('platezhka-0130.pdf')).toBeInTheDocument();
    const confirmed = within(card('Счета', 'S-2026-0118')).getByRole('list', { name: 'Платёжные поручения по счёту S-2026-0118' });
    expect(within(confirmed).getByText('Оплата подтверждена')).toBeInTheDocument();
    // оплаченному счёту платёжка не нужна — кнопки нет
    expect(within(card('Счета', 'S-2026-0101')).queryByRole('button', { name: /Я оплатил/ })).not.toBeInTheDocument();
  });

  it('«Я оплатил»: файл обязателен, POST /uploads → POST /invoices/{id}/proofs, платёжка «На проверке»', async () => {
    signedIn();
    const user = userEvent.setup();
    const log = requestLog();
    const body = captureBody('/invoices/603/proofs');
    renderApp('/invoices');
    await user.click(await screen.findByRole('button', { name: 'Я оплатил: счёт S-2026-0124' }));
    const dialog = await screen.findByRole('dialog', { name: 'Я оплатил: счёт S-2026-0124' });
    expect(within(dialog).getByText('Менеджер проверит поступление и подтвердит оплату — статус счёта изменится.')).toBeInTheDocument();
    await expectNoAxeViolations();

    await user.click(within(dialog).getByRole('button', { name: 'Отправить' }));
    expect(await within(dialog).findByText('Приложите файл платёжного поручения.')).toBeInTheDocument();
    expect(log).not.toContain('POST /uploads');

    await user.upload(
      within(dialog).getByLabelText('Платёжное поручение'),
      new File(['%PDF-1.4'], 'platezhka.pdf', { type: 'application/pdf' }),
    );
    await user.type(within(dialog).getByLabelText(/Дата платежа/), '14102026');
    expect(within(dialog).getByLabelText(/Дата платежа/)).toHaveValue('14.10.2026');
    await user.type(within(dialog).getByLabelText(/Сумма, сум/), '9 800 000');
    await user.type(within(dialog).getByLabelText(/Комментарий/), 'Оплатили одним платежом');
    await user.click(within(dialog).getByRole('button', { name: 'Отправить' }));

    expect(await screen.findByText('Платёжное поручение по счёту S-2026-0124 отправлено менеджеру')).toBeInTheDocument();
    expect(log.filter((entry) => entry === 'POST /uploads' || entry === 'POST /invoices/603/proofs')).toEqual([
      'POST /uploads',
      'POST /invoices/603/proofs',
    ]);
    expect(body.current).toEqual({
      upload_id: expect.stringMatching(/^upl_/),
      paid_on: '2026-10-14',
      amount: '9800000.00',
      comment: 'Оплатили одним платежом',
    });
    const proofs = await within(card('Счета', 'S-2026-0124')).findByRole('list', { name: 'Платёжные поручения по счёту S-2026-0124' });
    expect(within(proofs).getByText('На проверке')).toBeInTheDocument();
  });

  it.each([
    ['сумма не число', '9,8,0', 'Сумма — число больше нуля, не больше двух знаков после точки.'],
    ['сумма ноль', '0', 'Сумма — число больше нуля, не больше двух знаков после точки.'],
  ])('«Я оплатил»: %s — сообщение, запросов нет', async (_name, amount, message) => {
    signedIn();
    const user = userEvent.setup();
    const log = requestLog();
    renderApp('/invoices');
    await user.click(await screen.findByRole('button', { name: 'Я оплатил: счёт S-2026-0124' }));
    const dialog = await screen.findByRole('dialog');
    await user.upload(within(dialog).getByLabelText('Платёжное поручение'), new File(['%PDF-1.4'], 'p.pdf', { type: 'application/pdf' }));
    await user.type(within(dialog).getByLabelText(/Сумма, сум/), amount);
    await user.click(within(dialog).getByRole('button', { name: 'Отправить' }));
    expect(await within(dialog).findByText(message)).toBeInTheDocument();
    expect(log).not.toContain('POST /uploads');
  });

  it('«Я оплатил»: поле файла и даты кабинета — «Выбрать файл», имя, «Убрать»; дата ДД.ММ.ГГГГ', async () => {
    signedIn();
    const user = userEvent.setup();
    const log = requestLog();
    renderApp('/invoices');
    await user.click(await screen.findByRole('button', { name: 'Я оплатил: счёт S-2026-0124' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByRole('button', { name: 'Выбрать файл' })).toBeInTheDocument();
    expect(within(dialog).getByText('Файл не выбран')).toBeInTheDocument();
    await user.upload(within(dialog).getByLabelText('Платёжное поручение'), new File(['%PDF-1.4'], 'p.pdf', { type: 'application/pdf' }));
    expect(within(dialog).getByText('p.pdf')).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Убрать файл p.pdf' }));
    expect(within(dialog).getByText('Файл не выбран')).toBeInTheDocument();
    await user.upload(within(dialog).getByLabelText('Платёжное поручение'), new File(['%PDF-1.4'], 'p.pdf', { type: 'application/pdf' }));
    await user.type(within(dialog).getByLabelText(/Дата платежа/), '3102');
    await user.click(within(dialog).getByRole('button', { name: 'Отправить' }));
    expect(await within(dialog).findByText('Дата — в формате ДД.ММ.ГГГГ, например 14.10.2026.')).toBeInTheDocument();
    expect(log).not.toContain('POST /uploads');
  });

  it('«Я оплатил»: счёт уже оплачен (409) — текст в диалоге', async () => {
    signedIn();
    failWith('post', '/invoices/603/proofs', 409, 'INVOICE_NOT_OPEN');
    const user = userEvent.setup();
    renderApp('/invoices');
    await user.click(await screen.findByRole('button', { name: 'Я оплатил: счёт S-2026-0124' }));
    const dialog = await screen.findByRole('dialog');
    await user.upload(within(dialog).getByLabelText('Платёжное поручение'), new File(['%PDF-1.4'], 'p.pdf', { type: 'application/pdf' }));
    await user.click(within(dialog).getByRole('button', { name: 'Отправить' }));
    expect(await within(dialog).findByText(/Счёт уже оплачен или отменён/)).toBeInTheDocument();
  });

  it('can_act=false — «Я оплатил» видна, недоступна и называет коллегу; платёжки видны', async () => {
    signedIn('viewer');
    window.localStorage.setItem('cabinet.language', 'ru');
    const user = userEvent.setup();
    renderApp('/invoices');
    await screen.findByRole('list', { name: 'Счета' });
    const pay = screen.getAllByRole('button', { name: /Я оплатил/ })[0] as HTMLElement;
    expect(pay).toHaveAttribute('aria-disabled', 'true');
    await user.click(pay);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(await screen.findByTestId('no-right')).toHaveTextContent('Кто может: Алишер Каримов, Нигора Рахимова');
    expect(within(card('Счета', 'S-2026-0130')).getByText('На проверке')).toBeInTheDocument();
  });
});

describe('Акты', () => {
  it('принять акт с подтверждением', async () => {
    signedIn();
    const user = userEvent.setup();
    renderApp('/acts');
    await heading('Акты');
    expect(await screen.findByText('1 акт ждёт вашей приёмки')).toBeInTheDocument();
    expect(within(card('Акты', 'A-2026-0084')).getByText('Возвращён: В акте не указан серийный номер редуктора')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Принять акт A-2026-0090' }));
    const dialog = await screen.findByRole('dialog', { name: 'Принять акт A-2026-0090' });
    await user.click(within(dialog).getByRole('button', { name: 'Принять акт' }));
    expect(await screen.findByText('Акт A-2026-0090 принят')).toBeInTheDocument();
    expect(within(card('Акты', 'A-2026-0090')).getByText('Принят')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Вернуть акт/ })).not.toBeInTheDocument();
  });

  it('принять без скана: POST /acts/{id}/accept без тела, без загрузки файла', async () => {
    signedIn();
    const user = userEvent.setup();
    const log = requestLog();
    const raw = captureText('/acts/701/accept');
    renderApp('/acts');
    await user.click(await screen.findByRole('button', { name: 'Принять акт A-2026-0090' }));
    const dialog = await screen.findByRole('dialog', { name: 'Принять акт A-2026-0090' });
    expect(within(dialog).getByLabelText('Скан подписанного акта (необязательно)')).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Принять акт' }));
    expect(await screen.findByText('Акт A-2026-0090 принят')).toBeInTheDocument();
    expect(raw.current).toBe('');
    expect(log).not.toContain('POST /uploads');
    expect(log).toContain('POST /acts/701/accept');
    await openRowMenu(user, card('Акты', 'A-2026-0090'), 'A-2026-0090');
    expect(screen.queryByRole('menuitem', { name: /Скан/ })).not.toBeInTheDocument();
  });

  it('принять со сканом: POST /uploads → POST /acts/{id}/accept {upload_id} → ссылка на скан', async () => {
    signedIn();
    const user = userEvent.setup();
    const log = requestLog();
    const body = captureBody('/acts/701/accept');
    renderApp('/acts');
    await user.click(await screen.findByRole('button', { name: 'Принять акт A-2026-0090' }));
    const dialog = await screen.findByRole('dialog', { name: 'Принять акт A-2026-0090' });
    await user.upload(
      within(dialog).getByLabelText('Скан подписанного акта (необязательно)'),
      new File(['%PDF-1.4'], 'act-signed.pdf', { type: 'application/pdf' }),
    );
    await user.click(within(dialog).getByRole('button', { name: 'Принять акт' }));

    expect(await screen.findByText('Акт A-2026-0090 принят')).toBeInTheDocument();
    expect(log.filter((entry) => entry === 'POST /uploads' || entry === 'POST /acts/701/accept')).toEqual([
      'POST /uploads',
      'POST /acts/701/accept',
    ]);
    expect(body.current).toEqual({ upload_id: expect.stringMatching(/^upl_/) });
    const row = card('Акты', 'A-2026-0090');
    expect(within(row).getByText('Принят')).toBeInTheDocument();
    await openRowMenu(user, row, 'A-2026-0090');
    expect(await screen.findByRole('menuitem', { name: 'Скан' })).toBeInTheDocument();
  });

  it.each([
    ['слишком большой файл', new File([new Uint8Array(10 * 1024 * 1024 + 1)], 'big.pdf', { type: 'application/pdf' }), 'Файл больше 10 МБ — выберите файл поменьше.'],
    ['не PDF и не изображение', new File(['x'], 'act.docx', { type: 'application/msword' }), 'Нужен PDF или изображение.'],
  ])('скан: %s — сообщение, запросов нет', async (_name, file, message) => {
    signedIn();
    const user = userEvent.setup({ applyAccept: false });
    const log = requestLog();
    renderApp('/acts');
    await user.click(await screen.findByRole('button', { name: 'Принять акт A-2026-0090' }));
    const dialog = await screen.findByRole('dialog');
    await user.upload(within(dialog).getByLabelText('Скан подписанного акта (необязательно)'), file);
    await user.click(within(dialog).getByRole('button', { name: 'Принять акт' }));
    expect(await within(dialog).findByText(message)).toBeInTheDocument();
    expect(log).not.toContain('POST /uploads');
    expect(log).not.toContain('POST /acts/701/accept');
  });

  it.each([
    ['post', '/uploads', 422, 'FILE_TOO_LARGE', 'Файл больше 10 МБ.'],
    ['post', '/acts/701/accept', 422, 'UPLOAD_NOT_FOUND', /Загруженный файл не найден/],
    ['post', '/acts/701/accept', 403, 'FORBIDDEN', /нет права на это действие/],
    ['post', '/acts/701/accept', 404, 'NOT_FOUND', /Не найдено/],
  ] as const)('скан: ошибка ERP %s %s %i — текст в диалоге', async (method, path, status, code, text) => {
    signedIn();
    failWith(method, path, status, code);
    const user = userEvent.setup();
    renderApp('/acts');
    await user.click(await screen.findByRole('button', { name: 'Принять акт A-2026-0090' }));
    const dialog = await screen.findByRole('dialog');
    await user.upload(
      within(dialog).getByLabelText('Скан подписанного акта (необязательно)'),
      new File(['%PDF-1.4'], 'act-signed.pdf', { type: 'application/pdf' }),
    );
    await user.click(within(dialog).getByRole('button', { name: 'Принять акт' }));
    expect(await within(dialog).findByText(text)).toBeInTheDocument();
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  it('вернуть акт: причина обязательна и уходит в ERP', async () => {
    signedIn();
    const user = userEvent.setup();
    const body = captureBody('/acts/701/return');
    renderApp('/acts');
    await screen.findByRole('list', { name: 'Акты' });
    await openRowMenu(user, card('Акты', 'A-2026-0090'), 'A-2026-0090');
    await user.click(await screen.findByRole('menuitem', { name: 'Вернуть' }));
    const dialog = await screen.findByRole('dialog', { name: 'Вернуть акт A-2026-0090' });
    await user.click(within(dialog).getByRole('button', { name: 'Вернуть акт' }));
    expect(within(dialog).getByText(/Укажите причину/)).toBeInTheDocument();
    await expectNoAxeViolations();
    await user.type(within(dialog).getByLabelText('Причина возврата'), 'Нет подписи');
    await user.click(within(dialog).getByRole('button', { name: 'Вернуть акт' }));
    expect(await screen.findByText('Акт A-2026-0090 возвращён')).toBeInTheDocument();
    expect(within(card('Акты', 'A-2026-0090')).getByText('Возвращён: Нет подписи')).toBeInTheDocument();
    expect(body.current).toEqual({ reason: 'Нет подписи' });
  });

  it('409 — акт уже принят: понятное сообщение', async () => {
    signedIn();
    failWith('post', '/acts/701/accept', 409, 'ACT_FINALIZED');
    const user = userEvent.setup();
    renderApp('/acts');
    await user.click(await screen.findByRole('button', { name: 'Принять акт A-2026-0090' }));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Принять акт' }));
    expect(await within(dialog).findByText('Акт уже принят или возвращён — обновите страницу.')).toBeInTheDocument();
  });

  it('can_act=false — «Принять акт» видна, недоступна и называет коллегу; axe', async () => {
    signedIn('viewer');
    window.localStorage.setItem('cabinet.language', 'ru');
    const user = userEvent.setup();
    renderApp('/acts');
    await screen.findByRole('list', { name: 'Акты' });
    const accept = screen.getAllByRole('button', { name: /Принять акт/ })[0] as HTMLElement;
    expect(accept).toHaveAttribute('aria-disabled', 'true');
    await user.click(accept);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(await screen.findByTestId('no-right')).toHaveTextContent('Кто может: Алишер Каримов, Нигора Рахимова');
    await expectNoAxeViolations();
  });

  it('пусто', async () => {
    signedIn('actor', 'empty');
    renderApp('/acts');
    expect(await screen.findByText('Актов пока нет')).toBeInTheDocument();
  });
});

describe('Срок договора (ДС-1)', () => {
  it('срок виден в списке; отказ от продления — с подтверждением, после него отказать повторно нельзя', async () => {
    signedIn();
    const user = userEvent.setup();
    renderApp('/contracts');
    await heading('Договоры');
    await screen.findByRole('list', { name: 'Договоры' });
    const signed = card('Договоры', 'D-2026-0035');
    expect(within(signed).getByText('до 31 дек. 2026 г. · продлится сам')).toBeInTheDocument();
    // без срока (договор не подписан) — прочерк, и меню без отказа
    const sent = card('Договоры', 'D-2026-0048');
    expect(within(sent).queryByRole('button', { name: /Отказаться от продления/ })).not.toBeInTheDocument();

    await user.click(within(signed).getByRole('button', { name: 'Отказаться от продления договора D-2026-0035' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/Договор действует до 31 дек. 2026 г./)).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Отказаться от продления' }));
    expect(await screen.findByText('Вы отказались от продления договора D-2026-0035.')).toBeInTheDocument();
    expect(within(card('Договоры', 'D-2026-0035')).getByText('до 31 дек. 2026 г. · закончится в срок')).toBeInTheDocument();
    expect(within(card('Договоры', 'D-2026-0035')).queryByRole('button', { name: /Отказаться от продления/ })).not.toBeInTheDocument();
    await openRowMenu(user, card('Договоры', 'D-2026-0035'), 'D-2026-0035');
    // свой отказ можно вернуть до последнего дня отказа
    await user.click(await screen.findByRole('menuitem', { name: 'Вернуть продление' }));
    expect(await screen.findByText('Продление договора D-2026-0035 возвращено.')).toBeInTheDocument();
    expect(within(card('Договоры', 'D-2026-0035')).getByText('до 31 дек. 2026 г. · продлится сам')).toBeInTheDocument();
  });
});

describe('Что дальше по согласованному договору', () => {
  it('зависит от нашей подписи: подписали мы — осталась подпись клиента, нет — подписываем мы', () => {
    expect(contractNextStepKey({ status: 'signed_by_client', signed_by_company_at: '2026-10-09T17:10:00+05:00' })).toBe('pages.contracts.next.theirs');
    expect(contractNextStepKey({ status: 'signed_by_client', signed_by_company_at: null })).toBe('pages.contracts.next.ours');
    for (const status of ['sent', 'signed_by_company', 'signed', 'cancelled']) {
      expect(contractNextStepKey({ status, signed_by_company_at: null })).toBeNull();
    }
  });
});
