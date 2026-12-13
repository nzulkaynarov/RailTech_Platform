import type { Employee } from "../../shared/api/generated/model";

/**
 * Сервер подсказывает: сотрудник выше вашего уровня (`can_manage = false`, ADR-0033 п. 6) — править его нельзя. Подсказки нет
 * (`undefined`) — действия доступны, решает сервер при записи.
 */
export function isAboveYou(employee: Pick<Employee, "can_manage">): boolean {
  return employee.can_manage === false;
}

/** Id единственной причины в блоке действий карточки; кнопки блока ссылаются на неё через `aria-describedby`. */
export function accountAboveId(employee: Pick<Employee, "id">): string {
  return `account-above-${employee.id}`;
}
