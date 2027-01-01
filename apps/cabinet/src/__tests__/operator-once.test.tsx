import { act, screen } from '@testing-library/react';
import { http, HttpResponse } from 'msw';

import { portalServer } from '@/mocks/server';
import { renderApp, signedIn } from '@/test/render';

/** SRV-LIMITS-1: марку оператора кабинет спрашивает один раз за сессию, а не на каждом экране. */
describe('марка оператора — один запрос на кабинет', () => {
  const PAGES = ['/messages', '/documents', '/deals/35'];

  function countOperator(answer: () => Response) {
    const calls = { count: 0 };
    portalServer.use(
      http.get('*/api/portal/v1/operator', () => {
        calls.count += 1;
        return answer();
      }),
    );
    return calls;
  }

  async function walk(router: ReturnType<typeof renderApp>['router']) {
    for (const path of PAGES) {
      await act(() => router.navigate(path));
      await screen.findByRole('heading', { level: 1 }, { timeout: 5000 });
    }
  }

  afterEach(() => vi.useRealTimers());

  it('переходы по трём экранам и позже — один GET /operator', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const calls = countOperator(() => HttpResponse.json({ name: 'RailTech', bot_username: 'demo_bot', logo_url: null }));
    signedIn();
    const { router } = renderApp('/');
    await screen.findByRole('heading', { level: 1 }, { timeout: 5000 });

    await walk(router);
    await act(() => vi.advanceTimersByTimeAsync(11 * 60_000));
    await walk(router);

    expect(calls.count).toBe(1);
  });

  it('сбой не повторяется на каждом экране, марка не пустая; повтор — через минуту', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const calls = countOperator(() => HttpResponse.json({}, { status: 429 }));
    signedIn();
    const { router } = renderApp('/');
    await screen.findByRole('heading', { level: 1 }, { timeout: 5000 });

    await walk(router);

    expect(calls.count).toBe(1);
    expect(document.querySelector('svg.lucide-layout-grid')).not.toBeNull();

    await act(() => vi.advanceTimersByTimeAsync(61_000));
    expect(calls.count).toBe(2);
  });
});
