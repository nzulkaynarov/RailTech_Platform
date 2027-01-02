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

/** The widest word of a person's name in the cell, px (0 without a canvas): a name wraps between words only. */
function longestWord(cell: HTMLElement): number {
  const name = cell.querySelector<HTMLElement>(".pf-entity__name");
  if (!name) return 0;
  const context = document.createElement("canvas").getContext("2d");
  if (!context) return 0;
  context.font = getComputedStyle(name).font;
  const words = name.textContent.split(/[\s-]+/);
  return Math.ceil(Math.max(0, ...words.map((word) => context.measureText(word).width))) + 2;
}

/**
 * Width each column needs so that no tag and no button in it is cut and no name breaks in the middle of a word: the
 * widest of them and the cell paddings.
 */
export function contentWidths(
  table: HTMLTableElement,
  ids: readonly string[],
): Record<string, number> {
  const out: Record<string, number> = {};
  for (const row of table.querySelectorAll<HTMLTableRowElement>(
    ":scope > tbody > tr:not(.pf-dt-note)",
  )) {
    ids.forEach((id, index) => {
      const cell = row.cells.item(index);
      if (!cell) return;
      let widest = cell.classList.contains("pf-cell-person") ? longestWord(cell) : 0;
      for (const mark of cell.querySelectorAll<HTMLElement>(
        ".ant-tag, .ant-btn:not(.ant-btn-link, .pf-dt-link, .ant-btn-icon-only)",
      )) {
        // a folded column shows its pairs inside another cell: they wrap there and widen nothing
        if (!mark.closest(".pf-dt-fold")) widest = Math.max(widest, mark.scrollWidth + 2);
      }
      if (widest === 0) return;
      const style = getComputedStyle(cell);
      const need = Math.ceil(
        widest + (parseFloat(style.paddingLeft) || 0) + (parseFloat(style.paddingRight) || 0),
      );
      out[id] = Math.max(out[id] ?? 0, need);
    });
  }
  return out;
}
