import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';

import i18n from '@/i18n';
import { setMockTelegram } from '@/mocks/handlers';
import { portalServer } from '@/mocks/server';
import { renderApp, signedIn } from '@/test/render';
import { expectNoAxeViolations, heading, requestLog, showAllDecisions } from '@/test/screens';
import { ONBOARDING_DISMISSED_KEY } from '@/onboarding/checklistState';

const PARTNER_ACCESS = {
  roles: ['partner' as const],
  modules: ['my_products', 'catalog_requests', 'profile'],
};

describe('чек-лист «Первые шаги» и дела партнёра на главной (волна J1, CAB-HOME-1)', () => {
  beforeEach(() => {
    try {
      localStorage.removeItem(ONBOARDING_DISMISSED_KEY);
    } catch {
      // ignore
    }
  });

  describe('чек-лист «Первые шаги»', () => {
    it('отображает шаги онбординга для клиента и рассчитывает прогресс по данным портала', async () => {
      signedIn('actor', 'empty');
      renderApp('/');
      await heading('Что от вас нужно');

      expect(await screen.findByText('Первые шаги в кабинете')).toBeInTheDocument();
      expect(screen.getByText('Реквизиты компании')).toBeInTheDocument();
      expect(screen.getByText('Уведомления в Telegram')).toBeInTheDocument();
      expect(screen.getByText('Создать первую заявку')).toBeInTheDocument();
      expect(screen.getByText('Пригласить коллег')).toBeInTheDocument();

      await expectNoAxeViolations();
    });

    it('почти готово — одна компактная строка, «Показать» раскрывает шаги; в начале пути — полная карточка', async () => {
      signedIn('actor', 'demo');
      const user = userEvent.setup();
      renderApp('/');
      await heading('Что от вас нужно');

      // демо: выполнено 3 из 4 — только строка, шагов нет
      expect(await screen.findByText(/3 из 4 выполнено/)).toBeInTheDocument();
      expect(screen.queryByText('Реквизиты компании')).not.toBeInTheDocument();
      await user.click(screen.getByRole('button', { name: 'Показать' }));
      expect(screen.getByText('Реквизиты компании')).toBeInTheDocument();
    });

    it('в начале пути (выполнено меньше половины) — полная карточка шагов', async () => {
      signedIn('actor', 'empty');
      renderApp('/');
      await heading('Что от вас нужно');
      expect(await screen.findByText('Реквизиты компании')).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Показать' })).not.toBeInTheDocument();
    });

    it('CLIENT-TRUTH F5: всё уже сделано коллегами к первому показу — блока «Первые шаги» нет', async () => {
      signedIn('actor', 'demo');
      setMockTelegram({ linked: true }); // демо: три шага из четырёх; четвёртый — личный — тоже закрыт
      renderApp('/');
      await heading('Что от вас нужно');

      await waitFor(() => expect(screen.queryByText(/Все шаги выполнены|Первые шаги/)).not.toBeInTheDocument());
      await new Promise((resolve) => setTimeout(resolve, 50)); // данные чек-листа пришли, блок так и не появился
      expect(screen.queryByText(/Первые шаги в кабинете/)).not.toBeInTheDocument();
    });

    it('позволяет скрыть чек-лист по кнопке закрытия', async () => {
      signedIn('actor', 'demo');
      const user = userEvent.setup();
      renderApp('/');
      await heading('Что от вас нужно');

      await screen.findByText(/выполнено/); // данные пришли, вид установился
      const dismissBtn = screen.getByRole('button', { name: 'Скрыть' });
      await user.click(dismissBtn);

      expect(screen.queryByText('Первые шаги в кабинете')).not.toBeInTheDocument();
      expect(localStorage.getItem(ONBOARDING_DISMISSED_KEY)).toBe('true');
    });

    it('для кандидата в партнёры показывает шаг согласования договора', async () => {
      signedIn('actor', 'empty');
      portalServer.use(
        http.get('*/api/portal/v1/company/partner-application', () =>
          HttpResponse.json({
            already_partner: false,
            has_application: true,
            application: {
              id: 99,
              status: 'contract_sent',
              kind: 'supplier',
              categories_description: 'Клапаны',
              contact_name: 'Тест',
              phone: '+998901234567',
              email: 'partner@test.uz',
              comment: '',
              contract_draft_url: '/contract.pdf',
              created_at: '2026-11-06T10:00:00Z',
              decided_at: null,
              rejection_reason: null,
            },
          }),
        ),
      );

      renderApp('/');
      await heading('Что от вас нужно');

      expect(await screen.findByText('Проект договора')).toBeInTheDocument();
    });
  });

  describe('главная «Что от вас нужно» — дела, которых не было у клиента раньше (J1)', () => {
    it('включает поставку со статусом delivered, ожидающую приёмки', async () => {
      signedIn('actor', 'demo');
      renderApp('/');
      await heading('Что от вас нужно');

      const list = (await screen.findByRole('list', { name: 'Что от вас нужно' })).parentElement as HTMLElement;
      await showAllDecisions(list);
      const row = within(list).getByText(/Редуктор червячный NMRV 063/).closest('li') as HTMLElement;
      expect(within(row).getByText('Примите поставку')).toBeInTheDocument();
      expect(within(row).getByRole('link', { name: /^Проверить поставку/ })).toHaveAttribute('href', expect.stringMatching(/^\/deliveries\?focus=\d+$/));
      // Строка выполненного проекта ПР-2026-036 решения не требует
      expect(within(list).queryByText('Фильтр гидравлический HF-40')).not.toBeInTheDocument();
    });

    it('включает проект партнёрского договора к согласованию', async () => {
      signedIn('actor', 'empty');
      portalServer.use(
        http.get('*/api/portal/v1/home', () =>
          HttpResponse.json({
            can_act: true,
            actions: [
              {
                kind: 'partner_contract_accept', id: 99, number: null, subject: null, lines_count: null, amount: null,
                quantity: null, unit: null, due_date: null, deal_id: null, count: null,
              },
            ],
            in_progress: [],
            contact: null,
          }),
        ),
      );
      renderApp('/');
      const list = await screen.findByRole('list', { name: 'Что от вас нужно' });
      expect(within(list).getByText('Согласуйте проект партнёрского договора')).toBeInTheDocument();
      expect(within(list).getByRole('link', { name: /^Открыть проект/ })).toHaveAttribute('href', '/company');
    });

    it('включает товары партнёра с замечаниями снабжения (returned)', async () => {
      signedIn('actor', 'demo', PARTNER_ACCESS);
      portalServer.use(
        http.get('*/api/portal/v1/home', () =>
          HttpResponse.json({
            can_act: true,
            actions: [
              {
                kind: 'products_fix', id: null, number: null, subject: null, lines_count: null, amount: null,
                quantity: null, unit: null, due_date: null, deal_id: null, count: 1,
              },
            ],
            in_progress: [],
            contact: null,
          }),
        ),
      );
      renderApp('/');
      const list = await screen.findByRole('list', { name: 'Что от вас нужно' });
      expect(within(list).getByText('Исправьте 1 карточку товара')).toBeInTheDocument();
      expect(within(list).getByRole('link', { name: /^Исправить/ })).toHaveAttribute('href', '/my-products?tab=returned');
    });
  });

  describe('шаги только для разделов, открытых сессии (CAB-HOME-3)', () => {
    const steps = () => {
      const card = screen.getByText('Первые шаги в кабинете').closest('.portal-card') as HTMLElement;
      return within(card).queryAllByRole('link').map((link) => link.getAttribute('href'));
    };

    it('клиент с правом действовать: реквизиты и команда на месте, запросы к /company и /team идут', async () => {
      signedIn('actor', 'empty');
      const log = requestLog();
      renderApp('/');
      await screen.findByText('Реквизиты компании');
      expect(screen.getByText('Пригласить коллег')).toBeInTheDocument();
      await waitFor(() => expect(log.some((line) => /^GET \/company(\?|$)/.test(line))).toBe(true));
      expect(log.some((line) => /^GET \/team(\?|$)/.test(line))).toBe(true);
    });

    it('партнёр без разделов «Компания» и «Команда»: этих шагов нет и запросов к ним нет (нет 403 в консоли)', async () => {
      signedIn('actor', 'empty', PARTNER_ACCESS);
      const log = requestLog();
      renderApp('/');
      await screen.findByText('Загрузить прайс-лист');
      expect(screen.queryByText('Реквизиты компании')).not.toBeInTheDocument();
      expect(screen.queryByText('Пригласить коллег')).not.toBeInTheDocument();
      expect(steps()).not.toContain('/company');
      expect(steps()).not.toContain('/team');
      await new Promise((resolve) => setTimeout(resolve, 100));
      expect(log.some((line) => /^GET \/(company|team)(\?|$)/.test(line))).toBe(false);
    });

    it('наблюдатель: шагов, которые он не может сделать, нет; блок исчезает, когда показывать нечего', async () => {
      signedIn('viewer', 'empty');
      const log = requestLog();
      renderApp('/');
      await screen.findByRole('heading', { level: 1, name: i18n.getFixedT('uz')('home.title') }); // язык наблюдателя в моке — uz
      await new Promise((resolve) => setTimeout(resolve, 150));
      expect(screen.queryByText('Реквизиты компании')).not.toBeInTheDocument();
      expect(screen.queryByText('Пригласить коллег')).not.toBeInTheDocument();
      expect(screen.queryByText('Создать первую заявку')).not.toBeInTheDocument();
      expect(log.some((line) => /^GET \/(company|team)(\?|$)/.test(line))).toBe(false);
    });
  });
});
