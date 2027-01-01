import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';

import { INVITE_CHANNELS } from '@/lib/company';
import { portalServer } from '@/mocks/server';
import { renderApp, signedIn } from '@/test/render';
import { captureBody, expectNoAxeViolations, failWith, heading } from '@/test/screens';

describe('Компания', () => {
  it('профиль; правка отправляет только изменённые поля', async () => {
    signedIn();
    const user = userEvent.setup();
    const body = captureBody('/company');
    renderApp('/company');
    await heading('Компания');
    expect(await screen.findByText('305123456')).toBeInTheDocument();
    expect(screen.getByText('Русский')).toBeInTheDocument();
    await expectNoAxeViolations();

    await user.click(screen.getByRole('button', { name: 'Изменить' }));
    const address = screen.getByLabelText('Юридический адрес');
    await user.clear(address);
    await user.type(address, 'г. Ташкент, ул. Новая, 1');
    await user.click(screen.getByRole('button', { name: 'Özbekça' }));
    await expectNoAxeViolations();
    await user.click(screen.getByRole('button', { name: 'Сохранить' }));

    expect(await screen.findByText('Профиль компании сохранён')).toBeInTheDocument();
    expect(screen.getByText('г. Ташкент, ул. Новая, 1')).toBeInTheDocument();
    expect(body.current).toEqual({ legal_address: 'г. Ташкент, ул. Новая, 1', language: 'uz' });
  });

  it('логотип (ЕД-5): администратор загружает, адрес с версией; заменяет; убирает; буквы названия — пока нет', async () => {
    signedIn();
    const user = userEvent.setup();
    renderApp('/company');
    await heading('Компания');
    const block = await screen.findByTestId('company-logo');
    expect(block.querySelector('img')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Убрать логотип' })).not.toBeInTheDocument();

    const file = new File([Uint8Array.from([1, 2, 3])], 'logo.png', { type: 'image/png' });
    await user.upload(screen.getByLabelText('Файл логотипа'), file);
    await waitFor(() => expect(block.querySelector('img')?.getAttribute('src')).toMatch(/\/company\/logo\?v=v1$/));
    // ЕД-3: тот же логотип стоит в боковой навигации рядом с названием компании
    const side = screen.getByRole('complementary');
    await waitFor(() => expect(side.querySelector('img[src*="/company/logo"]')?.getAttribute('src')).toMatch(/v=v1$/));
    await user.upload(screen.getByLabelText('Файл логотипа'), file);
    await waitFor(() => expect(block.querySelector('img')?.getAttribute('src')).toMatch(/\/company\/logo\?v=v2$/));
    expect(screen.getByRole('button', { name: 'Заменить логотип' })).toBeInTheDocument();
    await expectNoAxeViolations();

    await user.click(screen.getByRole('button', { name: 'Убрать логотип' }));
    await waitFor(() => expect(block.querySelector('img')).toBeNull());
    expect(screen.getByRole('button', { name: 'Загрузить логотип' })).toBeInTheDocument();
  });

  it('логотип: не картинка и отказ сервера — словами; прежний логотип остаётся', async () => {
    signedIn();
    const user = userEvent.setup({ applyAccept: false });
    portalServer.use(
      http.put('*/api/portal/v1/company/logo', () => HttpResponse.json({ detail: 'FILE_TOO_LARGE' }, { status: 422 })),
    );
    renderApp('/company');
    await heading('Компания');
    await user.upload(
      await screen.findByLabelText('Файл логотипа'),
      new File(['x'], 'logo.gif', { type: 'image/gif' }),
    );
    expect(await screen.findByRole('alert')).toHaveTextContent('Нужна картинка PNG, JPEG или WebP.');

    await user.upload(
      screen.getByLabelText('Файл логотипа'),
      new File([Uint8Array.from([1])], 'logo.png', { type: 'image/png' }),
    );
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('Файл больше 2 МБ.'));
    expect(screen.getByTestId('company-logo').querySelector('img')).toBeNull();
  });

  it('логотип: участник без права действовать видит логотип, но не меняет его', async () => {
    signedIn('viewer');
    window.localStorage.setItem('cabinet.language', 'ru');
    renderApp('/company');
    await screen.findByText('305123456');
    expect(screen.getByTestId('company-logo')).toBeInTheDocument();
    expect(screen.queryByLabelText('Файл логотипа')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /логотип/i })).not.toBeInTheDocument();
  });

  it('пустое название не уходит; ошибка ERP (422) — текстом в форме', async () => {
    signedIn();
    const user = userEvent.setup();
    renderApp('/company');
    await user.click(await screen.findByRole('button', { name: 'Изменить' }));
    await user.clear(screen.getByLabelText('Название'));
    await user.click(screen.getByRole('button', { name: 'Сохранить' }));
    expect(screen.getByText('Укажите название компании.')).toBeInTheDocument();

    await user.type(screen.getByLabelText('Название'), 'ООО «Новое»');
    await user.clear(screen.getByLabelText('ИНН'));
    await user.type(screen.getByLabelText('ИНН'), '12');
    await user.click(screen.getByRole('button', { name: 'Сохранить' }));
    expect(await screen.findByText('ИНН — от 9 до 14 цифр.')).toBeInTheDocument();
  });

  it('can_act=false — без «Изменить»', async () => {
    signedIn('viewer');
    window.localStorage.setItem('cabinet.language', 'ru');
    renderApp('/company');
    await screen.findByText('305123456');
    expect(screen.queryByRole('button', { name: 'Изменить' })).not.toBeInTheDocument();
  });

  it('профиль компании-нерезидента: отображение страны и регистрационного номера вместо ИНН', async () => {
    signedIn();
    const foreignCompany = {
      id: 99,
      name: 'ТОО «Казахстан Детали»',
      inn: null,
      registration_number: '120540012345',
      country: { code: 'KZ', name: 'Казахстан' },
      legal_address: 'г. Алматы, пр. Достык, 45',
      bank_details: 'KZ123456789012345678',
      language: 'ru',
    };
    portalServer.use(
      http.get('*/api/portal/v1/company', () => HttpResponse.json(foreignCompany)),
    );
    renderApp('/company');
    await heading('Компания');
    expect(await screen.findByText('Казахстан')).toBeInTheDocument();
    expect(screen.getByText('Регистрационный или налоговый номер')).toBeInTheDocument();
    expect(screen.getByText('120540012345')).toBeInTheDocument();
    expect(screen.queryByText('ИНН')).not.toBeInTheDocument();
  });
});

describe('Команда', () => {
  it('контакты компании: права, Telegram, последний вход; «Вы» и основной контакт', async () => {
    signedIn();
    renderApp('/team');
    await heading('Команда');
    const list = await screen.findByRole('list', { name: 'Команда' });
    expect(within(list).getAllByRole('listitem')).toHaveLength(3);
    const me = within(list).getByRole('heading', { name: /Алишер Каримов/ }).closest('article') as HTMLElement;
    expect(within(me).getByText('Вы')).toBeInTheDocument();
    expect(within(me).getByText('Основной контакт')).toBeInTheDocument();
    expect(within(me).getByText('Может подтверждать')).toBeInTheDocument();
    const viewer = within(list).getByRole('heading', { name: /Dilnoza Yusupova/ }).closest('article') as HTMLElement;
    expect(within(viewer).getByText('Только просмотр')).toBeInTheDocument();
    expect(within(viewer).getByText('Не подключён')).toBeInTheDocument();
    expect(within(viewer).getByText(/Приглашён 2 окт. 2026 г., 11:30/)).toBeInTheDocument();
    await expectNoAxeViolations();
  });

  it('«Пригласить коллегу»: письмо на e-mail и POST /team/invite по контракту', async () => {
    signedIn();
    const user = userEvent.setup();
    const body = captureBody('/team/invite');
    renderApp('/team');
    await screen.findByRole('list', { name: 'Команда' });
    await user.click(screen.getByRole('button', { name: 'Пригласить коллегу' }));
    const dialog = await screen.findByRole('dialog', { name: 'Пригласить коллегу' });

    await user.click(within(dialog).getByRole('button', { name: 'Отправить приглашение' }));
    expect(within(dialog).getByText(/Укажите имя\. Укажите корректный e-mail\./)).toBeInTheDocument();

    await user.type(within(dialog).getByLabelText('Имя и фамилия'), 'Бобур Алиев');
    await user.type(within(dialog).getByLabelText('E-mail'), 'b.aliev@toshlog.example');
    // Приглашение уходит только письмом: выбора канала нет, Telegram коллеги мы не знаем.
    expect(within(dialog).queryByRole('checkbox', { name: /Telegram|e-mail/i })).not.toBeInTheDocument();
    expect(within(dialog).getByText('Коллега получит письмо с приглашением на адрес, который вы укажете.')).toBeInTheDocument();

    await user.type(within(dialog).getByLabelText('Телефон'), '+998901112233');
    await user.click(within(dialog).getByRole('checkbox', { name: 'Может подтверждать' }));
    await user.click(within(dialog).getByRole('button', { name: 'English' }));
    await expectNoAxeViolations();
    await user.click(within(dialog).getByRole('button', { name: 'Отправить приглашение' }));

    expect(await screen.findByText('Приглашение для Бобур Алиев отправлено')).toBeInTheDocument();
    expect(body.current).toEqual({
      name: 'Бобур Алиев',
      email: 'b.aliev@toshlog.example',
      phone: '+998901112233',
      language: 'en',
      can_act: true,
      channels: ['email'],
    });
    expect(await screen.findByRole('heading', { name: 'Бобур Алиев' })).toBeInTheDocument();
  });

  it('каналы приглашения формы — те, что доставляет ERP (`DELIVERABLE_CHANNELS`)', async () => {
    const fs = (await import('node:fs' as string)) as { readFileSync: (path: string, encoding: string) => string };
    const source = fs.readFileSync('../erp/backend/portal/services/invitation.py', 'utf8');
    const server = /^DELIVERABLE_CHANNELS = \(([^)]*)\)/m.exec(source)![1]!.match(/[a-z]+/g);
    expect(INVITE_CHANNELS).toEqual(server);
  });

  it('ошибка ERP при приглашении — в диалоге', async () => {
    signedIn();
    failWith('post', '/team/invite', 403, 'FORBIDDEN');
    const user = userEvent.setup();
    renderApp('/team');
    await user.click(await screen.findByRole('button', { name: 'Пригласить коллегу' }));
    const dialog = await screen.findByRole('dialog');
    await user.type(within(dialog).getByLabelText('Имя и фамилия'), 'Тест');
    await user.type(within(dialog).getByLabelText('E-mail'), 't@t.uz');
    await user.click(within(dialog).getByRole('button', { name: 'Отправить приглашение' }));
    expect(await within(dialog).findByText('У вас нет права на это действие.')).toBeInTheDocument();
  });

  it('503 DELIVERY_FAILED: текст ошибки, диалог открыт с введёнными данными, коллега не добавлен, тоста «отправлено» нет', async () => {
    signedIn();
    const user = userEvent.setup();
    renderApp('/team');
    const list = await screen.findByRole('list', { name: 'Команда' });
    const before = list.children.length;
    await user.click(screen.getByRole('button', { name: 'Пригласить коллегу' }));
    const dialog = await screen.findByRole('dialog');
    await user.type(within(dialog).getByLabelText('Имя и фамилия'), 'Дилшод Раҳимов');
    await user.type(within(dialog).getByLabelText('E-mail'), 'delivery-fail@toshlog.example');
    await user.click(within(dialog).getByRole('button', { name: 'Отправить приглашение' }));
    expect(
      await within(dialog).findByText('Письмо с приглашением не ушло, коллега не добавлен. Повторите попытку.'),
    ).toBeInTheDocument();
    expect(within(dialog).getByLabelText('Имя и фамилия')).toHaveValue('Дилшод Раҳимов');
    expect(screen.queryByText(/Приглашение для .* отправлено/)).not.toBeInTheDocument();
    // Фон под модальным диалогом скрыт от дерева доступности — считаем элементы списка напрямую.
    expect(list.children).toHaveLength(before);
  });

  it('фокус после закрытия диалога возвращается на кнопку-источник', async () => {
    signedIn();
    const user = userEvent.setup();
    renderApp('/team');
    const button = await screen.findByRole('button', { name: 'Пригласить коллегу' });
    await user.click(button);
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Отмена' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(button).toHaveFocus();
  });

  it('can_act=false — без «Пригласить коллегу»', async () => {
    signedIn('viewer');
    window.localStorage.setItem('cabinet.language', 'ru');
    renderApp('/team');
    await screen.findByRole('list', { name: 'Команда' });
    expect(screen.queryByRole('button', { name: 'Пригласить коллегу' })).not.toBeInTheDocument();
  });

  it('J2: администратор компании может обновлять роли коллеги и отключать его', async () => {
    signedIn();
    const user = userEvent.setup();
    renderApp('/team');
    await heading('Команда');
    const list = await screen.findByRole('list', { name: 'Команда' });

    // Коллега Dilnoza (id: 102)
    const viewer = within(list).getByRole('heading', { name: /Dilnoza Yusupova/ }).closest('article') as HTMLElement;
    // Действия над коллегой — в меню карточки «⋯», а не тремя кнопками в каждой
    expect(within(viewer).queryByRole('button', { name: 'Отключить' })).not.toBeInTheDocument();
    await user.click(within(viewer).getByRole('button', { name: 'Действия: Dilnoza Yusupova' }));
    expect(await screen.findByRole('menuitem', { name: 'Разрешить подтверждать' })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: 'Отключить' })).toBeInTheDocument();

    // Назначаем админом
    await user.click(screen.getByRole('menuitem', { name: 'Сделать администратором' }));
    expect(await screen.findByText('Права для Dilnoza Yusupova обновлены')).toBeInTheDocument();

    // Отключаем коллегу
    await user.click(within(viewer).getByRole('button', { name: 'Действия: Dilnoza Yusupova' }));
    await user.click(await screen.findByRole('menuitem', { name: 'Отключить' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Отключить коллегу?')).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Да, отключить' }));

    expect(await screen.findByText('Коллега Dilnoza Yusupova отключён от кабинета')).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByRole('heading', { name: /Dilnoza Yusupova/ })).not.toBeInTheDocument();
    });
  });

  it('J2: не-администратор не видит кнопок управления ролями и отключения', async () => {
    signedIn('viewer');
    window.localStorage.setItem('cabinet.language', 'ru');
    renderApp('/team');
    await heading('Команда');
    const list = await screen.findByRole('list', { name: 'Команда' });
    expect(within(list).queryByRole('button', { name: /^Действия: / })).not.toBeInTheDocument();
  });
});

describe('Профиль и сессии (J2)', () => {
  it('отображает активные сессии и завершает другие сессии', async () => {
    signedIn();
    const user = userEvent.setup();
    renderApp('/profile');
    await heading('Профиль');

    expect(await screen.findByText('Где выполнен вход')).toBeInTheDocument();
    expect(screen.getByText('Это устройство')).toBeInTheDocument();
    expect(screen.getByText('Safari · iPhone')).toBeInTheDocument();

    const revokeBtn = screen.getByRole('button', { name: 'Выйти на других устройствах' });
    await user.click(revokeBtn);

    expect(await screen.findByText(/Завершено других сессий: 1/)).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByText('Safari · iPhone')).not.toBeInTheDocument();
    });
  });
});
