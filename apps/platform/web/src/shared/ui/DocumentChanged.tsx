import { useTranslation } from "react-i18next";

import { Dialog } from "./Dialog";

/**
 * Документ изменился под открытым окном «Отправка»: клиенту ничего не ушло. «Открыть заново» — только когда есть что
 * открывать (`onReopen`); карточку за окном обновляет вызывающий.
 */
export function DocumentChanged({
  onReopen,
  onClose,
}: {
  onReopen?: (() => void) | undefined;
  onClose: () => void;
}) {
  const { t } = useTranslation("ui");
  return (
    <Dialog
      title={t("outbox.changed.title")}
      {...(onReopen ? { okLabel: t("outbox.changed.reopen"), onOk: onReopen } : {})}
      cancelLabel={t("formSheet.close")}
      onCancel={onClose}
    >
      <p>{t("outbox.changed.text")}</p>
    </Dialog>
  );
}
