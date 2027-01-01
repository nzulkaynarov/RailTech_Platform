import { Alert } from "antd";
import { useTranslation } from "react-i18next";

import { STEP_TARGET, type VisibleStep } from "../../../entities/setup/steps";
import type { SetupStep } from "../../../shared/api/generated/model";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { StepRefusal } from "./StepRefusal";

/**
 * Шаг «Подключение ERP» (W13C-F1, дефект гейта C2A-G-1): стоит перед шагом «Ваша компания», потому что компания
 * создаётся в ERP. Не сопряжена — главная кнопка «Подключить ERP» (на новой установке без кода сопряжения) ведёт на
 * карточку ERP; сопряжена — состояние словами и ссылка на проверку связи.
 */
export function ErpStep({
  step,
  visible,
}: {
  step: SetupStep | undefined;
  /** Тот же шаг с правом сотрудника на него */
  visible: VisibleStep | undefined;
}) {
  const { t } = useTranslation("modules");
  const state = step?.state ?? "unknown";
  const closed = visible?.can === false;
  return (
    <div className="pf-panel-stack">
      {state === "done" ? (
        <p style={{ margin: 0 }}>{t("admin.setup.erpDone")}</p>
      ) : state === "todo" ? (
        // кнопки «Подключить ERP» у этого сотрудника нет — и фразы о ней тоже
        closed ? null : (
          <p style={{ margin: 0 }}>{t("admin.setup.erpLead")}</p>
        )
      ) : (
        <Alert type="info" showIcon message={t("admin.setup.erpUnknown")} />
      )}
      <div>
        {closed ? (
          <StepRefusal whoCan={visible.whoCan} />
        ) : (
          <LinkButton type={state === "todo" ? "primary" : "default"} to={STEP_TARGET.erp}>
            {t(state === "todo" ? "admin.setup.steps.erp.action" : "admin.setup.erpOpen")}
          </LinkButton>
        )}
      </div>
    </div>
  );
}
