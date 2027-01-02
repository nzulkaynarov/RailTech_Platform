import type { AccessRule } from "../modules/types";
import { ROUTE_GATES, type Gate, type GateRule, type ReadOperation } from "./routeGates.generated";

/**
 * Правило страницы из правил маршрутов (TEMPLATE-DOOR-1): открыта, если сервер отдаёт хотя бы одну из операций.
 * Одна операция с разными уровнями или несколькими условиями берётся как есть (`gate`); объединить такие операции нельзя —
 * это ошибка описания страницы, а не тихое сужение или расширение. Модуль не зависит от `access.ts`: реестр настроек
 * читает его при загрузке.
 */
export function readBy(...operations: readonly ReadOperation[]): AccessRule {
  const resources = new Set<string>();
  const levels = new Set<string>();
  let plain = true;
  for (const operation of operations) {
    const gate: Gate = ROUTE_GATES[operation];
    const [guard, ...rest] = gate;
    if (!guard || rest.length > 0 || (guard[0] === "all" && guard[1].length !== 1)) {
      plain = false;
      continue;
    }
    for (const [resource, level] of guard[1]) {
      resources.add(resource);
      levels.add(level);
    }
  }
  if (plain && levels.size === 1) {
    return { anyOf: [...resources], ...(levels.has("full") ? { level: "full" as const } : {}) };
  }
  const [only, ...others] = operations;
  if (only !== undefined && others.length === 0) return { gate: ROUTE_GATES[only] };
  throw new Error(`gates of ${operations.join(", ")} cannot be joined into one rule`);
}

/** Правило в виде условий сервера: все условия должны выполняться, внутри «любой из» — хотя бы одно. */
export function clausesOf(rule: AccessRule): Gate {
  if ("gate" in rule) return rule.gate;
  const keys = "resource" in rule ? [rule.resource] : rule.anyOf;
  return [["any", keys.map((key): GateRule => [key, rule.level ?? "read"])]];
}

/** Все разделы, которые называет правило. */
export function ruleResources(rule: AccessRule): string[] {
  return [...new Set(clausesOf(rule).flatMap(([, rules]) => rules.map(([resource]) => resource)))];
}

/**
 * Своё право раздела и вдобавок правило данных: страница открыта тому, у кого есть `capability` **и** кому сервер отдаёт
 * данные. Уже сервера — намеренно (`pageGates.test.ts`, KNOWN); шире не бывает.
 */
export function alsoNeeds(capability: string, data: AccessRule): AccessRule {
  return { gate: [["all", [[capability, "read"]]], ...clausesOf(data)] };
}
