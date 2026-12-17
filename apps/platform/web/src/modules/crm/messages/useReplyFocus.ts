import { useEffect } from "react";
import { useSearchParams } from "react-router";

/** Параметр адреса: «Ответить» из карточки письма открывает переписку лида сразу в поле ответа (CONV-1). */
export const REPLY_PARAM = "reply";

/** Поле ответа переписки: редактор письма (contenteditable) или простое поле */
const REPLY_FIELD = 'form.pf-msg-composer [contenteditable="true"], form.pf-msg-composer textarea';

/**
 * Переход «Ответить» с карточки письма (`?reply=1`): поле ответа получает фокус, как только оно появилось (редактор письма
 * монтируется не сразу), и параметр убирается — повторное открытие карточки фокус не уводит.
 */
export function useReplyFocus(enabled = true) {
  const [params, setParams] = useSearchParams();
  const wanted = enabled && params.get(REPLY_PARAM) === "1";
  useEffect(() => {
    if (!wanted) return;
    let frame = 0;
    let tries = 0;
    const attempt = () => {
      const field = document.querySelector<HTMLElement>(REPLY_FIELD);
      if (field) {
        field.focus();
        setParams(
          (prev) => {
            const next = new URLSearchParams(prev);
            next.delete(REPLY_PARAM);
            return next;
          },
          { replace: true },
        );
        return;
      }
      tries += 1;
      if (tries < 30) frame = requestAnimationFrame(attempt);
    };
    frame = requestAnimationFrame(attempt);
    return () => {
      cancelAnimationFrame(frame);
    };
  }, [wanted, setParams]);
}
