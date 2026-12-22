import { useTranslation } from "react-i18next";

import { Dialog } from "./Dialog";

/**
 * Документ изменился под открытым окном «Отправка». Окно говорит только о самом нажатии («этим нажатием ничего не
 * отправлено»): документ мог уйти раньше — от коллеги или из другой вкладки; что с ним сейчас, называет `fact`.
 * «Открыть заново» — только когда есть что отправлять (`onReopen`); карточку за окном обновляет вызывающий.
 */
export function DocumentChanged({
  title,
  fact,
  onReopen,
  onClose,
}: {
  title?: string | undefined;
  /** Что с документом сейчас: «Уже отправлен клиенту …», «КП уже одобрено …» */
  fact?: string | undefined;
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
      {fact ? <p>{fact}</p> : null}
      <p>{fact ? t("outbox.changed.nothing") : t("outbox.changed.text")}</p>
    </Dialog>
  );
}
