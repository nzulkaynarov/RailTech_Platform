import { useState } from "react";

import type { BatchOutcome } from "./ReviewBulk";

interface Held {
  list: string;
  picked: string[];
  outcome: BatchOutcome | null;
}

const empty = (list: string): Held => ({ list, picked: [], outcome: null });

/**
 * Выбор строк и итог пакета принадлежат одному списку. `list` — всё, что его определяет (вид, поиск, фильтры, страница):
 * ключ сменился — выбора нет, чем бы ни сменился (кнопка, ссылка, «назад»). Изменение, начатое в прежнем списке
 * (ответ пакета после ухода), не применяется.
 */
export function useListSelection(list: string) {
  const [held, setHeld] = useState<Held>(() => empty(list));
  // сброс во время отрисовки: возврат к прежнему адресу не должен вернуть и прежний выбор
  if (held.list !== list) setHeld(empty(list));
  const current = held.list === list ? held : empty(list);
  const change = (patch: (before: Held) => Partial<Held>) => {
    setHeld((before) => (before.list === list ? { ...before, ...patch(before) } : before));
  };
  return {
    picked: current.picked,
    outcome: current.outcome,
    setPicked: (next: string[] | ((before: string[]) => string[])) => {
      change((before) => ({ picked: typeof next === "function" ? next(before.picked) : next }));
    },
    closeOutcome: () => {
      change(() => ({ outcome: null }));
    },
    /** Итог пакета; `nextList` — список, на котором он будет показан (после пакета это первая страница). */
    showOutcome: (nextList: string, outcome: BatchOutcome) => {
      change(() => ({ list: nextList, picked: outcome.keep, outcome }));
    },
  };
}
