import type { QueryClient } from "@tanstack/react-query";

import {
  getGetCounterpartyCountsQueryKey,
  getListCounterpartiesQueryKey,
} from "../../../shared/api/generated/platform-bff";

/** Таблица «Контрагенты» и числа её видов устарели: компания заведена, роль, отметка или тест-признак изменились. */
export function invalidateCounterpartyTables(queryClient: QueryClient): void {
  void queryClient.invalidateQueries({ queryKey: getListCounterpartiesQueryKey() });
  void queryClient.invalidateQueries({ queryKey: getGetCounterpartyCountsQueryKey() });
}

/**
 * Люди компании показаны на двух вкладках одной карточки, и вкладки остаются смонтированными: после правки
 * перечитывается то, из чего берёт другая вкладка. «Заявки и проекты» — карточка клиента CRM.
 */
export function invalidateClientPeople(queryClient: QueryClient): void {
  invalidateByPrefix(queryClient, "/api/v1/crm/clients/");
}

/** «Обзор» — компания ERP (по своему номеру и по клиенту CRM). */
export function invalidateCounterpartyPeople(queryClient: QueryClient): void {
  invalidateByPrefix(queryClient, "/api/v1/people/counterparties/");
  invalidateByPrefix(queryClient, "/api/v1/people/clients/");
}

function invalidateByPrefix(queryClient: QueryClient, prefix: string): void {
  void queryClient.invalidateQueries({
    predicate: (query) => String(query.queryKey[0]).startsWith(prefix),
  });
}
