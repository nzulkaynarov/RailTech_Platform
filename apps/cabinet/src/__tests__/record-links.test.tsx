import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { contextHref } from '@/lib/messages';
import { docLinkSection, recordPath, recordSection } from '@/lib/recordLinks';
import { renderApp, signedIn } from '@/test/render';
import { heading, showAllDecisions } from '@/test/screens';

describe('ФРОНТ-1.9: ссылка открывает запись, а не раздел', () => {
  it('помощник: запись — раздел со ?focus=, раздел целиком — без него', () => {
    expect(recordPath('invoice', 603)).toBe('/invoices?focus=603');
    expect(recordPath('contract', '12')).toBe('/contracts?focus=12');
    expect(recordPath('act', 7)).toBe('/acts?focus=7');
    expect(recordSection('contract')).toBe('/contracts');
  });

  it('метка документа в чате: счёт и акт ведут к своей строке, а не к списку', () => {
    expect(contextHref({ kind: 'invoice', id: 603, number: 'S-1' })).toBe('/invoices?focus=603');
    expect(contextHref({ kind: 'act', id: 9, number: 'A-1' })).toBe('/acts?focus=9');
  });

  it('«Открыть кабинет» со страницы письма: раздел вида документа, а не «Заявки»', () => {
    expect(docLinkSection('quote')).toBe('/quotes');
    expect(docLinkSection('contract')).toBe('/contracts');
    expect(docLinkSection('invoice')).toBe('/invoices');
    expect(docLinkSection('act')).toBe('/acts');
    expect(docLinkSection('supplier_order')).toBe('/partner/orders');
    expect(docLinkSection('something_new')).toBe('/');
  });

  it.each([
    ['S-2026-0124', 'Оплатить', '/invoices', 'Счета'],
    ['D-2026-0048', 'Открыть договор', '/contracts', 'Договоры'],
    ['A-2026-0090', 'Открыть акт', '/acts', 'Акты'],
  ])('«Что от вас нужно» → %s: кнопка открывает раздел, выделена строка этой записи', async (number, button, path, title) => {
    signedIn();
    const user = userEvent.setup();
    const { router } = renderApp('/');
    await heading('Что от вас нужно');
    const list = (await screen.findByRole('list', { name: 'Что от вас нужно' })).parentElement as HTMLElement;
    await showAllDecisions(list);
    const row = within(list).getByText(number).closest('li') as HTMLElement;
    await user.click(within(row).getByRole('link', { name: new RegExp(`^${button}`) }));
    await waitFor(() => expect(router.state.location.pathname).toBe(path));
    expect(router.state.location.search).toMatch(/^\?focus=\d+$/);
    await heading(title);
    const focused = await waitFor(() => {
      const row = document.querySelector('[aria-current="true"]');
      expect(row).not.toBeNull();
      return row as HTMLElement;
    });
    expect(focused).toHaveTextContent(number);
  });
});
