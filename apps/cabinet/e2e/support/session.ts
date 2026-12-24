import type { Page } from '@playwright/test';

/** «Today» of the mock fixtures, as in vitest. */
const FIXTURE_NOW = new Date('2026-10-14T12:00:00+05:00');

/** The portal mock as the walk opens it: a fixed day, no Telegram script, a signed-in client unless a guest. */
export async function prepare(page: Page, guest: boolean): Promise<void> {
  await page.clock.setFixedTime(FIXTURE_NOW);
  await page.route('https://telegram.org/**', (route) => route.fulfill({ contentType: 'text/javascript', body: '' }));
  await page.addInitScript(
    (session) => {
      if (session) window.sessionStorage.setItem('cabinet.mock.session', session);
      window.localStorage.setItem('cabinet.language', 'ru');
    },
    guest ? '' : JSON.stringify({ role: 'actor', auth_method: 'magic_link', dataset: 'demo' }),
  );
}
