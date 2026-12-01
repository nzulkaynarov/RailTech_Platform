import { useTranslation } from "react-i18next";

/** Стабильный код причины «Не прочитан» (контракт import.parsed.v1) → текст интерфейса; неизвестный код — нейтральный текст. */
export function useUnreadReason(): (code: string | null | undefined) => string | null {
  const { t } = useTranslation("imports");
  return (code) => {
    if (!code) return null;
    return t(`reason.${code}`, { defaultValue: t("reason.unknown") });
  };
}
