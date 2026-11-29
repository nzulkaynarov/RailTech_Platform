import type { Notification } from "../shared/api/generated/model";

/**
 * КОЛОКОЛ-1: номера объектов, по которым решение принято, — их уведомления «Требуют действия» закрыты (в BFF то же делает
 * событие `notice_resolved`). Живёт в памяти страницы; отдельный модуль, чтобы решения (КП, подпись) и лента не импортировали друг друга.
 */
const closedNumbers = new Set<string>();

export function closeMockNotifications(number: string): void {
  closedNumbers.add(number);
}

export function isMockNotificationClosed(n: Pick<Notification, "object">): boolean {
  return n.object !== undefined && closedNumbers.has(n.object.number);
}

export function resetClosedMockNotifications(): void {
  closedNumbers.clear();
}
