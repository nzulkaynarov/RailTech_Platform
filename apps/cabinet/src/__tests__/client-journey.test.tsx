import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { renderApp, signedIn } from '@/test/render';
import { expectNoAxeViolations, heading, showAllDecisions } from '@/test/screens';

describe('Путь клиента M2-CAB-04', () => {
  it('главная «Что от вас нужно» показывает ожидающие документы одной кнопкой к каждому', async () => {
    signedIn();
    renderApp('/');
    await heading('Что от вас нужно');

    const list = (await screen.findByRole('list', { name: 'Что от вас нужно' })).parentElement as HTMLElement;
    await showAllDecisions(list);
    const open = (number: string) => (within(list).getByText(number).closest('li') as HTMLElement);
    expect(within(open('S-2026-0124')).getByText('Оплатите счёт')).toBeInTheDocument();
    expect(within(open('D-2026-0048')).getByText('Примите редакцию договора')).toBeInTheDocument();
    expect(within(open('A-2026-0090')).getByText('Примите акт')).toBeInTheDocument();
    expect(within(open('S-2026-0124')).getByRole('link', { name: /^Оплатить/ })).toHaveAttribute('href', expect.stringMatching(/^\/invoices\?focus=/));
    expect(within(open('D-2026-0048')).getByRole('link', { name: /^Открыть договор/ })).toHaveAttribute('href', expect.stringMatching(/^\/contracts\?focus=/));
    expect(within(open('A-2026-0090')).getByRole('link', { name: /^Открыть акт/ })).toHaveAttribute('href', expect.stringMatching(/^\/acts\?focus=/));

    await expectNoAxeViolations();
  });

  it('мультивыбор в каталоге: выбор товаров, плашка и переход в форму запроса', async () => {
    signedIn();
    const user = userEvent.setup();
    const { router } = renderApp('/catalog');
    await heading('Каталог');

    const list = await screen.findByRole('list', { name: 'Позиции каталога' });
    const bearing = within(list).getByRole('link', { name: 'Подшипник 6205-2RS' }).closest('article') as HTMLElement;
    const addBearing = within(bearing).getByRole('button', { name: 'В заявку: Подшипник 6205-2RS' });

    await user.click(addBearing);
    expect(within(bearing).getByRole('button', { name: 'Убрать из заявки: Подшипник 6205-2RS' })).toBeInTheDocument();

    const bar = await screen.findByRole('region', { name: 'Выбрано: 1' });
    expect(within(bar).getByText('Выбрано: 1')).toBeInTheDocument();

    await user.click(within(bar).getByRole('button', { name: 'Оформить заявку (1)' }));
    await heading('Новая заявка');
    expect(router.state.location.pathname).toBe('/requests/new');
    expect(screen.getByLabelText('Строка 1')).toHaveValue('Подшипник 6205-2RS');
  });

  it('документы: поиск фильтрует список', async () => {
    signedIn();
    const user = userEvent.setup();
    renderApp('/documents');
    await heading('Документы');

    const searchInput = await screen.findByRole('searchbox', { name: 'Поиск документов' });
    await user.type(searchInput, 'D-2026-0048');

    const list = screen.getByRole('list', { name: 'Документы' });
    expect(within(list).getAllByRole('listitem')).toHaveLength(1);
    expect(within(list).getByText(/D-2026-0048/)).toBeInTheDocument();

    await user.clear(searchInput);
    await user.type(searchInput, 'несуществующий-файл');
    expect(await screen.findByText('Ничего не найдено')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Сбросить поиск' }));
    expect(within(screen.getByRole('list', { name: 'Документы' })).getAllByRole('listitem')).toHaveLength(9);
  });
});
