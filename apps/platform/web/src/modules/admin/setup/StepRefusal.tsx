import { useTranslation } from "react-i18next";

import { whoCanOf } from "../../../shared/api/actionError";
import type { SetupWizardStep } from "../../../shared/api/generated/model";

/** Вместо кнопки шага, который сотруднику не сделать (SETUP-BANNER-1): кто может — из ответа сервера. */
export function StepRefusal({ whoCan }: { whoCan: SetupWizardStep["who_can"] }) {
  const { t } = useTranslation("capabilities");
  return (
    <span className="pf-hint" data-testid="who-can">
      {whoCanOf(t, whoCan) ?? t("denied.action")}
    </span>
  );
}
