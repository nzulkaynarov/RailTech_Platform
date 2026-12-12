import { useQueryClient } from "@tanstack/react-query";

import {
  getGetCapabilityMatrixQueryKey,
  getGetEmployeeCapabilitiesQueryKey,
  getGetMeQueryKey,
  getGetSessionQueryKey,
  getListEmployeesQueryKey,
  useInviteEmployee,
  useUpdateEmployee,
} from "../../shared/api/generated/platform-bff";
import type { Employee, EmployeeList } from "../../shared/api/generated/model";

/**
 * Изменение сотрудника: ответ BFF сразу кладётся в список (карточка и таблица не ждут повторного запроса), список всё
 * равно перечитывается — источник истины CRM. Свои роли поменяли — перечитываем профиль: меню и модули зависят от них.
 */
export function useEmployeeUpdate(selfId: string, onSaved?: (employee: Employee) => void) {
  const queryClient = useQueryClient();
  return useUpdateEmployee({
    mutation: {
      onSuccess: (employee) => {
        queryClient.setQueryData<EmployeeList>(getListEmployeesQueryKey(), (list) =>
          list
            ? {
                ...list,
                // Ответ на запись подсказки «могу менять» не несёт: остаётся прочитанная в списке
                items: list.items.map((item) =>
                  item.id === employee.id
                    ? { ...employee, can_manage: employee.can_manage ?? item.can_manage }
                    : item,
                ),
              }
            : list,
        );
        void queryClient.invalidateQueries({ queryKey: getListEmployeesQueryKey() });
        // Роли, замещение и отключение меняют возможности: итог и таблица на странице человека не должны остаться старыми.
        void queryClient.invalidateQueries({
          queryKey: getGetEmployeeCapabilitiesQueryKey(employee.id),
        });
        void queryClient.invalidateQueries({ queryKey: getGetCapabilityMatrixQueryKey() });
        if (employee.id === selfId) {
          void queryClient.invalidateQueries({ queryKey: getGetMeQueryKey() });
          void queryClient.invalidateQueries({ queryKey: getGetSessionQueryKey() });
        }
        onSaved?.(employee);
      },
    },
  });
}

export function useEmployeeInvite(onInvited?: (employee: Employee) => void) {
  const queryClient = useQueryClient();
  return useInviteEmployee({
    mutation: {
      onSuccess: (employee) => {
        void queryClient.invalidateQueries({ queryKey: getListEmployeesQueryKey() });
        onInvited?.(employee);
      },
      // Письмо не ушло, но сотрудник уже создан: список должен его показать.
      onError: () => {
        void queryClient.invalidateQueries({ queryKey: getListEmployeesQueryKey() });
      },
    },
  });
}
