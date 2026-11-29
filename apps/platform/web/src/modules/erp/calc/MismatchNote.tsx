import { useTranslation } from "react-i18next";

import type { CalcMismatch } from "../../../shared/api/generated/model";

/** СОПОСТ-1: числа с единицами у клиента и в карточке расходятся — предупреждение, выбору не мешает. */
export function MismatchNote({ items }: { items: readonly CalcMismatch[] | undefined }) {
  const { t } = useTranslation("calc");
  if (!items || items.length === 0) return null;
  return (
    <span className="pf-calc-mismatch" role="note">
      {items
        .map((item) => t("match.mismatch", { unit: item.unit, asked: item.asked, card: item.card }))
        .join(" · ")}
    </span>
  );
}
