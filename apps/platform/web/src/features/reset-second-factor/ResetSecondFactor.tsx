import { Alert, App, Button, Input } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { grantDeniedText } from "../../entities/employee/errors";
import { codeText } from "../../shared/api/actionError";
import { ApiError } from "../../shared/api/errors";
import type { Employee } from "../../shared/api/generated/model";
import { useResetEmployeeSecondFactor } from "../../shared/api/generated/platform-bff";

import { accountAboveId, isAboveYou } from "../assign-role/aboveYou";
import { isStepUpError, useStepUp } from "../step-up/useStepUp";

import "../assign-role/assign-role.css";

/**
 * «Сбросить второй фактор» в карточке сотрудника (ДВ-4б): потерян телефон. Подтверждение на месте с причиной — она
 * попадает в журнал CRM; сессии сотрудника закрываются, при следующем входе он настраивает код заново. Себе нельзя:
 * свой фактор сбрасывает другой администратор.
 */
export function ResetSecondFactor({ employee, selfId }: { employee: Employee; selfId: string }) {
  const { t } = useTranslation("modules");
  const { message } = App.useApp();
  const id = useId();
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const own = employee.id === selfId;
  const above = isAboveYou(employee);
  const reset = useResetEmployeeSecondFactor({
    mutation: {
      onSuccess: () => {
        void message.success(t("admin.org.resetFactor.done", { name: employee.name }));
        setOpen(false);
        setReason("");
      },
    },
  });

  const stepUp = useStepUp();
  const send = () => {
    reset.mutate(
      { id: employee.id, data: { reason: reason.trim() } },
      {
        onError: (error) => {
          stepUp.ask(error, send);
        },
      },
    );
  };

  if (!open) {
    return (
      <div className="pf-panel-stack" style={{ gap: 8 }}>
        <Button
          block
          disabled={own || above}
          aria-describedby={own ? `${id}-own` : above ? accountAboveId(employee) : undefined}
          onClick={() => {
            setOpen(true);
          }}
        >
          {t("admin.org.resetFactor.button")}
        </Button>
        {own ? (
          <p className="pf-hint" id={`${id}-own`} style={{ margin: 0 }}>
            {t("admin.org.resetFactor.self")}
          </p>
        ) : null}
      </div>
    );
  }

  // WAY-OUT: nothing to reset is an answer, not a failure — the form has nothing more to ask
  const nothing =
    reset.error instanceof ApiError &&
    reset.error.details["reason"] === "second_factor_not_enabled";
  const valid = reason.trim().length >= 3;
  return (
    <div className="pf-panel-stack" role="group" aria-label={t("admin.org.resetFactor.title")}>
      {nothing ? null : (
        <p className="pf-hint" style={{ margin: 0 }}>
          {t("admin.org.resetFactor.what")}
        </p>
      )}
      <div hidden={nothing}>
        <label htmlFor={id} style={{ display: "block", marginBottom: 4 }}>
          {t("admin.org.resetFactor.reason")}
        </label>
        <Input
          id={id}
          value={reason}
          maxLength={500}
          autoComplete="off"
          onChange={(event) => {
            setReason(event.target.value);
          }}
        />
      </div>
      {nothing ? (
        <Alert type="info" showIcon role="alert" message={t("admin.org.resetFactor.nothing")} />
      ) : reset.isError && !isStepUpError(reset.error) ? (
        <Alert
          type="error"
          showIcon
          role="alert"
          message={
            grantDeniedText(t, reset.error) ??
            codeText(t, reset.error) ??
            t("admin.org.resetFactor.errors.default")
          }
        />
      ) : null}
      <div style={{ display: "flex", gap: 8 }}>
        {nothing ? null : (
          <Button danger type="primary" loading={reset.isPending} disabled={!valid} onClick={send}>
            {t("admin.org.resetFactor.confirm")}
          </Button>
        )}
        <Button
          onClick={() => {
            setOpen(false);
            reset.reset();
          }}
        >
          {t(nothing ? "admin.org.resetFactor.close" : "admin.org.resetFactor.cancel")}
        </Button>
      </div>
      {stepUp.dialog}
    </div>
  );
}
