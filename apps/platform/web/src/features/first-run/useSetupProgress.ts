import { visibleSteps } from "../../entities/setup/steps";
import { cardFact } from "../../entities/status/facts";
import type { IntegrationCardKey, StatusFact } from "../../shared/api/generated/model";
import { useGetIntegrationsOverview } from "../../shared/api/generated/platform-bff";
import { useSetupBannerState } from "./useSetupBanner";

const CARDS: readonly IntegrationCardKey[] = ["erp", "telegram", "mail", "models"];

/**
 * Прогресс первого запуска для мастера и «Состояния»: шаги, право сотрудника на них и счёт приносит сервер — те же, что в
 * баннере (SETUP-BANNER-1). Слово «Работает» у шагов служб — из обзора «Сервисов» (`entities/status`). Зовётся только у
 * администратора: остальным чек-лист не отдаётся.
 */
export function useSetupProgress(options: { fresh?: boolean } = {}) {
  const { allowed, checklist, view } = useSetupBannerState(options);
  const overview = useGetIntegrationsOverview({
    query: { enabled: allowed, staleTime: 30_000, retry: false },
  });
  const facts: Partial<Record<IntegrationCardKey, StatusFact>> = Object.fromEntries(
    CARDS.map((key) => [key, cardFact(overview.data, key)]),
  );
  const data = checklist.data;
  // Пока обзор «Сервисов» не ответил, слова шагов служб неизвестны: список не строим (не «Готово» на мигание)
  const steps = data && !overview.isPending ? visibleSteps(data, facts) : [];
  const next = steps.find((s) => s.state === "todo" && s.can);
  return { checklist, overview, steps, next, count: view?.count ?? null };
}
