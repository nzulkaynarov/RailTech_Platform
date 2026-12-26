/**
 * Какие столбцы скрыть, чтобы таблица поместилась в рамку шириной `avail` (0 — ширина ещё неизвестна: ничего не прячем).
 * Прячем по одному: сначала с наибольшим `priority`, при равенстве — правый. Столбцы без приоритета не трогаем.
 */
export function fitHidden(
  ids: readonly string[],
  widthOf: (id: string) => number,
  priorityOf: (id: string) => number,
  avail: number,
): string[] {
  if (avail <= 0) return [];
  const left = [...ids];
  const out: string[] = [];
  const total = () => left.reduce((sum, id) => sum + widthOf(id), 0);
  while (total() > avail) {
    let pick = -1;
    left.forEach((id, index) => {
      const p = priorityOf(id);
      if (p > 0 && (pick < 0 || p >= priorityOf(left[pick] ?? ""))) pick = index;
    });
    if (pick < 0) break;
    out.push(...left.splice(pick, 1));
  }
  return out;
}

/** The width a person column grows to, px: the picture and a 144 px name in one line. */
export const PERSON_MAX = 200;

/**
 * Person columns take the room that is spare above the minimum `flexMin` of each flexible column (`null`): on a wide screen
 * a name stands in one line, a narrower table keeps the column as it is and the name wraps.
 */
export function growPeople(
  widths: readonly (number | null)[],
  ids: readonly string[],
  isPerson: (id: string) => boolean,
  avail: number,
  flexMin: number,
): (number | null)[] {
  const people = widths.filter(
    (width, index) => width !== null && width < PERSON_MAX && isPerson(ids[index] ?? ""),
  ).length;
  if (avail <= 0 || people === 0) return [...widths];
  const taken = widths.reduce<number>((sum, width) => sum + (width ?? flexMin), 0);
  const share = Math.floor(Math.max(0, avail - taken) / people);
  return widths.map((width, index) =>
    width !== null && width < PERSON_MAX && isPerson(ids[index] ?? "")
      ? Math.min(PERSON_MAX, width + share)
      : width,
  );
}
