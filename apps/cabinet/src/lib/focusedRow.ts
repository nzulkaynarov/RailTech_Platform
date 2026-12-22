import { useEffect, useRef } from 'react';
import { useSearchParams } from 'react-router-dom';

/** Классы выделенной строки (`?focus=<id>` — ссылка уведомления колокольчика и `start_param` Mini App, NOTIFY-2). */
export const FOCUSED_ROW = 'ring-2 ring-primary ring-inset bg-accent/60';

/**
 * Строка из `?focus=<id>`: выделена и прокручена в видимую область один раз, когда список отрисован. Нет такой строки
 * (объект скрыт, ещё не выставлен) — просто список.
 */
export function useFocusedRow(): string | null {
  const [params] = useSearchParams();
  const focus = params.get('focus');
  const scrolled = useRef<string | null>(null);
  useEffect(() => {
    if (!focus || scrolled.current === focus) return;
    const row = document.querySelector<HTMLElement>('[data-focused-row="true"]');
    if (!row) return;
    scrolled.current = focus;
    row.scrollIntoView?.({ block: 'center' });
  });
  return focus;
}
