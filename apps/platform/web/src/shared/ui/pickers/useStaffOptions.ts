import { useMemo } from "react";

import { useListStaffDirectory } from "../../api/generated/platform-bff";
import type { EmployeeOption } from "../EmployeePicker";

/** Действующие сотрудники для `EmployeePicker`: один источник списка людей для выбора «кому передать». */
export function useStaffOptions(): { options: readonly EmployeeOption[]; loading: boolean } {
  const directory = useListStaffDirectory();
  const options = useMemo(
    () =>
      (directory.data?.items ?? [])
        .filter((person) => person.active)
        .map((person) => ({ id: person.id, name: person.name, position: person.position })),
    [directory.data],
  );
  return { options, loading: directory.isPending };
}
