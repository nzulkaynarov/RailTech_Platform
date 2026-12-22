import { useTranslation } from "react-i18next";

import { Dialog } from "./Dialog";

/**
 * Документ изменился под открытым окном «Отправка»: клиенту ничего не ушло. «Открыть заново» — только когда есть что
 * открывать (`onReopen`); карточку за окном обновляет вызывающий.
 */
export function DocumentChanged({
  title,
  text,
  onReopen,
  onClose,
}: {
  /** Что именно случилось, когда вызывающий это знает (КП решил другой директор); иначе общие слова */
  title?: string | undefined;
  text?: string | undefined;
  onReopen?: (() => void) | undefined;
  onClose: () => void;
}) {
  const { t } = useTranslation("ui");
  return (
    <Dialog
      title={title ?? t("outbox.changed.title")}
      {...(onReopen ? { okLabel: t("outbox.changed.reopen"), onOk: onReopen } : {})}
      cancelLabel={t("formSheet.close")}
      onCancel={onClose}
    >
      <p>{text ?? t("outbox.changed.text")}</p>
    </Dialog>
  );
}
