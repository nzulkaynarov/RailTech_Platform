import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { axe } from 'vitest-axe';

import { renderApp } from '@/test/render';
import * as fixtures from '@/mocks/fixtures';

describe('публичная проверка документа (/v/:code)', () => {
  it('валидный документ: отображает бейдж подлинности, реквизиты, подписанта и хеш', async () => {
    const { container } = renderApp('/v/doc-verify-12345');

    expect(await screen.findByTestId('status-valid')).toBeInTheDocument();
    expect(screen.getByText('Подлинность подтверждена')).toBeInTheDocument();
    expect(screen.getByText('Официальный документ, выпущен и подписан нашей компанией')).toBeInTheDocument();

    expect(screen.getByText('ИСХ-042/26')).toBeInTheDocument();
    expect(screen.getByText('OOO «RailTech»')).toBeInTheDocument();
    expect(screen.getByText('Иванов Иван Иванович')).toBeInTheDocument();
    expect(screen.getByText('Генеральный директор')).toBeInTheDocument();
    expect(screen.getByText('на основании Устава')).toBeInTheDocument();
    expect(screen.getByText(fixtures.mockDocumentVerification.sha256_hash!)).toBeInTheDocument();

    // axe audit
    expect((await axe(container)).violations).toEqual([]);
  });

  it('отозванный документ: отображает предупреждение об отзыве и причину', async () => {
    renderApp('/v/revoked');

    expect(await screen.findByTestId('status-revoked')).toBeInTheDocument();
    expect(screen.getByText('Документ отозван')).toBeInTheDocument();
    expect(screen.getByText('Этот документ был отозван и утратил юридическую силу')).toBeInTheDocument();
    expect(
      screen.getByText(/Отозван в связи с отменой доверенности/),
    ).toBeInTheDocument();
  });

  it.each([
    ['quote-valid', 'status-valid', 'Документ подлинный', /^Предложение действует до 20 дек\. 2026 г\.$/, 'Действует'],
    ['quote-expired', 'status-expired', 'Срок истёк', /закончился/, 'Срок истёк'],
    ['quote-superseded', 'status-superseded', 'Заменено новой версией', /^Заменено версией 2 от 24 нояб\. 2026 г\.$/, 'Заменено новой версией'],
  ])('коммерческое предложение %s: показывает своё состояние', async (code, testId, badge, sub, state) => {
    const { container } = renderApp(`/v/${code}`);

    expect(await screen.findByTestId(testId)).toBeInTheDocument();
    expect(screen.getAllByText(badge).length).toBeGreaterThan(0);
    expect(screen.getByText(sub)).toBeInTheDocument();
    expect(screen.getByText('QT-2026/014')).toBeInTheDocument();
    expect(screen.getByTestId('quote-recipient')).toHaveTextContent('ООО «Вектор»');
    expect(screen.getByTestId('quote-total')).toHaveTextContent('48');
    expect(screen.getByTestId('quote-state')).toHaveTextContent(state);
    // Неподписанное КП: ни подписанта, ни хеша, ни проверки файла.
    expect(screen.queryByText('Подписант')).not.toBeInTheDocument();
    expect(screen.queryByText('SHA-256')).not.toBeInTheDocument();
    expect(screen.queryByText('Основание полномочий')).not.toBeInTheDocument();
    expect(screen.queryByText('Дата и время подписи')).not.toBeInTheDocument();
    expect(screen.queryByText('Проверка целостности файла')).not.toBeInTheDocument();
    expect(screen.getByText('Кому')).toBeInTheDocument();
    expect(screen.getByText('Итого')).toBeInTheDocument();
    expect(screen.queryByText(/уточните у менеджера/)).not.toBeInTheDocument();
    expect((await axe(container)).violations).toEqual([]);
  });

  it('заменённое предложение без известной даты: под бейджем нет строки', async () => {
    renderApp('/v/quote-superseded-nodate');

    expect(await screen.findByTestId('status-superseded')).toBeInTheDocument();
    expect(screen.queryByText(/Новая версия выпущена/)).not.toBeInTheDocument();
    expect(screen.getByTestId('status-superseded').querySelector('p')).toBeNull();
  });

  it.each(['quote-declined', 'quote-declined-superseded'])('%s: отказ клиента — не «отозван»', async (code) => {
    const { container } = renderApp(`/v/${code}`);
    const superseded = code === 'quote-declined-superseded';

    expect(await screen.findByTestId(superseded ? 'status-superseded' : 'status-declined')).toBeInTheDocument();
    expect(screen.queryByTestId('status-revoked')).not.toBeInTheDocument();
    expect(screen.queryByText('Документ отозван')).not.toBeInTheDocument();
    expect(screen.getByTestId('quote-state')).toHaveTextContent(
      superseded ? 'Заменено новой версией' : 'Клиент отклонил предложение',
    );
    if (superseded) expect(screen.getByText(/^Заменено версией 2 от 24 нояб\. 2026 г\.$/)).toBeInTheDocument();
    expect((await axe(container)).violations).toEqual([]);
  });

  it('закрытое нами предложение отозвано и не показывает «Действует»', async () => {
    renderApp('/v/quote-withdrawn');

    expect(await screen.findByTestId('status-revoked')).toBeInTheDocument();
    expect(screen.queryByTestId('status-valid')).not.toBeInTheDocument();
    expect(screen.getByText('Предложение закрыто вместе с заявкой', { exact: false })).toBeInTheDocument();
    expect(screen.getByTestId('quote-state')).toHaveTextContent('Документ отозван');
  });

  it('отозванное нами КП (без новой версии) — «отозвано», не «действителен»; причина — кодом', async () => {
    const { default: i18n } = await import('@/i18n');
    try {
      renderApp('/v/quote-withdrawn-ours');
      expect(await screen.findByTestId('status-revoked')).toBeInTheDocument();
      expect(screen.queryByTestId('status-valid')).not.toBeInTheDocument();
      expect(screen.getByText('Отправитель отозвал предложение, чтобы его исправить', { exact: false })).toBeInTheDocument();
    } finally {
      await i18n.changeLanguage('ru');
    }
  });

  it('причина отзыва КП приходит кодом и показывается на языке клиента (uz/en)', async () => {
    const { default: i18n } = await import('@/i18n');
    try {
      await i18n.changeLanguage('en');
      renderApp('/v/quote-withdrawn');
      expect(await screen.findByText('Proposal closed together with the request', { exact: false })).toBeInTheDocument();
      expect(screen.queryByText('Предложение закрыто вместе с заявкой', { exact: false })).not.toBeInTheDocument();
    } finally {
      await i18n.changeLanguage('ru');
    }
  });

  it('неизвестный код: 404 экран «Документ не найден»', async () => {
    const { container } = renderApp('/v/unknown-code-999');

    expect(await screen.findByText('Документ не найден')).toBeInTheDocument();
    expect(
      screen.getByText(/Документ с кодом «unknown-code-999» не найден в системе/),
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /На главную/ })).toHaveAttribute('href', '/');

    expect((await axe(container)).violations).toEqual([]);
  });

  it('превышение лимита: 429 экран «Слишком много запросов»', async () => {
    renderApp('/v/rate-limited');

    expect(await screen.findByText('Слишком много запросов')).toBeInTheDocument();
    expect(screen.getByText(/Превышен лимит запросов на проверку документов/)).toBeInTheDocument();
  });

  it('проверка целостности файла: вычисление SHA-256 и проверка совпадения', async () => {
    const user = userEvent.setup();
    renderApp('/v/doc-verify-12345');

    await screen.findByTestId('status-valid');

    // Create a dummy file with specific content
    const content = 'RailTech Official Document Content';
    const file = new File([content], 'letter.pdf', { type: 'application/pdf' });

    // Calculate actual hash of this content
    const buffer = await file.arrayBuffer();
    const hashBuffer = await crypto.subtle.digest('SHA-256', buffer);
    const expectedHash = Array.from(new Uint8Array(hashBuffer))
      .map((b) => b.toString(16).padStart(2, '0'))
      .join('');

    const input = document.getElementById('verify-file') as HTMLInputElement;
    expect(input).toBeInTheDocument();

    // First: file that does not match the fixture's sha256_hash
    await user.upload(input, file);

    const mismatchBox = await screen.findByTestId('hash-result');
    expect(mismatchBox).toBeInTheDocument();
    expect(screen.getByText('Файл отличается от подписанного оригинала: его изменили или он повреждён.')).toBeInTheDocument();
    expect(screen.getByText(expectedHash)).toBeInTheDocument();
  });

  it('копирование хеша в буфер обмена', async () => {
    const user = userEvent.setup();
    const writeText = vi.fn().mockResolvedValue(undefined);
    const original = navigator.clipboard;
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });

    try {
      renderApp('/v/doc-verify-12345');

      await screen.findByTestId('status-valid');
      const copyBtn = screen.getByRole('button', { name: /Скопировать хеш/ });
      await user.click(copyBtn);

      expect(writeText).toHaveBeenCalledWith(fixtures.mockDocumentVerification.sha256_hash);
      expect(await screen.findByText('Скопировано')).toBeInTheDocument();
    } finally {
      Object.defineProperty(navigator, 'clipboard', { configurable: true, value: original });
    }
  });
});
