import type { PriceRequestLine } from "../../../shared/api/generated/model";

/** «Профиль · 20 000 т; Накладка · 5 шт.»: количество с разрядами и единицей строки, а не голое число. */
export function priceRequestLinesText(
  lines: readonly Pick<PriceRequestLine, "name" | "quantity" | "unit">[],
  qty: (value: number) => string,
): string {
  return lines.map((l) => `${l.name} · ${qty(l.quantity)}${l.unit ? ` ${l.unit}` : ""}`).join("; ");
}
