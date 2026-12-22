import type { UnownedItem, UnownedItemKind } from "../../shared/api/generated/model";

/** Виды «без ответственного» в порядке показа; слова — `modules:dashboard.unowned.kind.<вид>` (один словарь на страницу и плитку). */
export const UNOWNED_KINDS: readonly UnownedItemKind[] = [
  "lead",
  "client",
  "deal",
  "request",
  "mail",
  "instruction",
];

export interface UnownedGroup {
  /** Ключ группы: прежний ответственный (или «неизвестен») */
  key: string;
  former: string | null;
  proposed: { id: string; name: string } | null;
  items: UnownedItem[];
}

/** Строки по прежнему ответственному: один человек — одно действие «Передать всё». */
export function groupByFormer(items: readonly UnownedItem[]): UnownedGroup[] {
  const groups = new Map<string, UnownedGroup>();
  for (const item of items) {
    const key = item.former ?? "";
    const group = groups.get(key) ?? {
      key,
      former: item.former ?? null,
      proposed: item.proposed ?? null,
      items: [],
    };
    group.proposed ??= item.proposed ?? null;
    group.items.push(item);
    groups.set(key, group);
  }
  return [...groups.values()];
}
