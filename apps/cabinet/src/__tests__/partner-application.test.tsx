import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';

import i18n, { chooseLanguage } from '@/i18n';
import { setMockPartnerApplication, setMockSession } from '@/mocks/handlers';
import { portalServer } from '@/mocks/server';
import { renderApp, signedIn } from '@/test/render';
import { captureBody, expectNoAxeViolations, heading } from '@/test/screens';

describe('Онбординг партнёров (PART-ONBOARD-1)', () => {
  beforeEach(() => {
    window.localStorage.setItem('cabinet.language', 'ru');
  });

  afterEach(() => {
    setMockPartnerApplication(null);
    setMockSession(null);
    window.localStorage.removeItem('cabinet.language');
  });

  describe('Вход: ссылка «Партнёрам» на странице логина', () => {
    it('ссылка ведёт на /become-partner', async () => {
      renderApp('/login');
      await heading('Вход в кабинет');

      const link = screen.getByRole('link', { name: 'Партнёрам' });
      expect(link).toHaveAttribute('href', '/become-partner');
      await expectNoAxeViolations();
    });
  });

  describe('Публичная форма «Стать партнёром» (/become-partner)', () => {
    it('валидация обязательных полей формы', async () => {
      const user = userEvent.setup();
      renderApp('/become-partner');
      await heading('Заявка на партнёрство');

      // Попытка отправить пустую форму
      await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));
      expect(screen.getByText('Укажите название компании.')).toBeInTheDocument();

      // Заполняем название компании
      await user.type(screen.getByLabelText('Название компании'), 'ООО «ПромРесурс»');
      await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));
      expect(screen.getByText('Укажите имя контактного лица.')).toBeInTheDocument();

      // Заполняем контактное лицо
      await user.type(screen.getByLabelText('Контактное лицо'), 'Александр Воронов');
      await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));
      expect(screen.getByText('Введите корректный рабочий e-mail.')).toBeInTheDocument();

      // Заполняем e-mail
      await user.type(screen.getByLabelText('Рабочий e-mail'), 'voronov@promrails.uz');
      await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));
      expect(screen.getByText('Опишите продукцию подробнее (минимум 10 символов).')).toBeInTheDocument();

      // Заполняем описание категорий
      await user.type(
        screen.getByLabelText('Поставляемая продукция и категории'),
        'Профильные накладки и насосные агрегаты',
      );
      await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));
      expect(screen.getByText('Необходимо согласие на обработку персональных данных.')).toBeInTheDocument();
    });

    it('успешная отправка заявки и экран шагов шлюза договоров', async () => {
      const user = userEvent.setup();
      const body = captureBody('/auth/partner-application');
      renderApp('/become-partner');
      await heading('Заявка на партнёрство');

      await user.type(screen.getByLabelText('Название компании'), 'ООО «ПромРесурс»');
      await user.type(screen.getByLabelText(/ИНН/), '123456789');
      // Переключаем тип на «Изготовитель»
      await user.click(screen.getByRole('button', { name: 'Изготовитель' }));
      await user.type(
        screen.getByLabelText('Поставляемая продукция и категории'),
        'Высоковольтные изоляторы для контактной сети',
      );
      await user.type(screen.getByLabelText('Контактное лицо'), 'Александр Воронов');
      await user.type(screen.getByLabelText('Рабочий e-mail'), 'voronov@promrails.uz');
      await user.type(screen.getByLabelText('Телефон'), '+998901234567');
      await user.click(screen.getByRole('checkbox', { name: /Я даю согласие/ }));

      await expectNoAxeViolations();

      await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));

      // Проверяем экран успешного приёма заявки
      expect(await heading('Заявка принята')).toBeInTheDocument();
      expect(screen.getByText(/Что происходит дальше\?/)).toBeInTheDocument();
      expect(screen.getByText('Проверка данных')).toBeInTheDocument();
      expect(screen.getByText('Подписание партнёрского договора')).toBeInTheDocument();
      expect(screen.getByText('Доступ к кабинету партнёра')).toBeInTheDocument();

      const backLink = screen.getByRole('link', { name: 'Вернуться ко входу' });
      expect(backLink).toHaveAttribute('href', '/login');

      // Проверяем отправленное тело
      expect(body.current).toMatchObject({
        company_name: 'ООО «ПромРесурс»',
        inn: '123456789',
        kind: 'manufacturer',
        categories_description: 'Высоковольтные изоляторы для контактной сети',
        contact_name: 'Александр Воронов',
        email: 'voronov@promrails.uz',
        phone: '+998901234567',
        consent: true,
        website: '',
      });
    });

    it('поддержка нерезидентов: предзаполнение email из URL и отправка country с registration_number (COUNTRY-MASK-1)', async () => {
      const user = userEvent.setup();
      const body = captureBody('/auth/partner-application');
      renderApp('/become-partner?email=partner%40kazakh-rails.kz');
      await heading('Заявка на партнёрство');

      // Email предзаполнен из URL query параметра
      expect(screen.getByLabelText('Рабочий e-mail')).toHaveValue('partner@kazakh-rails.kz');

      // Выбираем страну Казахстан
      const countrySelect = screen.getByRole('button', { name: /Страна/ });
      await user.click(countrySelect);
      const kzOption = await screen.findByRole('option', { name: /Казахстан/ });
      await user.click(kzOption);

      await user.type(screen.getByLabelText('Название компании'), 'ТОО «Казахские Профили»');
      await user.type(screen.getByLabelText(/БИН/), '123456789012');
      await user.type(
        screen.getByLabelText('Поставляемая продукция и категории'),
        'Высокопрочные строительные насосы Н65',
      );
      await user.type(screen.getByLabelText('Контактное лицо'), 'Нурлан Сапаров');
      await user.type(screen.getByLabelText('Телефон'), '+77011234567');
      await user.click(screen.getByRole('checkbox', { name: /Я даю согласие/ }));

      await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));
      expect(await heading('Заявка принята')).toBeInTheDocument();

      expect(body.current).toMatchObject({
        company_name: 'ТОО «Казахские Профили»',
        country: 'KZ',
        registration_number: '123456789012',
        kind: 'supplier',
        email: 'partner@kazakh-rails.kz',
        phone: '+77011234567',
        consent: true,
      });
    });

    it.each([
      ['en', /Country/, 'India (+91)', 'ind', 'IN'],
      ['en', /Country/, 'Italy', 'italy', 'IT'],
      ['ru', /Страна/, 'Индия (+91)', 'India', 'IN'],
    ])('страна из полного справочника находится поиском: %s, %s, %s (COUNTRY-LIST-1)', async (language, label, option, query, code) => {
      await chooseLanguage(language);
      const user = userEvent.setup();
      const body = captureBody('/auth/partner-application');
      renderApp('/become-partner?email=sales%40example.com');

      await user.click(await screen.findByRole('button', { name: label }));
      const search = screen.getByRole('combobox');
      await user.type(search, query);
      expect(await screen.findByRole('option', { name: option })).toBeInTheDocument();
      expect(screen.getAllByRole('option')).toHaveLength(1);
      await expectNoAxeViolations();
      await user.type(search, '{Enter}');
      expect(screen.getByRole('button', { name: label })).toHaveTextContent(option);

      const fields = screen.getAllByRole('textbox');
      await user.type(fields[0], 'Example Engineers');
      await user.type(fields[1], '22AAAAA0000A1Z5');
      await user.type(fields[2], 'Pumps and forged parts');
      await user.type(fields[3], 'Contact Person');
      await user.click(screen.getByRole('checkbox'));
      await user.click(document.querySelector('button[type=submit]')!);
      await waitFor(() => expect(body.current).toMatchObject({ country: code, registration_number: '22AAAAA0000A1Z5' }));
      await chooseLanguage('ru');
    });

    it('английский браузер без выбора языка: страны и язык писем — английские', async () => {
      window.localStorage.removeItem('cabinet.language');
      await i18n.changeLanguage('en-IN');
      const user = userEvent.setup();
      renderApp('/become-partner');
      const language = await screen.findByRole('group', { name: 'Communication language' });
      expect(within(language).getByRole('button', { name: 'English', pressed: true })).toBeInTheDocument();
      await user.click(screen.getByRole('button', { name: /Country/ }));
      expect(await screen.findByRole('option', { name: 'India (+91)' })).toBeInTheDocument();
      await i18n.changeLanguage('ru');
    });

    it('справочник не загрузился: сказано об этом, есть повтор', async () => {
      portalServer.use(http.get('*/countries', () => HttpResponse.json({ detail: 'X' }, { status: 503 })));
      const user = userEvent.setup();
      renderApp('/become-partner');
      await user.click(await screen.findByRole('button', { name: /Страна/ }));
      expect(await screen.findByText('Полный список стран не загрузился.', {}, { timeout: 8000 })).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Повторить' })).toBeInTheDocument();
      expect(screen.getByRole('option', { name: /Индия/ })).toBeInTheDocument();
    });

    it('срабатывание защиты honeypot', async () => {
      portalServer.use(
        http.post('*/api/portal/v1/auth/partner-application', () =>
          HttpResponse.json({ detail: 'HONEYPOT_DETECTED' }, { status: 400 }),
        ),
      );

      const user = userEvent.setup();
      renderApp('/become-partner');

      await user.type(screen.getByLabelText('Название компании'), 'Bot Corp');
      await user.type(screen.getByLabelText('Контактное лицо'), 'Spambot');
      await user.type(screen.getByLabelText('Рабочий e-mail'), 'bot@spamsite.com');
      await user.type(screen.getByLabelText('Поставляемая продукция и категории'), 'Automated spam products description');
      await user.click(screen.getByRole('checkbox', { name: /Я даю согласие/ }));

      await user.click(screen.getByRole('button', { name: 'Отправить заявку' }));
      expect(await screen.findByText('Форма не отправилась. Обновите страницу и отправьте ещё раз.')).toBeInTheDocument();
    });
  });

  describe('Подача заявки в партнёры действующим клиентом (/company)', () => {
    it('клиент без заявки видит кнопку подачи заявки и успешно подаёт её через диалог', async () => {
      signedIn('actor');
      const user = userEvent.setup();
      const body = captureBody('/company/partner-application');

      renderApp('/company');
      await heading('Компания');

      // Блок «Партнёрский договор»
      expect(await screen.findByText('Партнёрский договор')).toBeInTheDocument();
      const applyBtn = screen.getByRole('button', { name: 'Подать заявку в партнёры' });
      expect(applyBtn).toBeInTheDocument();

      await user.click(applyBtn);

      // Диалог заявки
      const dialog = await screen.findByRole('dialog');
      expect(within(dialog).getByText('Заявка на статус партнёра')).toBeInTheDocument();

      // Переключаем тип на «Изготовитель» и вводим категории
      await user.click(within(dialog).getByRole('button', { name: 'Изготовитель' }));
      await user.type(
        within(dialog).getByLabelText('Поставляемая продукция и категории'),
        'Производство тормозных колодок для грузовых автомобилей',
      );

      await expectNoAxeViolations();

      await user.click(within(dialog).getByRole('button', { name: 'Отправить заявку' }));

      await waitFor(() => {
        expect(body.current).toEqual({
          kind: 'manufacturer',
          categories_description: 'Производство тормозных колодок для грузовых автомобилей',
        });
      });
    });

    it('отображение заявки со статусом «На рассмотрении»', async () => {
      signedIn('actor');
      setMockPartnerApplication({
        id: 501,
        status: 'submitted',
        kind: 'supplier',
        categories_description: 'Комплектующие для станков и дизелей',
        company_name: 'ООО Клиент',
        inn: '123456789',
        contact_name: 'Иван',
        email: 'ivan@example.uz',
        phone: null,
        contract_number: null,
        contract_date: null,
        rejected_reason: null,
        created_at: '2026-11-05T12:00:00Z',
        updated_at: '2026-11-05T12:00:00Z',
      });

      renderApp('/company');
      await heading('Компания');

      expect(await screen.findByText('На рассмотрении')).toBeInTheDocument();
      expect(screen.getByText('Заявка на получение статуса партнёра подана и находится на согласовании.')).toBeInTheDocument();
      expect(screen.getByText('Комплектующие для станков и дизелей')).toBeInTheDocument();
    });

    it('отображение заявки со статусом «Договор отправлен» и номером договора', async () => {
      signedIn('actor');
      setMockPartnerApplication({
        id: 502,
        status: 'contract_sent',
        kind: 'manufacturer',
        categories_description: 'Опорные электроприводы',
        company_name: 'ООО Клиент',
        inn: '123456789',
        contact_name: 'Иван',
        email: 'ivan@example.uz',
        phone: null,
        contract_number: 'PRT-2026-088',
        contract_date: '2026-11-05',
        rejected_reason: null,
        created_at: '2026-11-05T12:00:00Z',
        updated_at: '2026-11-05T14:00:00Z',
      });

      renderApp('/company');
      await heading('Компания');

      expect(await screen.findByText('Договор отправлен')).toBeInTheDocument();
      expect(screen.getByText('Партнёрский договор подготовлен и направлен на согласование вашей компании.')).toBeInTheDocument();
      expect(screen.getByText('№ PRT-2026-088 от 5 нояб. 2026 г.')).toBeInTheDocument();
      expect(screen.getByRole('link', { name: /Открыть договор/ })).toBeInTheDocument();
      expect(screen.getByRole('button', { name: /Принять редакцию/ })).toBeInTheDocument();
    });

    it('согласование проекта договора кандидатом', async () => {
      const user = userEvent.setup();
      signedIn('actor');
      setMockPartnerApplication({
        id: 502,
        status: 'contract_sent',
        kind: 'supplier',
        categories_description: 'Электрооборудование тяговых подстанций',
        company_name: 'ООО Клиент',
        inn: '123456789',
        contact_name: 'Иван',
        email: 'ivan@example.uz',
        phone: null,
        contract_number: 'PRT-2026-099',
        contract_date: '2026-11-05',
        rejected_reason: null,
        created_at: '2026-11-05T12:00:00Z',
        updated_at: '2026-11-05T14:00:00Z',
      });

      renderApp('/company');
      await heading('Компания');

      const agreeBtn = await screen.findByRole('button', { name: /Принять редакцию/ });
      await user.click(agreeBtn);

      const dialog = await screen.findByRole('dialog');
      expect(within(dialog).getByText('Согласование проекта договора')).toBeInTheDocument();
      await user.type(within(dialog).getByLabelText(/Примечание/), 'Согласовано юристом компании');

      await user.click(within(dialog).getByRole('button', { name: 'Подтвердить согласие' }));

      // После согласования статус меняется на «Согласован вами»
      expect(await screen.findByText('Согласован вами')).toBeInTheDocument();
      expect(screen.getByText(/Вы согласовали договор\. Осталось подписание\./)).toBeInTheDocument();
    });

    it('компания уже имеет активный договор партнёра: карточка со ссылкой на «Мои товары»', async () => {
      signedIn('actor', 'demo', {
        roles: ['client', 'partner'],
        modules: ['company', 'my_products'],
      });

      renderApp('/company');
      await heading('Компания');

      expect(await screen.findByText('Партнёрский договор активен')).toBeInTheDocument();
      const myProductsLink = screen.getByRole('link', { name: 'Перейти в «Мои товары»' });
      expect(myProductsLink).toHaveAttribute('href', '/my-products');
    });

    it('пользователь без права подписи (can_act=false) не может подать заявку', async () => {
      signedIn('viewer');

      renderApp('/company');
      await heading('Компания');

      expect(await screen.findByText('Партнёрский договор')).toBeInTheDocument();
      expect(screen.getByText('Подать заявку может только представитель с правом подтверждать действия.')).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Подать заявку в партнёры' })).not.toBeInTheDocument();
    });
  });

  describe('Договор партнёра: замечание и скан подписанного (ПД-1)', () => {
    const base = {
      kind: 'supplier' as const,
      categories_description: 'Крепёж',
      company_name: 'ООО Кандидат',
      inn: '123456789',
      contact_name: 'Иван',
      email: 'ivan@example.uz',
      phone: null,
      contract_number: 'PA-2026-0007',
      contract_date: '2026-11-25',
      rejected_reason: null,
      created_at: '2026-11-25T12:00:00Z',
      updated_at: '2026-11-25T12:00:00Z',
      has_contract_pdf: true,
      contract_file_kind: 'pdf' as const,
    };

    it('кандидат возвращает договор с замечанием; замечание обязательно', async () => {
      signedIn('actor');
      setMockPartnerApplication({ id: 601, status: 'contract_sent', ...base });
      const user = userEvent.setup();
      const body = captureBody('/company/partner-application/return');
      renderApp('/company');
      await heading('Компания');

      await user.click(await screen.findByRole('button', { name: 'Есть замечания' }));
      const dialog = await screen.findByRole('dialog');
      const submit = within(dialog).getByRole('button', { name: 'Вернуть договор' });
      expect(submit).toBeDisabled();
      await user.type(within(dialog).getByLabelText('Замечание к договору'), 'Срок оплаты 60 дней');
      await expectNoAxeViolations();
      await user.click(submit);

      await waitFor(() => expect(body.current).toEqual({ notes: 'Срок оплаты 60 дней' }));
      expect(await screen.findByText(/Вы вернули договор с замечанием/)).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /Принять редакцию/ })).toBeNull();
    });

    it('после согласия кандидат видит, что осталось подписание', async () => {
      signedIn('actor');
      setMockPartnerApplication({
        id: 602,
        status: 'candidate_agreed',
        candidate_agreed_at: '2026-11-25T13:00:00Z',
        ...base,
      });
      renderApp('/company');
      await heading('Компания');

      expect(await screen.findByText(/Вы согласовали договор\. Осталось подписание\./)).toBeInTheDocument();
      expect(screen.queryByLabelText('Скан подписанного договора')).toBeNull();
      await expectNoAxeViolations();
    });

    describe('пакет базовых документов (ОСН-1)', () => {
      const pack = {
        ...base,
        documents: [
          { id: 11, base_role: 'partnership' as const, title: 'Договор о партнёрстве', number: 'PA-2026-0007', file_kind: 'pdf' as const, remark: '' },
          { id: 12, base_role: 'nda' as const, title: 'Соглашение о неразглашении', number: 'PA-2026-0007/2', file_kind: 'pdf' as const, remark: '' },
        ],
      };

      it('документы пакета открываются по одному, принятие и замечания — одно на пакет', async () => {
        signedIn('actor');
        setMockPartnerApplication({ id: 611, status: 'contract_sent', ...pack });
        const user = userEvent.setup();
        renderApp('/company');
        await heading('Компания');

        const list = await screen.findByRole('list', { name: 'Документы для принятия' });
        const links = within(list).getAllByRole('link');
        expect(links.map((link) => link.getAttribute('aria-label'))).toEqual([
          'Открыть: Договор о партнёрстве',
          'Открыть: Соглашение о неразглашении',
        ]);
        expect(links[1]?.getAttribute('href')).toMatch(/contract-pdf\?doc=12$/);
        expect(screen.getAllByRole('button', { name: 'Принять редакцию' })).toHaveLength(1);
        expect(screen.getAllByRole('button', { name: 'Есть замечания' })).toHaveLength(1);

        await user.click(screen.getByRole('button', { name: 'Принять редакцию' }));
        const agree = await screen.findByRole('dialog');
        expect(within(agree).getByText(/принимаете редакцию всех документов/)).toBeInTheDocument();
      });

      it('замечание называет документ; своя редакция без названия документа не уходит', async () => {
        signedIn('actor');
        setMockPartnerApplication({ id: 612, status: 'contract_sent', ...pack });
        const user = userEvent.setup();
        const body = captureBody('/company/partner-application/return');
        renderApp('/company');
        await heading('Компания');

        await user.click(await screen.findByRole('button', { name: 'Есть замечания' }));
        const dialog = await screen.findByRole('dialog');
        const submit = within(dialog).getByRole('button', { name: 'Вернуть договор' });
        await user.type(within(dialog).getByLabelText('Замечание к договору'), 'Срок тайны 5 лет');
        await user.click(within(dialog).getByRole('combobox', { name: 'К какому документу' }));
        await user.click(await screen.findByRole('option', { name: 'Соглашение о неразглашении' }));
        await expectNoAxeViolations();
        await user.click(submit);

        await waitFor(() => expect(body.current).toEqual({ notes: 'Срок тайны 5 лет', document: 12 }));
        expect(await screen.findByText(/Вы вернули договор с замечанием/)).toBeInTheDocument();
      });

      it('файл своей редакции требует названия документа', async () => {
        signedIn('actor');
        setMockPartnerApplication({ id: 613, status: 'contract_sent', ...pack });
        const user = userEvent.setup();
        renderApp('/company');
        await heading('Компания');

        await user.click(await screen.findByRole('button', { name: 'Есть замечания' }));
        const dialog = await screen.findByRole('dialog');
        const file = new File(['PK'], 'my.docx', {
          type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        });
        await user.upload(within(dialog).getByLabelText('Файл своей редакции договора'), file);

        expect(within(dialog).getByRole('button', { name: 'Вернуть договор' })).toBeDisabled();
        expect(within(dialog).getByText('Выберите документ, к которому относится ваша редакция.')).toBeInTheDocument();
        await user.click(within(dialog).getByRole('combobox', { name: 'К какому документу' }));
        await user.click(await screen.findByRole('option', { name: 'Договор о партнёрстве' }));
        expect(within(dialog).getByRole('button', { name: 'Вернуть договор' })).toBeEnabled();
      });
    });
  });
});
