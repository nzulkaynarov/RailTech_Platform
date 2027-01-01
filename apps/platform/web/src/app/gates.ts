import type { Me } from "../shared/api/generated/model";
import { canSee, levelOf } from "./access";
import { ROUTE_GATES, type Gate, type ReadOperation } from "./routeGates.generated";

/**
 * Ворота экрана — правило маршрута BFF, который отдаёт его данные (TEMPLATE-DOOR-1). Сам веб «какая возможность
 * открывает что» не пишет: таблица `ROUTE_GATES` собирается из охранников маршрутов (`make -C apps/platform rbac`).
 */
export function passesGate(me: Me, gate: Gate): boolean {
  return gate.every(([mode, rules]) => {
    if (mode === "any_section") return Object.keys(me.resources).length > 0;
    const allowed = ([resource, need]: readonly [string, string]) =>
      need === "full" ? levelOf(me, resource) === "full" : canSee(me, { resource });
    return mode === "any" ? rules.some(allowed) : rules.every(allowed);
  });
}

/** Отдаст ли сервер сотруднику данные этой операции. */
export function canRead(me: Me, operation: ReadOperation): boolean {
  return passesGate(me, ROUTE_GATES[operation]);
}
