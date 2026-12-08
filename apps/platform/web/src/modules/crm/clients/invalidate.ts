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
