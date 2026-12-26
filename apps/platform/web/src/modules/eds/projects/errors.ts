import type { TFunction } from "i18next";
import { useCallback, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  actionReason,
  statusReason,
  useActionError as useSharedActionError,
  useDescribeAction,
} from "../../../shared/api/actionError";
import { ApiError } from "../../../shared/api/errors";
import { useRefreshCard } from "./useProjectMutations";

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

/**
 * Окно действия по проекту, которое могло устареть (отметки доставки, приёмка и претензия): 403 и 409 говорят общим
 * переводчиком; 409 — состояние уже другое, поэтому карточка под окном перечитывается, а повторное «Сохранить»
 * запрещено (SHIP-NEXT-1, WAY-ACCEPT-1). `target` — куда ведёт следующий шаг, если сервер его назвал.
 */
export function useStaleRefusal(objectId: string, fallback: string) {
  const describe = useReasonText();
  const refresh = useRefreshCard(objectId);
  const [failure, setFailure] = useState<string | null>(null);
  const [refused, setRefused] = useState(false);
  const [target, setTarget] = useState<string | null>(null);
  const onError = useCallback(
    (error: unknown) => {
      const reason = statusReason(error);
      if (error instanceof ApiError && (reason === "forbidden" || reason === "conflict")) {
        if (reason === "conflict") {
          setRefused(true);
          setTarget(error.next?.target ?? null);
          refresh();
        }
        void describe(error, false).then(setFailure);
        return;
      }
      setFailure(error instanceof ApiError ? error.message : fallback);
    },
    [describe, refresh, fallback],
  );
  const clear = useCallback(() => {
    setFailure(null);
  }, []);
  return { failure, refused, target, onError, clear };
}
