import { useContext } from "react";
import { useTranslation } from "react-i18next";

import { AuthContext } from "../../../app/auth/useAuth";
import { AskAdminLink } from "../../../features/capabilities/AskAdminLink";
import { whoCanOf } from "../../../shared/api/actionError";
import type { VisibleStep } from "../../../entities/setup/steps";

/** Вместо кнопки шага, который сотруднику не сделать (SETUP-BANNER-1): кто может — из ответа сервера. */
export function StepRefusal({ step }: { step: Pick<VisibleStep, "whoCan" | "unnamedHolders"> }) {
  const { t } = useTranslation("capabilities");
  const me = useContext(AuthContext)?.me;
  return (
    <span className="pf-hint" data-testid="who-can">
      {whoCanOf(t, step.whoCan, step.unnamedHolders) ?? t("denied.action")}
      {step.whoCan?.length === 0 && (step.unnamedHolders || me?.is_owner !== true) ? (
        <AskAdminLink />
      ) : null}
    </span>
  );
}
