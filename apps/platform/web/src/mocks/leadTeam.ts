import { readZones } from "./zones";

/**
 * Команда держателя зоны (ЛИД-4), как в CRM: зону держит ответственный или заместитель действующей зоны, команда —
 * люди этих зон (ответственный, заместитель, куратор) без него самого. `null` — зоны нет, вида «Команда» нет.
 */
export function teamOf(me: string | number | undefined): ReadonlySet<string> | null {
  if (me === undefined) return null;
  const held = readZones().filter(
    (zone) => zone.active && (zone.responsibleId === String(me) || zone.deputyId === String(me)),
  );
  if (held.length === 0) return null;
  const people = held.flatMap((zone) => [zone.responsibleId, zone.deputyId, zone.curatorId]);
  return new Set(people.filter((id): id is string => id !== null && id !== String(me)));
}
