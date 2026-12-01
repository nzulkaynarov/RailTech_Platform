import { useTranslation } from "react-i18next";

import type { ImportState } from "../../../shared/api/generated/model";
import { StatusTag } from "../../../shared/ui/StatusTag";

/** Состояние импорта (ADR-0034 §2): цвет — из общей карты `STATUS_TONE.import`, слово — всегда. */
export function ImportStateTag({ state }: { state: ImportState }) {
  const { t } = useTranslation("imports");
  return (
    <StatusTag kind="import" status={state}>
      {t(`state.${state}`)}
    </StatusTag>
  );
}
