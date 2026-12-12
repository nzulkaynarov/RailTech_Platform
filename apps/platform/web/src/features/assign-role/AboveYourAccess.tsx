import { useTranslation } from "react-i18next";

/**
 * Короткая причина рядом с затенённым действием; связывается с ним через `aria-describedby`. Цвет — вторичный текст
 * (контраст не ниже 4.5:1); `block` — отдельной строкой под названием (строка списка).
 */
export function AboveYourAccess({ id, block = false }: { id?: string; block?: boolean }) {
  const { t } = useTranslation("modules");
  const Tag = block ? "div" : "span";
  return (
    <Tag className="pf-hint pf-above-note" id={id}>
      {t("admin.org.card.above")}
    </Tag>
  );
}
