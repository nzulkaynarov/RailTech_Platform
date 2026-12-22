import { screen } from '@testing-library/react';

import { renderApp, signedIn } from '@/test/render';

describe('can_act', () => {
  it('с правом действовать — «Новый запрос» есть, плашки «только просмотр» нет', async () => {
    signedIn('actor');
    renderApp('/requests');
    await screen.findByRole('heading', { level: 1, name: 'Заявки' });
    expect(screen.getByRole('link', { name: 'Новая заявка' })).toHaveAttribute('href', '/requests/new');
    expect(screen.queryByText(/Только просмотр/)).not.toBeInTheDocument();
  });

  it('без права (can_act=false) — действия скрыты, видна плашка «только просмотр»', async () => {
    signedIn('viewer');
    window.localStorage.setItem('cabinet.language', 'ru'); // явный выбор перекрывает язык контакта
    renderApp('/requests');
    await screen.findByRole('heading', { level: 1, name: 'Заявки' });
    expect(screen.queryByRole('link', { name: 'Новая заявка' })).not.toBeInTheDocument();
    const banner = await screen.findByText(/Только просмотр\./);
    expect(banner.closest('[role="status"]')).toHaveTextContent('Принимать и подтверждать могут: Алишер Каримов, Нигора Рахимова');
  });
});
