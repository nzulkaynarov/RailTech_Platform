import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { HttpResponse, http } from 'msw';
import { deliveries } from '@/mocks/fixtures';
import { portalServer } from '@/mocks/server';
import { renderApp, signedIn } from '@/test/render';
import { captureBody, expectNoAxeViolations, failWith, heading, requestLog } from '@/test/screens';

const LINE = 'Редуктор червячный NMRV 063';

async function openDeliveries() {
  renderApp('/deliveries');
  await heading('Поставки');
  await screen.findByRole('list', { name: 'Проект ПР-2026-035' });
}

describe('Приёмка поставки по строкам', () => {
  it('кнопки только у строк в статусе «Доставлено»; принятые и оспоренные показаны со статусом, датой и замечанием', async () => {
    signedIn();
    await openDeliveries();

    expect(screen.getAllByRole('button', { name: /^Принять позицию / })).toHaveLength(1);
    // замечание подаётся и по строке выполненного проекта (ПР-2026-036)
    expect(screen.getAllByRole('button', { name: /^Есть замечания по позиции / })).toHaveLength(2);
    expect(screen.getByRole('button', { name: `Принять позицию ${LINE}` })).toBeInTheDocument();

    const deal35 = screen.getByRole('list', { name: 'Проект ПР-2026-035' });
    expect(within(deal35).getByText('Принято', { selector: 'span[data-slot="badge"], span' })).toBeInTheDocument();
    expect(within(deal35).getByText('Принято 27 сент. 2026 г., 10:15')).toBeInTheDocument();
    expect(within(deal35).getByText('Есть замечания', { selector: '[data-slot="badge"]' })).toBeInTheDocument();
    expect(within(deal35).getByText('Замечание: У двух канистр нарушена пломба')).toBeInTheDocument();
    expect(within(deal35).getByText('Замечание оставлено 27 сент. 2026 г., 10:20')).toBeInTheDocument();
    await expectNoAxeViolations();
  });

  it('претензия закрыта сотрудником: клиент видит своё замечание, итог и заметку, а не просто «Принято»', async () => {
    signedIn();
    const base = deliveries.find((line) => line.status === 'disputed')!;
    const settled = {
      ...base,
      status: 'accepted' as const,
      accepted_at: '2026-09-29T15:00:00+05:00',
      remark: 'Часть прокладок другого размера',
      resolution: 'replaced' as const,
      resolution_note: 'Заменили на складе, отправим повторно',
    };
    portalServer.use(
      http.get('*/api/portal/v1/deliveries', () =>
        HttpResponse.json(deliveries.map((line) => (line.id === base.id ? settled : line))),
      ),
    );
    await openDeliveries();

    const deal35 = screen.getByRole('list', { name: 'Проект ПР-2026-035' });
    expect(within(deal35).getByText('Замечание: Часть прокладок другого размера')).toBeInTheDocument();
    expect(within(deal35).getByText('Претензия закрыта 29 сент. 2026 г., 15:00: товар заменён')).toBeInTheDocument();
    expect(within(deal35).getByText('Заменили на складе, отправим повторно')).toBeInTheDocument();
    expect(within(deal35).queryByText('Принято 29 сент. 2026 г., 15:00')).not.toBeInTheDocument();
    await expectNoAxeViolations();
  });

  it('«Принять» → POST /deliveries/{id}/accept; тоста до запроса нет; строка становится «Принято»', async () => {
    signedIn();
    const user = userEvent.setup();
    const log = requestLog();
    await openDeliveries();
    expect(screen.queryByText(`Позиция «${LINE}» принята`)).not.toBeInTheDocument();
    expect(log.filter((entry) => entry.startsWith('POST'))).toEqual([]);

    await user.click(screen.getByRole('button', { name: `Принять позицию ${LINE}` }));
    const confirm = await screen.findByRole('dialog', { name: 'Принять позицию?' });
    expect(within(confirm).getByText(new RegExp(`Проект ПР-2026-035: «${LINE}»`))).toBeInTheDocument();
    expect(within(confirm).getByText(/Отменить приёмку нельзя/)).toBeInTheDocument();
    // the line ends with the quantity as the catalogue writes it: a unit like «шт.» brings its own period, the text adds none
    expect(confirm.textContent).toContain('6\u00a0шт');
    expect(confirm.textContent).not.toContain('6\u00a0шт.');
    expect(within(confirm).getByText(/Если что-то обнаружится позже — напишите менеджеру/)).toBeInTheDocument();
    expect(log.filter((entry) => entry.startsWith('POST'))).toEqual([]);
    await expectNoAxeViolations();
    await user.click(within(confirm).getByRole('button', { name: 'Принять' }));

    expect(await screen.findByText(`Позиция «${LINE}» принята`)).toBeInTheDocument();
    expect(log).toContain('POST /deliveries/105/accept');
    const deal35 = screen.getByRole('list', { name: 'Проект ПР-2026-035' });
    expect(await within(deal35).findByText('Принято 14 окт. 2026 г., 12:00')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: `Принять позицию ${LINE}` })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: `Есть замечания по позиции ${LINE}` })).not.toBeInTheDocument();
  });

  it('«Есть замечания»: причина обязательна, уходит в POST /dispute {reason}; отмена не шлёт запрос', async () => {
    signedIn();
    const user = userEvent.setup();
    const log = requestLog();
    const body = captureBody('/deliveries/105/dispute');
    await openDeliveries();

    await user.click(screen.getByRole('button', { name: `Есть замечания по позиции ${LINE}` }));
    const dialog = await screen.findByRole('dialog', { name: `Замечание по позиции «${LINE}»` });
    await user.click(within(dialog).getByRole('button', { name: 'Отправить замечание' }));
    expect(within(dialog).getByText(/Укажите причину/)).toBeInTheDocument();
    expect(log).not.toContain('POST /deliveries/105/dispute');

    await user.click(within(dialog).getByRole('button', { name: 'Отмена' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(log).not.toContain('POST /deliveries/105/dispute');
    expect(screen.queryByText('Замечание передано менеджеру')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: `Есть замечания по позиции ${LINE}` }));
    const again = await screen.findByRole('dialog');
    await user.type(within(again).getByLabelText('Причина замечания'), 'Повреждена упаковка');
    await user.click(within(again).getByRole('button', { name: 'Отправить замечание' }));

    expect(await screen.findByText('Замечание передано менеджеру')).toBeInTheDocument();
    expect(body.current).toEqual({ reason: 'Повреждена упаковка' });
    const deal35 = screen.getByRole('list', { name: 'Проект ПР-2026-035' });
    expect(await within(deal35).findByText('Замечание: Повреждена упаковка')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: `Принять позицию ${LINE}` })).not.toBeInTheDocument();
  });

  it.each([
    ['DELIVERY_LINE_NOT_ACCEPTABLE', 409, /уже нельзя принять или оспорить/],
    ['FORBIDDEN', 403, /нет права на это действие/],
    ['NOT_FOUND', 404, /Не найдено/],
    ['TOO_MANY_REQUESTS', 429, /Слишком много запросов/],
  ])('приёмка: %s (%i) — ошибка показана, строка не меняется', async (code, status, text) => {
    signedIn();
    failWith('post', '/deliveries/105/accept', status, code);
    const user = userEvent.setup();
    await openDeliveries();
    await user.click(screen.getByRole('button', { name: `Принять позицию ${LINE}` }));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Принять' }));
    expect(await within(dialog).findByText(text)).toBeInTheDocument();
    expect(screen.queryByText(`Позиция «${LINE}» принята`)).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Отмена' }));
    expect(screen.getByRole('button', { name: `Принять позицию ${LINE}` })).toBeEnabled();
  });

  it.each([
    ['dispute', 'Есть замечания по позиции', 'Отправить замечание'],
    ['accept', 'Принять позицию', 'Принять'],
  ])('окно устарело (%s): названа причина и кто записал, подтверждения нет, есть дорога к позиции', async (action, opener, submit) => {
    signedIn();
    const log = requestLog();
    portalServer.use(
      http.post(`*/api/portal/v1/deliveries/105/${action}`, () =>
        HttpResponse.json(
          {
            detail: 'DELIVERY_LINE_NOT_ACCEPTABLE',
            delivery_decision: { state: 'accepted', side: 'colleague', by: 'Демо Коллега', at: '2026-09-27T10:15:00+05:00' },
          },
          { status: 409 },
        ),
      ),
    );
    const user = userEvent.setup();
    await openDeliveries();
    await user.click(screen.getByRole('button', { name: `${opener} ${LINE}` }));
    const dialog = await screen.findByRole('dialog');
    if (action === 'dispute') await user.type(within(dialog).getByLabelText('Причина замечания'), 'Брак');
    const reads = () => log.filter((entry) => entry === 'GET /deliveries').length;
    const before = reads();
    await user.click(within(dialog).getByRole('button', { name: submit }));

    expect(
      await within(dialog).findByText(
        'Эта позиция уже принята. Кто записал: ваш коллега Демо Коллега, 27 сент. 2026 г., 10:15.',
      ),
    ).toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: submit })).not.toBeInTheDocument();
    expect(within(dialog).queryByText(/Отменить приёмку нельзя/)).not.toBeInTheDocument();
    expect(log.filter((entry) => entry.startsWith('POST'))).toHaveLength(1);
    await waitFor(() => expect(reads()).toBeGreaterThan(before));
    await expectNoAxeViolations();

    await user.click(within(dialog).getByRole('button', { name: 'Показать позицию' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await waitFor(() => expect(document.querySelector('[data-focused-row="true"]')).toHaveTextContent(LINE));
  });

  it('замечание: ошибка ERP остаётся в диалоге', async () => {
    signedIn();
    failWith('post', '/deliveries/105/dispute', 409, 'DELIVERY_LINE_NOT_ACCEPTABLE');
    const user = userEvent.setup();
    await openDeliveries();
    await user.click(screen.getByRole('button', { name: `Есть замечания по позиции ${LINE}` }));
    const dialog = await screen.findByRole('dialog');
    await user.type(within(dialog).getByLabelText('Причина замечания'), 'Брак');
    await user.click(within(dialog).getByRole('button', { name: 'Отправить замечание' }));
    expect(await within(dialog).findByText(/уже нельзя принять или оспорить/)).toBeInTheDocument();
    expect(screen.queryByText('Замечание передано менеджеру')).not.toBeInTheDocument();
  });

  it('выполненный проект (ПР-2026-036: запрос закрыт с исходом won, акт принят, счёт оплачен): «Принять» скрыто, замечание подаётся тем же окном', async () => {
    signedIn();
    const user = userEvent.setup();
    const body = captureBody('/deliveries/109/dispute');
    await openDeliveries();
    const done = 'Фильтр гидравлический HF-40';

    expect(screen.queryByRole('button', { name: `Принять позицию ${done}` })).not.toBeInTheDocument();
    expect(screen.queryByText(/приёмка закрыта/i)).not.toBeInTheDocument();
    // проект в исполнении (ПР-2026-035) обе кнопки сохраняет
    expect(screen.getByRole('button', { name: `Принять позицию ${LINE}` })).toBeInTheDocument();
    await expectNoAxeViolations();

    await user.click(screen.getByRole('button', { name: `Есть замечания по позиции ${done}` }));
    const dialog = await screen.findByRole('dialog', { name: `Замечание по позиции «${done}»` });
    await user.type(within(dialog).getByLabelText('Причина замечания'), 'Течёт по уплотнению');
    await user.click(within(dialog).getByRole('button', { name: 'Отправить замечание' }));

    expect(await screen.findByText('Замечание передано менеджеру')).toBeInTheDocument();
    expect(body.current).toEqual({ reason: 'Течёт по уплотнению' });
    expect(await screen.findByText('Замечание: Течёт по уплотнению')).toBeInTheDocument();
  });

  it('can_act=false: «Принять позицию» видна, недоступна и называет коллегу; статусы видны', async () => {
    signedIn('viewer');
    window.localStorage.setItem('cabinet.language', 'ru');
    const user = userEvent.setup();
    const log = requestLog();
    await openDeliveries();
    const accept = screen.getByRole('button', { name: `Принять позицию ${LINE}` });
    expect(accept).toHaveAttribute('aria-disabled', 'true');
    await user.click(accept);
    expect(await screen.findByTestId('no-right')).toHaveTextContent('Кто может: Алишер Каримов, Нигора Рахимова');
    expect(screen.getAllByText('Доставлено').length).toBeGreaterThan(0);
    expect(log.filter((entry) => entry.startsWith('POST'))).toEqual([]);
  });
});
