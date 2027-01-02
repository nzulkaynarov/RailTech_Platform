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

/**
 * The width the words of a cell need so that lines break between words and at hyphens only, px (0 without a canvas):
 * the widest word of letters. What stands beside the text (a picture) is counted, except for a person: there the picture
 * goes above the name. Numbers, codes and addresses break where they must.
 */
function longestWord(cell: HTMLElement, person: boolean): number {
  if (cell.classList.contains("pf-cell-clip")) return 0;
  const context = document.createElement("canvas").getContext("2d");
  if (!context) return 0;
  const walker = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT);
  let widest = 0;
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const holder = node.parentElement;
    // a folded column shows its value inside another cell: it wraps there and widens nothing
    if (
      !holder ||
      holder.closest(".pf-dt-fold, .pf-sr-only, .pf-entity__pic, .ant-avatar, .ant-tag")
    )
      continue;
    const words = (node.textContent ?? "")
      .split(/[\s\-‐–—/]+/)
      .map((word) => word.replace(/^[«"'([]+|[»"')\].,:;!?…]+$/g, ""))
      .filter((word) => word.length >= 4 && /^\p{L}+$/u.test(word));
    if (words.length === 0) continue;
    context.font = getComputedStyle(holder).font;
    const word = Math.ceil(Math.max(...words.map((w) => context.measureText(w).width))) + 2;
    // only a picture beside the text: an offset taken from the cell would grow with the column and never settle
    const entity = person ? null : holder.closest(".pf-entity");
    const indent = entity
      ? Math.max(0, holder.getBoundingClientRect().left - entity.getBoundingClientRect().left)
      : 0;
    widest = Math.max(widest, Math.ceil(word + indent));
  }
  return widest;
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
      let widest = longestWord(cell, cell.classList.contains("pf-cell-person"));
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
