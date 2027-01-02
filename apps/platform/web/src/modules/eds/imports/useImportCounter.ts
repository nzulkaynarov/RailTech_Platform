import { useMemo } from "react";

import { canEdit, canSee } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import type { MenuCounter } from "../../../shared/api/generated/model";
import { useGetEdsImportCounts } from "../../../shared/api/generated/platform-bff";
import { usePollQuery } from "../../../shared/api/polling";

/** Кому открыт архив импортов (раздел `eds.imports`): тот же доступ, что у пункта меню; автор без прав на архив видит свои. */
export const IMPORTS_ACCESS = {
  anyOf: ["eds.inbox", "eds.inbox.register", "erp.stock", "erp.calc"],
} as const;

/**
 * Число «ждут проверки» в пункте меню «Импорт» (ИМП-1г): счётчик `eds.imports` в виде строки счётчиков меню, чтобы пункт и
 * значок модуля считались так же, как остальные. Источник — `GET /eds/imports/counts`, по тем же правилам видимости архива.
 */
export function useImportCounter(): MenuCounter[] {
  const { me } = useAuth();
  const poll = usePollQuery();
  const allowed = canSee(me, IMPORTS_ACCESS);
  const counts = useGetEdsImportCounts({ query: { ...poll, enabled: allowed } });
  // Чужие черновики проверяют снабжение и расчёт: у остальных вид «Ждут проверки» — чужая работа, числа нет
  const checks = canEdit(me, "erp.stock") || canEdit(me, "erp.calc");
  const waiting = checks ? (counts.data?.waiting ?? 0) : 0;
  return useMemo(
    () =>
      waiting > 0
        ? [
            {
              module: "eds",
              section: "imports",
              count: waiting,
              attention: true,
              view: "/eds/imports?view=waiting",
            },
          ]
        : [],
    [waiting],
  );
}
