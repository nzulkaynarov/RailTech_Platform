import { type DefaultOptions, type Query, QueryClient, type QueryKey } from "@tanstack/react-query";

import { ApiError } from "../shared/api/errors";
import { isThrottled, THROTTLE_RETRIES, throttleSeconds } from "../shared/api/throttle";

/**
 * Повтор — один раз и не для ответов 4xx (401 `SESSION_EXPIRED`, 403, 404, 422 повтор не лечит). «Слишком много
 * запросов» (`user_throttled`) — повтор после названного ожидания (`retryDelay`).
 */
export function shouldRetry(failureCount: number, error: unknown): boolean {
  if (isThrottled(error)) return failureCount < THROTTLE_RETRIES;
  if (error instanceof ApiError && error.status >= 400 && error.status < 500) return false;
  return failureCount < 1;
}

/** Ждёт столько, сколько сказал сервер; прочие сбои — обычная растущая пауза. */
export function retryDelay(failureCount: number, error: unknown): number {
  if (isThrottled(error)) return throttleSeconds(error) * 1000;
  return Math.min(1000 * 2 ** failureCount, 30_000);
}

/**
 * Данные на месте при смене фильтра, вкладки и страницы (UX-1c, аудит 2026-10-30, S8): пока грузится ответ с новыми
 * параметрами того же адреса (`/api/v1/crm/leads` с другим `scope`), список показывает прежние строки
 * (`isPlaceholderData`), а не скелетон. Карточка другого объекта — другой адрес (`/crm/leads/L-2`): там прежние данные
 * не подставляются, чтобы не показать чужую карточку под новым номером.
 */
export function keepSamePathData(queryKey: QueryKey) {
  return (previous: unknown, previousQuery: Query | undefined): unknown =>
    previousQuery !== undefined && previousQuery.queryKey[0] === queryKey[0] ? previous : undefined;
}

/**
 * Клиент запросов Платформы: умолчания запросов и `keepSamePathData` для каждого запроса, где экран не задал своё.
 * Подстановка — через `defaultQueryOptions`: только там известен ключ запроса.
 */
export function createQueryClient(
  queries: NonNullable<DefaultOptions["queries"]> = {},
): QueryClient {
  const client = new QueryClient({
    defaultOptions: {
      queries: {
        retry: shouldRetry,
        retryDelay,
        refetchOnWindowFocus: true,
        staleTime: 5_000,
        ...queries,
      },
    },
  });
  const defaults = client.defaultQueryOptions.bind(client) as (options: unknown) => {
    placeholderData?: unknown;
    queryKey: QueryKey;
    queryHash?: string;
    refetchInterval?: unknown;
  };
  const withPlaceholder = (options: unknown) => {
    const defaulted = defaults(options);
    // a polled page with nothing to show, put off past its repeats, rests until the person presses
    // «retry»; these options are read again on every render, so the poll returns with the data
    const state = client.getQueryCache().get(defaulted.queryHash ?? "")?.state;
    if (state && state.data === undefined && isThrottled(state.error)) {
      defaulted.refetchInterval = false;
    }
    if (defaulted.placeholderData === undefined) {
      defaulted.placeholderData = keepSamePathData(defaulted.queryKey);
    }
    return defaulted;
  };
  client.defaultQueryOptions = withPlaceholder as unknown as QueryClient["defaultQueryOptions"];
  return client;
}
