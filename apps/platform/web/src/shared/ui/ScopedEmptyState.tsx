import { useTranslation } from "react-i18next";

import { useTestHidden } from "../lib/useTestHidden";
import { EmptyState, type EmptyStateProps } from "./EmptyState";

export interface ScopedEmptyStateProps extends EmptyStateProps {
  /** Список отсекает тестовые компании; `false` — для пустой выдачи по фильтру или поиску, где причина другая */
  scoped?: boolean;
}

/**
 * Пустое состояние списка, из которого уходят тестовые компании. Если «Показывать тестовые» выключено,
 * к тексту добавляется подсказка, где их включить: пусто может быть не потому, что записей нет.
 */
export function ScopedEmptyState({ scoped = true, text, ...rest }: ScopedEmptyStateProps) {
  const { t } = useTranslation("common");
  const hidden = useTestHidden();
  return (
    <EmptyState {...rest} text={scoped && hidden ? `${text} ${t("testHidden.hint")}` : text} />
  );
}
