import { useTranslation } from "react-i18next";
import { useGetCrmCloseOptions } from "../../../shared/api/generated/platform-bff";

/** Причины закрытия лида для меню: «Закрыть» над лидом и «Ещё» в полосе действий на телефоне. */
export function useCloseItems(close: boolean, discard: boolean) {
  const { t } = useTranslation("messages");
  // Варианты закрытия нужны только тому, у кого есть «Закрыть»: без права запрос даёт тихий 403 (F4)
  // Итог из учёта: «Заключено» ставит сам учёт (сделка в ERP), пункта в меню нет — иначе окно открывалось с мёртвой кнопкой
  const wonByErp = useGetCrmCloseOptions({ query: { enabled: close } }).data?.won_by_erp === true;
  return [
    ...(close
      ? [
          ...(wonByErp ? [] : [{ key: "won", label: t("close.won") }]),
          { key: "lost", label: t("close.lost") },
          { key: "partner", label: t("close.partner") },
        ]
      : []),
    ...(close && discard ? [{ type: "divider" as const }] : []),
    ...(discard
      ? [
          { key: "spam", label: t("discard.spam.title") },
          { key: "test", label: t("discard.test.title") },
          { key: "duplicate", label: t("discard.duplicate.title") },
        ]
      : []),
  ];
}
