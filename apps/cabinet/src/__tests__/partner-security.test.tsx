import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';

import { NAV_ITEMS, navItemFor } from '@/app/nav';
import * as fixtures from '@/mocks/fixtures';
import { portalServer } from '@/mocks/server';
import { renderApp, signedIn } from '@/test/render';
import { expectNoAxeViolations, heading } from '@/test/screens';

const PARTNER = { roles: ['partner'] as ['partner'], modules: ['my_products', 'letters', 'messages', 'profile'] };
const SECURITY = { name: 'Безопасность' };
const JOURNAL = 'Журнал безопасности компании';
const SIGN_INS = { name: 'Входы с новых устройств' };

/** `/me` of a primary contact who is neither an administrator nor able to act, or of an ordinary contact. */
function meAs(changes: Partial<typeof fixtures.contactActor>) {
  const contact = { ...fixtures.contactActor, ...changes };
  portalServer.use(
    http.get('*/api/portal/v1/me', () => HttpResponse.json(fixtures.meFor(contact, 'magic_link', PARTNER))),
  );
}

describe('a supplier company: security journal and words', () => {
  it('«Профиль» → «Безопасность»: the journal, and ending a sign-in from a new device', async () => {
    signedIn('actor', 'demo', PARTNER);
    const user = userEvent.setup();
    renderApp('/profile#security');
    await heading('Профиль');

    expect(await screen.findByRole('heading', SECURITY)).toBeInTheDocument();
    const journal = await screen.findByRole('list', { name: JOURNAL });
    await user.click(within(journal).getByRole('button', { name: 'Завершить вход' }));
    expect(await screen.findByText('Вход завершён')).toBeInTheDocument();
    await waitFor(() => expect(within(journal).queryByRole('button', { name: 'Завершить вход' })).toBeNull());
    await expectNoAxeViolations();
  });

  it('the primary contact who is not an administrator gets the new-device sign-ins only, named so', async () => {
    signedIn('actor', 'demo', PARTNER);
    meAs({ is_admin: false, is_primary: true });
    portalServer.use(
      http.get('*/api/portal/v1/company/security-log', () =>
        HttpResponse.json({
          items: [
            {
              id: 7,
              event_type: 'login_new_device',
              created_at: new Date().toISOString(),
              actor_name: 'Demo Colleague',
              actor_email: 'colleague@example.uz',
              ip_address: '203.0.113.20',
              user_agent: 'Chrome',
              target_name: null,
              details: 'Chrome · Windows',
              can_end_session: true,
            },
          ],
        }),
      ),
    );
    renderApp('/profile');
    expect(await screen.findByRole('heading', SIGN_INS)).toBeInTheDocument();
    expect(await screen.findByRole('list', SIGN_INS)).toBeInTheDocument();
    expect(screen.queryByRole('heading', SECURITY)).toBeNull();
    expect(screen.queryByText(JOURNAL)).toBeNull();
    await expectNoAxeViolations();
  });

  it('an ordinary contact has no journal', async () => {
    signedIn('actor', 'demo', PARTNER);
    meAs({ is_admin: false, is_primary: false });
    renderApp('/profile');
    await heading('Профиль');
    expect(screen.queryByRole('heading', SECURITY)).toBeNull();
  });

  it('a company with the «Компания» section keeps the journal there, not in the profile', async () => {
    signedIn();
    renderApp('/profile');
    await heading('Профиль');
    expect(screen.queryByRole('heading', SECURITY)).toBeNull();
  });

  it.each([
    ['partner', PARTNER, /подтверждать заказы на поставку/, 'Может действовать за компанию'],
    ['client', undefined, /принимать предложения/, 'Полномочия подтверждены'],
    [
      'client and partner',
      { roles: ['client', 'partner'] as ['client', 'partner'], modules: [...fixtures.CLIENT_ACCESS.modules, 'my_products'] },
      /принимать предложения.*подтверждать заказы на поставку/,
      'Полномочия подтверждены',
    ],
  ])('rights are worded by role: %s', async (_name, access, rights, badge) => {
    signedIn('actor', 'demo', access);
    renderApp('/profile');
    await heading('Профиль');
    expect(screen.getByText(rights)).toBeInTheDocument();
    expect(screen.getByText(badge)).toBeInTheDocument();
    if (access === PARTNER) expect(screen.queryByText(/принимать предложения/)).toBeNull();
  });
});

/** `SCREEN_MODULES` of ERP (`portal/services/doors.py`) chooses where a notice leads: it must repeat the Cabinet menu. */
async function erpScreens(): Promise<(readonly [string, string])[]> {
  // the Cabinet has no node types (tsconfig.app): the module is taken dynamically, by name; vitest runs from apps/cabinet
  const fs = (await import('node:fs' as string)) as { readFileSync: (path: string, encoding: string) => string };
  const doors = fs.readFileSync('../erp/backend/portal/services/doors.py', 'utf8');
  const start = doors.indexOf('SCREEN_MODULES = {');
  const table = doors.slice(start, doors.indexOf('}', start));
  return [...table.matchAll(/"(\/[^"]+)": "([a-z_]+)"/g)].map(([, to, module]) => [to!, module!] as const);
}

describe('ERP links only to screens of the session modules', () => {
  it('every ERP screen is opened by the same module as in the menu, and every menu screen is there', async () => {
    const screens = await erpScreens();
    expect(screens.length).toBeGreaterThan(NAV_ITEMS.length - 1);
    for (const [to, module] of screens) expect([to, navItemFor(to)?.module]).toEqual([to, module]);
    expect(screens.map(([to]) => to)).toEqual(expect.arrayContaining(NAV_ITEMS.map((item) => item.to)));
  });
});
