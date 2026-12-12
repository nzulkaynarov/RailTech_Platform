import { Alert, App, Button } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { employeeErrorText, grantDeniedText } from "../../entities/employee/errors";
import { isSystemAdmin } from "../../entities/role/roles";
import type { Employee } from "../../shared/api/generated/model";
import { RoleTags } from "../../modules/admin/org/EmployeeCells";
import { AboveYourAccess } from "./AboveYourAccess";
import { isAboveYou } from "./aboveYou";
import { RoleCheckboxes } from "./RoleCheckboxes";
import { useRoles } from "./useRoles";
import { hasActiveLeads } from "./leads";
import { TransferLeads } from "./TransferLeads";
import { useEmployeeUpdate } from "./useEmployeeMutations";
import { PositionSelect } from "../position/PositionSelect";
import { isStepUpError, useStepUp } from "../step-up/useStepUp";

import "./assign-role.css";

export interface AssignRoleFormProps {
  employee: Employee;
  /** `Me.id` администратора, который работает с карточкой */
  selfId: string;
  /** Активные администраторы кроме этого сотрудника: решает CRM, форма только предупреждает заранее */
  otherActiveAdmins: number;
}

/**
 * Выдача ролей в карточке сотрудника (SPEC-v3 §7.6, ADR-0012): роли — из списка ролей компании (`GET /admin/roles`),
 * несколько ролей и должность по кнопке «Изменить роли» (свёрнуто по умолчанию, СОТР-3) и «Сохранить», под ней — «Что произойдёт» из матриц выбранных ролей.
 * Сохранение — `PATCH /admin/users/{id}` с полным набором id; запреты («последний администратор», лиды в работе)
 * принадлежат CRM, форма заранее показывает запрет снять последнего администратора и предлагает передать лиды.
 */
export function AssignRoleForm({ employee, selfId, otherActiveAdmins }: AssignRoleFormProps) {
  const { t } = useTranslation("modules");
  const { message } = App.useApp();
  const noteId = useId();
  const aboveId = useId();
  const above = isAboveYou(employee);
  const positionId = useId();
  const { query, roles } = useRoles();
  const [draftRoles, setDraftRoles] = useState<string[] | null>(null);
  // Код выбранной должности: `null` — не меняли, `""` — снять выбранную
  const [draftPosition, setDraftPosition] = useState<string | null>(null);
  const [transferTo, setTransferTo] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const stepUp = useStepUp();
  const update = useEmployeeUpdate(selfId, () => {
    setDraftRoles(null);
    setDraftPosition(null);
    setTransferTo(null);
    setOpen(false);
    void message.success(t("admin.org.form.saved"));
  });

  const current = employee.roles.map((role) => role.id);
  const selected = draftRoles ?? current;
  const positionCode = draftPosition ?? employee.position_code ?? "";
  const rolesChanged =
    selected.length !== current.length || selected.some((id) => !current.includes(id));
  const positionChanged = positionCode !== (employee.position_code ?? "");
  const dirty = rolesChanged || positionChanged;
  const adminRole = roles.find(isSystemAdmin);
  const dropsLastAdmin =
    employee.roles.some(isSystemAdmin) &&
    adminRole !== undefined &&
    !selected.includes(adminRole.id) &&
    otherActiveAdmins === 0;
  const noRoles = selected.length === 0;
  const blocker = dropsLastAdmin
    ? t("admin.org.form.lastAdmin")
    : noRoles
      ? t("admin.org.form.needRole")
      : null;

  const leads = update.isError && hasActiveLeads(update.error);

  // Отказ «выше вашего уровня»: подсказка в форме устарела — признаки перечитываются, запрещённый набор снимается и затеняется
  const dropForbidden = () => {
    void query.refetch().then((result) => {
      const fresh = result.data?.items ?? [];
      setDraftRoles((draft) =>
        draft === null
          ? draft
          : draft.filter(
              (id) => current.includes(id) || fresh.find((r) => r.id === id)?.can_grant !== false,
            ),
      );
    });
  };

  const save = () => {
    update.mutate(
      {
        id: employee.id,
        data: {
          ...(rolesChanged ? { role_ids: selected } : {}),
          // Очистка: и код, и строка — иначе прежний текст остаётся и уходит в очередь «Не из справочника»
          ...(positionChanged
            ? { position_code: positionCode, ...(positionCode ? {} : { position: "" }) }
            : {}),
          ...(leads && transferTo ? { transfer_to_user_id: transferTo } : {}),
        },
      },
      // Выдача роли требует свежий код второго фактора (ДВ-4б): окно спрашивает код и повторяет сохранение
      {
        onError: (error) => {
          stepUp.ask(error, save);
          if (grantDeniedText(t, error) !== null) dropForbidden();
        },
      },
    );
  };

  const close = () => {
    setDraftRoles(null);
    setDraftPosition(null);
    setTransferTo(null);
    update.reset();
    setOpen(false);
  };

  if (!open) {
    return (
      <div className="pf-panel-stack" data-testid="roles-summary">
        <div className="pf-role-row">
          <span className="pf-role-label">{t("admin.org.card.roles")}</span>
          <RoleTags roles={employee.roles} />
          <Button
            type="link"
            size="small"
            disabled={above}
            aria-describedby={above ? aboveId : undefined}
            onClick={() => {
              setOpen(true);
            }}
          >
            {t("admin.org.form.edit")}
          </Button>
        </div>
        <div className="pf-role-row">
          <span className="pf-role-label">{t("admin.org.form.positionLabel")}</span>
          {employee.position ? (
            <span className="pf-nobreak" title={employee.position}>
              {employee.position}
            </span>
          ) : (
            <span className="pf-hint">—</span>
          )}
          <Button
            type="link"
            size="small"
            aria-label={t("admin.org.form.editPosition")}
            disabled={above}
            aria-describedby={above ? aboveId : undefined}
            onClick={() => {
              setOpen(true);
            }}
          >
            {t("admin.org.form.editShort")}
          </Button>
        </div>
        {above ? <AboveYourAccess id={aboveId} /> : null}
      </div>
    );
  }

  return (
    <>
      <form
        className="pf-panel-stack"
        onSubmit={(event) => {
          event.preventDefault();
          if (dirty && !blocker && !update.isPending) save();
        }}
        noValidate
      >
        <div>
          <label htmlFor={positionId} style={{ display: "block", marginBottom: 4 }}>
            {t("admin.org.form.positionLabel")}
          </label>
          <PositionSelect
            id={positionId}
            value={positionCode || undefined}
            legacyText={employee.position}
            onChange={(code) => {
              setDraftPosition(code ?? "");
            }}
          />
        </div>
        <RoleCheckboxes
          roles={roles}
          loading={query.isPending}
          error={query.isError}
          onRetry={() => {
            void query.refetch();
          }}
          value={selected}
          onChange={setDraftRoles}
          note={blocker ? { id: noteId, text: blocker } : null}
        />
        {update.isError && !isStepUpError(update.error) ? (
          <Alert type="error" showIcon message={employeeErrorText(t, update.error)} role="alert" />
        ) : null}
        {leads ? (
          <TransferLeads employee={employee} value={transferTo} onChange={setTransferTo} />
        ) : null}
        <div className="pf-role-actions">
          <Button onClick={close}>{t("admin.org.form.cancel")}</Button>
          <Button
            type="primary"
            htmlType="submit"
            loading={update.isPending}
            disabled={!dirty || blocker !== null || (leads && !transferTo)}
          >
            {leads ? t("admin.org.transfer.save") : t("admin.org.form.save")}
          </Button>
        </div>
        {blocker ? null : null}
      </form>
      {stepUp.dialog}
    </>
  );
}
