import type { TFunction } from "i18next";

import {
  actionReason,
  useActionError as useSharedActionError,
} from "../../../shared/api/actionError";
import { ApiError } from "../../../shared/api/errors";

const CONFLICT = "contract_transition_not_allowed";

/** Причина отказа действия по проекту словом: общий разбор `shared/api/actionError`, словарь `projects:errors`. */
export function reasonText(t: TFunction<"projects">, error: unknown): string {
  return actionReason(t, error, "projects", CONFLICT);
}

/** Отказ из-за того, что документ уже в другом статусе (кто-то опередил): карточку надо обновить. */
export function isStale(error: unknown): boolean {
  return error instanceof ApiError && error.status === 409;
}

/**
 * Одно место для отказов действий на странице проекта (ПОДПИСЬ-1): 403 и 409 говорят словами («Не удалось: …»), а не
 * молчат. Каждое действие, у которого нет своей строки ошибки рядом с формой, отдаёт сюда `onError`.
 */
export function useActionError(failed?: string): (error: unknown) => void {
  return useSharedActionError("projects", failed, CONFLICT);
}
