import type { AccessRule } from "../modules/types";
import { ROUTE_GATES, type Gate, type ReadOperation } from "./routeGates.generated";

/**
 * Правило страницы из правил маршрутов (TEMPLATE-DOOR-1): открыта, если сервер отдаёт хотя бы одну из операций.
 * Составное правило («нужны все», разные уровни) одним `AccessRule` не выразить — это ошибка описания страницы, а не
 * тихое сужение или расширение. Модуль не зависит от `access.ts`: реестр настроек читает его при загрузке.
 */
export function readBy(...operations: readonly ReadOperation[]): AccessRule {
  const resources = new Set<string>();
  const levels = new Set<string>();
  for (const operation of operations) {
    const gate: Gate = ROUTE_GATES[operation];
    const [guard, ...rest] = gate;
    if (!guard || rest.length > 0 || (guard[0] === "all" && guard[1].length !== 1)) {
      throw new Error(`gate of ${operation} is not a single "any of" rule`);
    }
    for (const [resource, level] of guard[1]) {
      resources.add(resource);
      levels.add(level);
    }
  }
  if (levels.size !== 1) throw new Error(`gates of ${operations.join(", ")} differ in level`);
  return { anyOf: [...resources], ...(levels.has("full") ? { level: "full" as const } : {}) };
}
