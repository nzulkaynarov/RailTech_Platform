import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import type { RefusalPerson } from "../api/errors";
import { whoSentence } from "../../features/capabilities/holders";

/**
 * Причина неактивной кнопки (Б-2): одна короткая строка рядом с кнопкой, пока действие недоступно; кнопка ссылается на
 * неё через `aria-describedby`. Нет причины — нет строки. WAY-OUT: `who` — кто может это сделать (имя и должность из
 * ответа сервера), `action` — что сделать здесь же (ссылка или кнопка).
 */
export function DisabledReason({
  id,
  children,
  who,
  action,
}: {
  id: string;
  children?: string | null;
  who?: readonly RefusalPerson[] | null;
  action?: ReactNode;
}) {
  const { t } = useTranslation("capabilities");
  if (!children) return null;
  const sentence = who && who.length > 0 ? whoSentence(t, who) : null;
  return (
    <p id={id} className="pf-hint pf-disabled-reason">
      {children}
      {sentence ? ` ${sentence}` : null}
      {action ? <> {action}</> : null}
    </p>
  );
}
