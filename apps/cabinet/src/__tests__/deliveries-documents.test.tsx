import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';

import { i18nResources } from '@/i18n/locales';
import { setDownloadWait } from '@/lib/download';
import { documents } from '@/mocks/fixtures';
import { renderApp, signedIn } from '@/test/render';
import { portalServer } from '@/mocks/server';
import { expectNoAxeViolations, heading } from '@/test/screens';

afterEach(() => setDownloadWait(null));

describe('Поставки по строкам', () => {
  it('сгруппированы по сделке: статус, ожидаемая дата, трек', async () => {
    signedIn();
    renderApp('/deliveries');
    await heading('Поставки');
    const deal29 = await screen.findByRole('list', { name: 'Проект ПР-2026-029' });
    expect(within(deal29).getAllByRole('listitem')).toHaveLength(3);
    expect(screen.getByRole('link', { name: 'Проект ПР-2026-029' })).toHaveAttribute('href', '/deals/29');
    expect(screen.getByText(/Насос, задвижки и манометры/)).toBeInTheDocument();
    expect(within(deal29).getByText('Комплектуется')).toBeInTheDocument();
    expect(within(deal29).getByText('Ожидается 24 окт. 2026 г.')).toBeInTheDocument();
    expect(within(deal29).getByText('Готово к отгрузке')).toBeInTheDocument();
    expect(within(deal29).getByText('UZP-77815230')).toBeInTheDocument();
    expect(within(deal29).getByText('Отгружено 12 окт. 2026 г., 11:00')).toBeInTheDocument();
    expect(screen.getByText('Доставлено 3 из 4')).toBeInTheDocument();
    expect(within(screen.getByRole('list', { name: 'Проект ПР-2026-048' })).getByText('Дата уточняется')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Проект ПР-2026-035' })).toHaveAttribute('href', '/deals/35');
    await expectNoAxeViolations();
  });

  it('частичная отгрузка: сколько ушло и каждая накладная с перевозчиком', async () => {
    signedIn();
    renderApp('/deliveries');
    const deal29 = await screen.findByRole('list', { name: 'Проект ПР-2026-029' });
    const line = within(deal29).getByText('Задвижка 30с41нж Ду100').closest('li') as HTMLElement;
    expect(within(line).getByText('Отгружено 3 шт из 4 шт')).toBeInTheDocument();
    expect(within(line).getByText('UZP-77816001')).toBeInTheDocument();
    expect(within(line).getByText('UZP-77816002')).toBeInTheDocument();
    expect(within(line).getByText('Перевозчик: Демо Карго')).toBeInTheDocument();
    expect(within(line).getByText('Перевозчик: Демо Экспресс')).toBeInTheDocument();
    await expectNoAxeViolations();
  });

  // D-7 (FIX-51): на 390 px название сделки уходило на новую строку, и «·» висел перед «Заявка: …».
  it('название сделки — отдельный элемент, разделитель «·» декоративный и скрыт на узком экране', async () => {
    signedIn();
    renderApp('/deliveries');
    const deal29 = await screen.findByRole('list', { name: 'Проект ПР-2026-029' });
    const card = deal29.closest('[data-slot=card]') as HTMLElement;
    const title = within(card).getByText('Насос, задвижки и манометры');
    expect(title).toHaveClass('basis-full');
    const separator = card.querySelector('[aria-hidden="true"].hidden');
    expect(separator).toHaveTextContent('·');
    expect(separator).toHaveClass('sm:inline');
    expect(title.contains(separator)).toBe(false);
  });

  it('пусто', async () => {
    signedIn('actor', 'empty');
    renderApp('/deliveries');
    expect(await screen.findByText('Поставок пока нет')).toBeInTheDocument();
  });
});

describe('Документы', () => {
  it('фильтр по виду — запрос kind к ERP и адрес страницы', async () => {
    signedIn();
    const user = userEvent.setup();
    const { router } = renderApp('/documents');
    await heading('Документы');
    const list = await screen.findByRole('list', { name: 'Документы' });
    expect(within(list).getAllByRole('listitem')).toHaveLength(9);

    await user.click(screen.getByRole('combobox', { name: 'Вид документа' }));
    await user.click(await screen.findByRole('option', { name: 'Счета' }));
    await vi.waitFor(() => expect(screen.getByRole('combobox', { name: 'Вид документа' })).toHaveTextContent('Счета'));
    expect(await screen.findByText('Счёт № S-2026-0118')).toBeInTheDocument();
    expect(within(screen.getByRole('list', { name: 'Документы' })).getAllByRole('listitem')).toHaveLength(1);
    await vi.waitFor(() => expect(router.state.location.search).toBe('?kind=invoice'));
    await expectNoAxeViolations();
  });

  it('файл ещё не собран — «готовится», а не «0 Б»', async () => {
    const contract = documents.find((doc) => doc.title === 'Договор поставки № D-2026-0048');
    portalServer.use(http.get('*/documents', () => HttpResponse.json([{ ...contract, size_bytes: 0 }])));
    signedIn();
    renderApp('/documents');
    const list = await screen.findByRole('list', { name: 'Документы' });
    expect(within(list).getByText('Документ готовится…')).toBeInTheDocument();
    expect(within(list).queryByText(/^0\s/)).not.toBeInTheDocument();
  });

  it('скачать: 202 + Retry-After — «документ готовится», потом файл', async () => {
    signedIn();
    let release: () => void = () => undefined;
    setDownloadWait(() => new Promise<void>((resolve) => (release = resolve)));
    const user = userEvent.setup();
    renderApp('/documents');
    const button = await screen.findByRole('button', { name: 'Скачать: Договор поставки № D-2026-0048' });
    await user.click(button);
    expect(await within(button).findByText('Документ готовится…')).toBeInTheDocument();
    expect(button).toBeDisabled();
    expect(window.URL.createObjectURL).not.toHaveBeenCalled();
    release();
    await vi.waitFor(() => expect(window.URL.createObjectURL).toHaveBeenCalledTimes(1));
    expect(await within(button).findByText('Скачать')).toBeInTheDocument();
    vi.mocked(window.URL.createObjectURL).mockClear();
  });

  it('документ так и не готов — понятное сообщение, повторить позже', async () => {
    signedIn();
    setDownloadWait(() => Promise.resolve());
    const user = userEvent.setup();
    renderApp('/documents');
    await user.click(await screen.findByRole('button', { name: 'Скачать: Акт сверки за сентябрь 2026' }));
    expect(await screen.findByText('Документ ещё готовится. Попробуйте скачать через минуту.')).toBeInTheDocument();
    expect(window.URL.createObjectURL).not.toHaveBeenCalled();
  });

  // C-9 (аудит): поиск без совпадений не должен говорить «Документов пока нет» — документы есть.
  it('поиск без совпадений: «Ничего не найдено» и сброс поиска', async () => {
    signedIn();
    const user = userEvent.setup();
    renderApp('/documents');
    const list = await screen.findByRole('list', { name: 'Документы' });
    expect(within(list).getAllByRole('listitem')).toHaveLength(9);
    await user.click(screen.getByRole('searchbox', { name: 'Поиск документов' }));
    await user.paste('луноход');
    expect(await screen.findByText('Ничего не найдено')).toBeInTheDocument();
    expect(screen.getByText(/луноход/)).toBeInTheDocument();
    expect(screen.queryByText('Документов пока нет')).not.toBeInTheDocument();
    await expectNoAxeViolations();
    await user.click(screen.getByRole('button', { name: 'Сбросить поиск' }));
    expect(screen.getByRole('searchbox', { name: 'Поиск документов' })).toHaveValue('');
    expect(within(await screen.findByRole('list', { name: 'Документы' })).getAllByRole('listitem')).toHaveLength(9);
  });

  // D-7 (FIX-51): на 390 px плейсхолдер поиска обрезался («…названию или сдел»). Полная подпись — в aria-label.
  it.each(['ru', 'uz', 'en'] as const)('плейсхолдер поиска (%s) короткий — помещается в поле на 390 px', (language) => {
    const documents = (i18nResources[language].translation as { pages: { documents: { searchPlaceholder: string } } }).pages.documents;
    expect(documents.searchPlaceholder.length).toBeLessThanOrEqual(28);
  });

  it('пусто по виду и вообще', async () => {
    signedIn('actor', 'empty');
    renderApp('/documents?kind=waybill');
    expect(await screen.findByText('Документов этого вида нет')).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Показать все' }));
    expect(await screen.findByText('Документов пока нет')).toBeInTheDocument();
  });
});
