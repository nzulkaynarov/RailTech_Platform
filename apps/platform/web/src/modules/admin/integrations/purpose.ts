import { useTranslation } from "react-i18next";

/** Назначение письма: код шаблона системы-источника → словами; неизвестный — «Письмо», не код. */
export function usePurposeWords() {
  const { t, i18n } = useTranslation("integrations");
  return (code: string) => {
    // «portal_notice.<вид>»: все уведомления кабинета называются одним словом (точка — разделитель ключа i18next)
    const key = `mail.purpose.${code.split(".")[0] ?? code}`;
    return i18n.exists(key, { ns: "integrations" }) ? t(key) : t("mail.purpose.other");
  };
}
