import { useQueryClient } from "@tanstack/react-query";
import { Alert, Checkbox } from "antd";
import { useTranslation } from "react-i18next";

import { employeeErrorText } from "../../entities/employee/errors";
import type { Employee } from "../../shared/api/generated/model";
import {
  getGetCapabilityMatrixQueryKey,
  getListEmployeesQueryKey,
  useUpdateEmployee,
} from "../../shared/api/generated/platform-bff";
import { AboveYourAccess } from "./AboveYourAccess";
import { isAboveYou } from "./aboveYou";

/**
 * «Служебная учётная запись — не показывать в команде» (ДОСТ-1п): тестовый или технический вход. В списке сотрудников она
 * остаётся с меткой, чтобы ею можно было управлять, а в таблицах «кто что может» и подсчётах команды её нет.
 */
export function ServiceAccountToggle({ employee }: { employee: Employee }) {
  const { t } = useTranslation("modules");
  const queryClient = useQueryClient();
  const update = useUpdateEmployee({
    mutation: {
      onSuccess: () =>
        Promise.all([
          queryClient.invalidateQueries({ queryKey: getListEmployeesQueryKey() }),
          queryClient.invalidateQueries({ queryKey: getGetCapabilityMatrixQueryKey() }),
        ]),
    },
  });
  const above = isAboveYou(employee);
  return (
    <div className="pf-panel-stack">
      <Checkbox
        checked={employee.is_service === true}
        disabled={update.isPending || above}
        onChange={(event) => {
          update.mutate({ id: employee.id, data: { is_service: event.target.checked } });
        }}
      >
        {t("admin.org.service.label")}
      </Checkbox>
      {above ? <AboveYourAccess /> : null}
      {update.isError ? (
        <Alert type="error" showIcon role="alert" message={employeeErrorText(t, update.error)} />
      ) : null}
    </div>
  );
}
