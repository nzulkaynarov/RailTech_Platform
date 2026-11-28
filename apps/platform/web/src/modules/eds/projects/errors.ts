import type { TFunction } from "i18next";
import { useCallback } from "react";
import { useTranslation } from "react-i18next";

import {
  actionReason,
  useActionError as useSharedActionError,
  useDescribeAction,
} from "../../../shared/api/actionError";
import { ApiError } from "../../../shared/api/errors";

const OPTIONS = { conflict: "contract_transition_not_allowed", grantors: true } as const;

/** Причина отказа действия по проекту словом: общий разбор `shared/api/actionError`, словарь `projects:errors`. */
export function reasonText(t: TFunction<"projects">, error: unknown): string {
  return actionReason(t, error, "projects", OPTIONS.conflict);
}

/** Отказ из-за того, что документ уже в другом статусе (кто-то опередил): карточку надо обновить. */
export function isStale(error: unknown): boolean {
  return error instanceof ApiError && error.status === 409;
}

/**
 * Причина отказа с теми же именами, что в подсказке неактивной кнопки (ПОДПИСЬ-1): 403 — «у вас нет такой возможности.
 * Её выдают: <имена>.», остальное — как `reasonText`. `inSentence` — причина встаёт после «Не получилось: » (с маленькой
 * буквы); иначе это законченная фраза сама по себе. Разбор — общий, `shared/api/actionError`.
 */
export function useReasonText(): (error: unknown, inSentence: boolean) => Promise<string> {
  return useDescribeAction("projects", OPTIONS);
}

/**
 * Одно место для отказов действий на странице проекта (ПОДПИСЬ-1): 403 и 409 говорят словами («Не удалось: …»), а не
 * молчат. Каждое действие, у которого нет своей строки ошибки рядом с формой, отдаёт сюда `onError`.
 */
export function useActionError(failed?: string): (error: unknown) => void {
  return useSharedActionError("projects", failed, OPTIONS);
}

/** Строка «Не получилось: <причина>» для панелей с собственной строкой ошибки; отдаёт готовый текст в `set`. */
export function useFailedText(): (error: unknown, set: (text: string) => void) => void {
  const { t } = useTranslation("projects");
  const describe = useReasonText();
  return useCallback(
    (error, set) => {
      void describe(error, true).then((reason) => {
        set(t("errors.failed", { reason }));
      });
    },
    [t, describe],
  );
}
