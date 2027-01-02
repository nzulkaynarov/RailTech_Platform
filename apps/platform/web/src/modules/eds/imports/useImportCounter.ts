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

/** Чужие черновики проверяют снабжение и расчёт; остальные — только загруженные ими самими. */
export function checksOthersImports(me: Parameters<typeof canEdit>[0]): boolean {
  return canEdit(me, "erp.stock") || canEdit(me, "erp.calc");
}

/**
 * Число в пункте меню «Импорт» (ИМП-1г) в виде строки счётчиков меню, чтобы пункт и значок модуля считались так же, как
 * остальные. Число — строки вида, который пункт открывает (OWN-COUNTERS-1): у проверяющих — «Ждут проверки», у остальных —
 * «Мои на проверке». Считается здесь, а не в `MENU_VIEWS` BFF: источник — тот же ответ `GET /eds/imports/counts`, что у
 * вкладок архива, и он перечитывается сразу после действия в окне проверки (кэш снимка BFF отставал бы).
 */
export function useImportCounter(): MenuCounter[] {
  const { me } = useAuth();
  const poll = usePollQuery();
  const allowed = canSee(me, IMPORTS_ACCESS);
  const counts = useGetEdsImportCounts({ query: { ...poll, enabled: allowed } });
  const view = checksOthersImports(me) ? "waiting" : "mine_waiting";
  const waiting = counts.data?.[view] ?? 0;
  return useMemo(
    () =>
      waiting > 0
        ? [
            {
              module: "eds",
              section: "imports",
              count: waiting,
              attention: true,
              view: `/eds/imports?view=${view}`,
            },
          ]
        : [],
    [waiting, view],
  );
}
