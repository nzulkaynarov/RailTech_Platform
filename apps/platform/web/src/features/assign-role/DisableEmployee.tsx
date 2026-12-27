import { Alert, App, Button } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { employeeErrorText } from "../../entities/employee/errors";
import type { Employee } from "../../shared/api/generated/model";
import { companyToday } from "../../shared/lib/dates";
import { accountAboveId, isAboveYou } from "./aboveYou";
import { hasActiveLeads } from "./leads";
import { TransferLeads } from "./TransferLeads";
import { useEmployeeUpdate } from "./useEmployeeMutations";
import { isStepUpError, useStepUp } from "../step-up/useStepUp";

import "./assign-role.css";

export interface DisableEmployeeProps {
  employee: Employee;
  selfId: string;
  /** Отключение последнего администратора CRM запретит (409 `LAST_ADMIN`); форма предупреждает заранее */
  otherActiveAdmins: number;
}

/**
 * Отключение и включение сотрудника: вторичное действие карточки с подтверждением на месте (без модального окна) и
 * блоком «Что произойдёт». Сессии гасит CRM (docs/architecture/platform-bff.md §3); решение о праве — за CRM.
 */
export function DisableEmployee({ employee, selfId, otherActiveAdmins }: DisableEmployeeProps) {
  const { t } = useTranslation("modules");
  const { message } = App.useApp();
  const [confirming, setConfirming] = useState(false);
  const [transferTo, setTransferTo] = useState<string | null>(null);
  const disabled = employee.status === "disabled";
  const update = useEmployeeUpdate(selfId, () => {
    setConfirming(false);
    setTransferTo(null);
    void message.success(t("admin.org.form.saved"));
  });
  const stepUp = useStepUp();
  const above = isAboveYou(employee);
  const lastAdmin = !disabled && employee.is_owner === true && otherActiveAdmins === 0;
  const leads = update.isError && hasActiveLeads(update.error);
  // RESP-3b: отключение передаёт всё, что у человека в работе; коллега по умолчанию — заместитель на сегодня
  const today = companyToday();
  const deputy = employee.deputy;
  const proposed =
    deputy && deputy.date_from <= today && today <= deputy.date_to ? deputy.user_id : null;
  const receiver = transferTo ?? proposed;

  const run = () => {
    update.mutate(
      {
        id: employee.id,
        data: {
          is_active: disabled,
          ...(!disabled && receiver ? { transfer_to_user_id: receiver } : {}),
        },
      },
      {
        // Включение возвращает доступ: сервер просит свежий код
        onError: (error) => {
          stepUp.ask(error, run);
        },
      },
    );
  };

  if (!confirming) {
    return (
      <div className="pf-panel-stack">
        {lastAdmin ? (
          <p className="pf-roles-note" id={`disable-block-${employee.id}`}>
            {t("admin.org.errors.LAST_ADMIN")}
          </p>
        ) : null}
        <Button
          danger={!disabled}
          block
          disabled={lastAdmin || above}
          aria-describedby={
            lastAdmin
              ? `disable-block-${employee.id}`
              : above
                ? accountAboveId(employee)
                : undefined
          }
          onClick={() => {
            setConfirming(true);
          }}
        >
          {disabled ? t("admin.org.disable.enable") : t("admin.org.disable.button")}
        </Button>
      </div>
    );
  }

  return (
    <div
      className="pf-panel-stack"
      role="group"
      aria-label={disabled ? t("admin.org.disable.enableTitle") : t("admin.org.disable.title")}
    >
      {update.isError && !isStepUpError(update.error) ? (
        <Alert type="error" showIcon message={employeeErrorText(t, update.error)} role="alert" />
      ) : null}
      {!disabled ? (
        <>
          <TransferLeads employee={employee} value={receiver} onChange={setTransferTo} />
          <p className="pf-hint" role="note">
            {receiver ? t("admin.org.transfer.noteTo") : t("admin.org.transfer.noteNone")}
          </p>
        </>
      ) : null}
      <div style={{ display: "flex", gap: 8 }}>
        <Button
          danger={!disabled}
          loading={update.isPending}
          disabled={leads && !receiver}
          onClick={run}
        >
          {disabled ? t("admin.org.disable.enableConfirm") : t("admin.org.disable.confirm")}
        </Button>
        <Button
          onClick={() => {
            setConfirming(false);
            update.reset();
          }}
        >
          {t("admin.org.disable.cancel")}
        </Button>
      </div>
      {stepUp.dialog}
    </div>
  );
}
