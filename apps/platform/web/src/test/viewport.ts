type Change = (event: { matches: boolean; media: string }) => void;

/** Подписчики `change` media queries (слушатель → его запрос): смена ширины будит их, как браузер при сужении окна. */
const listeners = new Map<Change, string>();

/** Ширина для `(max-width: N)`, если тест задал её отдельно от рабочей (`setViewportWidth(width, phoneWidth)`). */
let phoneWidth: number | null = null;

function matchesAt(width: number, query: string): boolean {
  const min = /\(min-width:\s*(\d+)px\)/.exec(query);
  if (min) return width >= Number(min[1]);
  const max = /\(max-width:\s*(\d+)px\)/.exec(query);
  return max ? (phoneWidth ?? width) <= Number(max[1]) : false;
}

/**
 * jsdom не считает media queries: тест задаёт ширину окна, а `matchMedia` отвечает на `(min-width: Npx)` и `(max-width: Npx)`.
 * `phone` — ширина только для `(max-width: N)`: телефонное поведение на рабочем каркасе (боковое окно открывается как на 1440).
 * Смена ширины посреди теста оповещает подписчиков (`useViewport`, адаптивность antd) — каркас перестраивается, как в браузере.
 */
export function setViewportWidth(width: number, phone: number | null = null): void {
  phoneWidth = phone;
  Object.defineProperty(window, "innerWidth", { writable: true, configurable: true, value: width });
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    configurable: true,
    value: (query: string) => ({
      matches: matchesAt(width, query),
      media: query,
      onchange: null,
      addListener: () => undefined,
      removeListener: () => undefined,
      addEventListener: (_type: string, listener: Change) => {
        listeners.set(listener, query);
      },
      removeEventListener: (_type: string, listener: Change) => {
        listeners.delete(listener);
      },
      dispatchEvent: () => false,
    }),
  });
  for (const [listener, query] of [...listeners]) {
    listener({ matches: matchesAt(width, query), media: query });
  }
}
