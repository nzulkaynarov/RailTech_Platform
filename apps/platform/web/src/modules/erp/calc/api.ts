import { useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { useTranslation } from "react-i18next";

import type { CalcSheet, CalcZoneState } from "../../../shared/api/generated/model";
import { getGetCalcSheetQueryKey } from "../../../shared/api/generated/platform-bff";
import type { QueryStateLabels } from "../../../shared/ui/FormParts";

/** Все запросы расчёта начинаются с этих префиксов ключа (orval): по ним сбрасывается кэш после действия. */
const CALC_KEYS = ["/api/v1/erp/calc"];

/** Номер заявки в адресе API (в номере могут быть символы, которые нужно закодировать). */
export function calcRef(number: string): string {
  return encodeURIComponent(number);
}

/** Путь расчёта в SPA: бизнес-номер ЗВ, а не внутренний id (SPEC-v3 §2.2). */
export function calcPath(number: string): string {
  return `/erp/calc/${encodeURIComponent(number)}`;
}

/** Куда ведёт «По образцу»: форма новой заявки клиента прежней — с сутью и файлом прежней (ЗАЯВ-1). */
export function copyPath(
  number: string,
  crmClientId: number | null | undefined,
  mobile: boolean,
): string {
  const client = crmClientId != null ? `client=${String(crmClientId)}&` : "";
  return `/crm/clients?${client}create=1&template=${encodeURIComponent(number)}${mobile ? "" : "&panel=open&tab=card"}`;
}

/** Ответ действия — новый расчёт: кладётся в кэш карточки, список и счётчики перезапрашиваются. */
export function useApplySheet(): (sheet: CalcSheet) => void {
  const client = useQueryClient();
  return useCallback(
    (sheet: CalcSheet) => {
      client.setQueryData(getGetCalcSheetQueryKey(calcRef(sheet.number)), sheet);
      void client.invalidateQueries({
        predicate: (query) => {
          const head = query.queryKey[0];
          return (
            typeof head === "string" &&
            CALC_KEYS.some((key) => head.startsWith(key)) &&
            head !== getGetCalcSheetQueryKey(calcRef(sheet.number))[0]
          );
        },
      });
    },
    [client],
  );
}

/** Закрытие заявки меняет и расчёт, и карточку, и списки: перезапрашиваются все запросы расчёта. */
export function useRefreshCalc(): () => void {
  const client = useQueryClient();
  return useCallback(() => {
    void client.invalidateQueries({
      predicate: (query) => {
        const head = query.queryKey[0];
        return typeof head === "string" && CALC_KEYS.some((key) => head.startsWith(key));
      },
    });
  }, [client]);
}

/** Тексты состояний запроса расчёта: не загрузилось, ERP не отвечает, нет права. */
export function useStateLabels(): QueryStateLabels {
  const { t } = useTranslation("calc");
  return {
    retry: t("load.retry"),
    loadError: { title: t("load.loadError.title"), text: t("load.loadError.text") },
    unavailable: { title: t("load.unavailable.title"), text: t("load.unavailable.text") },
    forbidden: { title: t("load.forbidden.title"), text: t("load.forbidden.text") },
  };
}

/** Срок расчёта прошёл: календарная дата компании позже срока. */
export function isOverdue(due: string, today: string): boolean {
  return due < today;
}

/** Почему «Расчёт готов» неактивна: «не черновик» уточняется состоянием КП (у директора, одобрено, отклонено). */
export function readyHintKey(sheet: Pick<CalcSheet, "ready" | "quote">): string {
  const blocker = sheet.ready.blocker;
  const state = sheet.quote?.state;
  if (blocker === "not_draft" && state === "rejected") {
    return sheet.quote?.rejected_by === "client" ? "rejected_client" : "rejected";
  }
  if (blocker === "not_draft" && (state === "at_director" || state === "approved")) {
    return state;
  }
  return blocker ?? "not_draft";
}

/**
 * Зона, чьё «Взять расчёт» — главная кнопка экрана; главная одна. Пока расчёт не начат, главная — «Начать расчёт».
 */
export function takeFirstZone(sheet: CalcSheet) {
  if (sheet.quote === null && sheet.rights.build) return undefined;
  return freeZones(sheet).find((zone) => zone.can_take)?.zone;
}

/** Зоны, которые ждут исполнителя: так говорит сервер, своего правила у экрана нет (ZONE-EXEC-1). */
export function freeZones(sheet: CalcSheet): CalcZoneState[] {
  return (sheet.task.zones ?? []).filter((zone) => zone.awaits_executor === true);
}
