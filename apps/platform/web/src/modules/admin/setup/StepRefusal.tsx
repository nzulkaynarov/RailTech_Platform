import { useTranslation } from "react-i18next";

import { whoCanOf } from "../../../shared/api/actionError";
import type { VisibleStep } from "../../../entities/setup/steps";

/** Вместо кнопки шага, который сотруднику не сделать (SETUP-BANNER-1): кто может — из ответа сервера. */
export function StepRefusal({ step }: { step: Pick<VisibleStep, "whoCan" | "unnamedHolders"> }) {
  const { t } = useTranslation("capabilities");
  return (
    <span className="pf-hint" data-testid="who-can">
      {whoCanOf(t, step.whoCan, step.unnamedHolders) ?? t("denied.action")}
    </span>
  );
}
