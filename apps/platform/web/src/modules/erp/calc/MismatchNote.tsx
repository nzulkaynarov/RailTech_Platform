import { useTranslation } from "react-i18next";

import type { CalcMismatch } from "../../../shared/api/generated/model";
import { formatMismatchValues } from "../../../shared/lib/mismatchValues";
import { useFormat } from "../../../shared/lib/useFormat";

/** СОПОСТ-1: числа с единицами у клиента и в карточке расходятся — предупреждение, выбору не мешает. */
export function MismatchNote({ items }: { items: readonly CalcMismatch[] | undefined }) {
  const { t } = useTranslation("calc");
  const format = useFormat();
  if (!items || items.length === 0) return null;
  return (
    <span className="pf-calc-mismatch" role="note">
      {items
        .map((item) =>
          t("match.mismatch", {
            unit: item.unit,
            asked: formatMismatchValues(item.asked, format.qty),
            card: formatMismatchValues(item.card, format.qty),
          }),
        )
        .join(" · ")}
    </span>
  );
}
