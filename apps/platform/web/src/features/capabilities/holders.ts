import type { TFunction } from "i18next";

import { useGetCapabilityHolders } from "../../shared/api/generated/platform-bff";
import type { CapabilityHolders } from "../../shared/api/generated/model";

/** Сколько имён называет отказ; остальные — «и ещё N». */
const SHOWN = 3;

/** «Вера Бухгалтерова, Олег Счётов и ещё 2»: до трёх имён, дальше счётчик. */
export function holderNames(t: TFunction, people: readonly { name: string }[]): string {
  const shown = people.slice(0, SHOWN).map((p) => p.name);
  const rest = people.length - shown.length;
  return rest > 0
    ? `${shown.join(", ")} ${t("capabilities:denied.holdersMore", { count: rest })}`
    : shown.join(", ");
}

/**
 * Кто может это сделать — одна фраза отказа (ACCESS-HINT): «Это могут: <имена>.»; не может никто — честно об этом и куда идти
 * администратору. `null` — список не пришёл (нет данных, не «никого»): экран говорит прежними словами.
 */
export function holdersSentence(
  t: TFunction,
  holders: CapabilityHolders | undefined,
): string | null {
  if (holders === undefined || !holders.known) return null;
  return holders.items.length === 0
    ? t("capabilities:denied.nobodyHolds")
    : t("capabilities:denied.holders", { names: holderNames(t, holders.items) });
}

/** Кто может сделать то, на что у сотрудника нет права (`enabled` — только после отказа). */
export function useHolders(resource: string | undefined, need: "read" | "full", enabled: boolean) {
  return useGetCapabilityHolders(
    { resource: resource ?? "", need },
    { query: { enabled: enabled && resource !== undefined, retry: false, staleTime: 60_000 } },
  );
}
