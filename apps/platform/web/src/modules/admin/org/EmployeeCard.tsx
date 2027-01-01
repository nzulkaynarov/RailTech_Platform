import { Alert } from "antd";
import { useTranslation } from "react-i18next";

import { AboveYourAccess } from "../../../features/assign-role/AboveYourAccess";
import { accountAboveId, isAboveYou } from "../../../features/assign-role/aboveYou";
import { EmployeePosition } from "../../../features/position/EmployeePosition";
import { EmployeeDeputy } from "../../../features/assign-deputy/EmployeeDeputy";
import { ServiceAccountToggle } from "../../../features/assign-role/ServiceAccountToggle";
import { DisableEmployee } from "../../../features/assign-role/DisableEmployee";
import { RetryErpSync } from "../../../features/assign-role/RetryErpSync";
import { ResetPassword } from "../../../features/reset-password/ResetPassword";
import { ResetSecondFactor } from "../../../features/reset-second-factor/ResetSecondFactor";
import { AccessMailState } from "../../../features/invite-employee/AccessMailState";
import { ResendInvite } from "../../../features/invite-employee/ResendInvite";
import { erpAttention, erpSyncReason } from "../../../entities/employee/status";
import type { Employee } from "../../../shared/api/generated/model";
import { DefinitionList } from "../../../shared/ui/DefinitionList";
import { TelegramState } from "../../../features/employee-telegram/TelegramState";
import { RoleTags } from "./EmployeeCells";

export interface EmployeeCardProps {
  employee: Employee;
  /** `Me.id` работающего администратора */
  selfId: string;
  /** Раздел `admin` на запись (ADMIN); у DIRECTOR — только просмотр */
  canEdit: boolean;
  /** Активные администраторы кроме этого сотрудника (для заранее показанного запрета «последнего админа») */
  otherActiveAdmins: number;
}

/** Контакты и состояние доступа в ERP — часть единой страницы человека (СОТР-3). */
export function EmployeeContacts({
  employee,
  canEdit,
}: Pick<EmployeeCardProps, "employee" | "canEdit">) {
  const { t } = useTranslation("modules");
  const attention = erpAttention(employee);
  const erpReason = erpSyncReason(employee.erp_sync_error);
  return (
    <>
      <DefinitionList
        className="pf-dl--stack"
        items={[
          {
            label: t("admin.org.card.email"),
            value: (
              <span className="pf-nobreak" title={employee.email}>
                {employee.email}
              </span>
            ),
          },
          // Роли видны всем; администратору их показывает форма ниже (и у отключённого: роли меняются без включения).
          ...(canEdit
            ? []
            : [{ label: t("admin.org.card.roles"), value: <RoleTags roles={employee.roles} /> }]),
          {
            label: t("admin.org.card.telegram"),
            value: <TelegramState employee={employee} canCheck={canEdit} />,
          },
        ]}
      />
      {attention === "pending" ? (
        <Alert type="info" showIcon message={t("admin.org.card.erpPending")} />
      ) : null}
      {attention === "error" ? (
        <Alert
          type="error"
          showIcon
          message={
            erpReason
              ? t(`admin.org.card.erpReason.${erpReason}`)
              : t("admin.org.card.erpNotGranted")
          }
          action={canEdit ? <RetryErpSync employee={employee} /> : undefined}
        />
      ) : null}
    </>
  );
}

/** Должность — подпись (только администратору; отключённому тоже). Возможности правятся шкалой на странице человека. */
export function EmployeePositionBlock({
  employee,
  selfId,
}: Pick<EmployeeCardProps, "employee" | "selfId">) {
  return (
    <div id={`pf-roles-${employee.id}`} tabIndex={-1}>
      <EmployeePosition employee={employee} selfId={selfId} />
    </div>
  );
}

/** Замещение — форма администратору, остальным строка; рядом с «Отвечает за» и «Подписывает». */
export function EmployeeDeputyEdit({
  employee,
  selfId,
}: Pick<EmployeeCardProps, "employee" | "selfId">) {
  return <EmployeeDeputy employee={employee} selfId={selfId} />;
}

/** Действия над учётной записью: служебная, повторное приглашение, пароль, второй фактор, отключение. */
export function EmployeeAccount({
  employee,
  selfId,
  canEdit,
  otherActiveAdmins,
}: EmployeeCardProps) {
  const { t } = useTranslation("modules");
  if (!canEdit) return null;
  if (employee.status === "disabled") {
    return (
      <>
        <Alert type="info" showIcon message={t("admin.org.card.disabledNote")} />
        {isAboveYou(employee) ? <AboveYourAccess id={accountAboveId(employee)} /> : null}
        <DisableEmployee
          employee={employee}
          selfId={selfId}
          otherActiveAdmins={otherActiveAdmins}
        />
      </>
    );
  }
  return (
    <>
      {isAboveYou(employee) ? <AboveYourAccess id={accountAboveId(employee)} /> : null}
      <ServiceAccountToggle employee={employee} />
      {employee.access_mail ? (
        <AccessMailState employee={employee} mail={employee.access_mail} />
      ) : null}
      {/* Письмо не дошло или ссылка истекла — «Отправить ещё раз» уже у строки письма, второй такой кнопки нет */}
      {employee.status === "invited" &&
      employee.access_mail?.state !== "failed" &&
      !employee.access_mail?.link_expired ? (
        <ResendInvite employee={employee} />
      ) : null}
      <ResetPassword employee={employee} selfId={selfId} />
      <ResetSecondFactor employee={employee} selfId={selfId} />
      <DisableEmployee employee={employee} selfId={selfId} otherActiveAdmins={otherActiveAdmins} />
    </>
  );
}
