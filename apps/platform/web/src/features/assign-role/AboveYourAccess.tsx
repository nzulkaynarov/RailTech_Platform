import { useTranslation } from "react-i18next";

/** Короткая причина рядом с затенённым действием; связывается с ним через `aria-describedby`. */
export function AboveYourAccess({ id }: { id?: string }) {
  const { t } = useTranslation("modules");
  return (
    <span className="pf-hint" id={id}>
      {t("admin.org.card.above")}
    </span>
  );
}
