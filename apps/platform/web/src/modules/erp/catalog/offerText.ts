import type { TFunction } from "i18next";

import { EMPTY_VALUE, positiveOrNull } from "../../../shared/lib/format";

/** Срок поставки предложения: нулевой срок не показываем («со склада 0 дн.»), нет ни одного — «—» (§17.8). */
export function offerLeadText(
  t: TFunction,
  offer: { in_stock_lead_days: number | null; order_lead_days: number | null },
): string {
  const stock = positiveOrNull(offer.in_stock_lead_days);
  const order = positiveOrNull(offer.order_lead_days);
  if (stock !== null && order !== null) return t("offers.leadValue", { stock, order });
  if (stock !== null) return t("offers.leadStock", { count: stock });
  if (order !== null) return t("offers.leadOrder", { count: order });
  return EMPTY_VALUE;
}

/** Квота и минимальный заказ: «0 шт., от 1» не показываем — нет квоты и минимума, значит «—». */
export function offerQuotaText(
  t: TFunction,
  offer: { quota_qty: number | null; min_order_qty: number | null },
): string {
  const qty = positiveOrNull(offer.quota_qty);
  const min = positiveOrNull(offer.min_order_qty);
  if (qty !== null) return t("offers.quotaValue", { qty, min: min ?? 1 });
  if (min !== null && min > 1) return t("offers.minOnly", { min });
  return EMPTY_VALUE;
}
