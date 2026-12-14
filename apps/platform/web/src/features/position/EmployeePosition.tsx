import { Alert, Button } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { AboveYourAccess } from "../assign-role/AboveYourAccess";
import { isAboveYou } from "../assign-role/aboveYou";
import { useEmployeeUpdate } from "../assign-role/useEmployeeMutations";
import { employeeErrorText } from "../../entities/employee/errors";
import type { Employee } from "../../shared/api/generated/model";
import { useNotify } from "../../shared/notify/NotifyProvider";
import { PositionSelect } from "./PositionSelect";

import "../../shared/ui/capability-edit.css";
import "../assign-role/assign-role.css";

/**
 * Должность в карточке сотрудника — подпись, прав не даёт (ADR-0033): возможности правятся рядом, шкалой. Выбор из справочника
 * по кнопке «Изменить», `PATCH /admin/users/{id}` с кодом должности.
 */
export function EmployeePosition({ employee, selfId }: { employee: Employee; selfId: string }) {
  const { t } = useTranslation("modules");
  const notify = useNotify();
  const fieldId = useId();
  const aboveId = useId();
  const above = isAboveYou(employee);
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<string | null>(null);
  const update = useEmployeeUpdate(selfId, () => {
    setDraft(null);
    setOpen(false);
    notify.success(t("admin.org.form.saved"));
  });
  const code = draft ?? employee.position_code ?? "";
  const dirty = code !== (employee.position_code ?? "");
  const close = () => {
    setDraft(null);
    update.reset();
    setOpen(false);
  };

  if (!open) {
    return (
      <div className="pf-panel-stack" data-testid="position-summary">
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
    <form
      className="pf-panel-stack"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        if (!dirty || update.isPending) return;
        update.mutate({
          id: employee.id,
          data: { position_code: code, ...(code ? {} : { position: "" }) },
        });
      }}
    >
      <div>
        <label htmlFor={fieldId} className="pf-cap-edit-label">
          {t("admin.org.form.positionLabel")}
        </label>
        <PositionSelect
          id={fieldId}
          value={code || undefined}
          legacyText={employee.position}
          onChange={(next) => {
            setDraft(next ?? "");
          }}
        />
      </div>
      {update.isError ? (
        <Alert type="error" showIcon message={employeeErrorText(t, update.error)} role="alert" />
      ) : null}
      <div className="pf-role-actions">
        <Button onClick={close}>{t("admin.org.form.cancel")}</Button>
        <Button type="primary" htmlType="submit" loading={update.isPending} disabled={!dirty}>
          {t("admin.org.form.save")}
        </Button>
      </div>
    </form>
  );
}
