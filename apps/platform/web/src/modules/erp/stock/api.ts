import { useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { useTranslation } from "react-i18next";

import { useReasonText } from "../../../shared/api/actionError";
import type { SupplierOrderStatus } from "../../../shared/api/generated/model";
import type { QueryStateLabels } from "../../../shared/ui/FormParts";

/** Всё, что меняют склад и закупки: остатки, заказы, расчёт (колонка «Склад»), очередь и счётчики. */
const PREFIXES = [
  "/api/v1/erp/stock",
  "/api/v1/erp/calc",
  "/api/v1/erp/price-requests",
  "/api/v1/queue",
  "/api/v1/menu-counters",
  "/api/v1/notifications",
];

/** После действия: перезапрашивает склад, заказы, расчёт, очередь и счётчики. */
export function useRefreshStock(): () => void {
  const client = useQueryClient();
  return useCallback(() => {
    void client.invalidateQueries({
      predicate: (query) => {
        const head = query.queryKey[0];
        return typeof head === "string" && PREFIXES.some((prefix) => head.startsWith(prefix));
      },
    });
  }, [client]);
}

/** Путь карточки заказа в SPA: бизнес-номер ЗП, а не внутренний id (SPEC-v3 §2.2). */
export function orderPath(number: string): string {
  return `/erp/stock/${encodeURIComponent(number)}`;
}

export const ORDER_STATUSES: readonly SupplierOrderStatus[] = [
  "draft",
  "sent",
  "confirmed",
  "received",
  "cancelled",
];

/** Отказ словами — общий разбор причин `shared/api/actionError` со словарём `stock:errors` (СНАБ-1). */
export function useErrorText(): (error: unknown) => string {
  return useReasonText("stock", "conflict");
}

/** Тексты состояний запроса склада: не загрузилось, ERP не отвечает, нет права. */
export function useStateLabels(): QueryStateLabels {
  const { t } = useTranslation("stock");
  return {
    retry: t("load.retry"),
    loadError: { title: t("load.loadError.title"), text: t("load.loadError.text") },
    unavailable: { title: t("load.unavailable.title"), text: t("load.unavailable.text") },
    forbidden: { title: t("load.forbidden.title"), text: t("load.forbidden.text") },
  };
}

/** Без пробелов и перевода строки; пустая строка — undefined (поля формы, которых может не быть). */
export function clean(value: string | undefined | null): string | undefined {
  const trimmed = (value ?? "").trim();
  return trimmed === "" ? undefined : trimmed;
}

/** «10 компл.» — количество в единице строки заказа (СЦ-10); без единицы — число. */
export function withUnit(amount: string, unit: string | null | undefined): string {
  return unit ? `${amount} ${unit}` : amount;
}
