import { cloneElement, useId, type ReactElement, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';

import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { noRightLines } from '@/lib/noRight';
import { cn } from '@/lib/utils';

import { useCanAct, useWhoCan } from './useMe';

/** Показывает действие только контакту с правом действовать; остальным — `fallback` (по умолчанию ничего). */
export function CanAct({ children, fallback = null }: { children: ReactNode; fallback?: ReactNode }) {
  return useCanAct() ? <>{children}</> : <>{fallback}</>;
}

/** Выход одним текстом: «Кто может: Анна К.»; `holdersKey` — фраза для страницы или чата (WAY-OUT). */
export function NoRightText({ className, holdersKey }: { className?: string; holdersKey?: string }) {
  const { t } = useTranslation();
  const whoCan = useWhoCan();
  return <span className={className}>{noRightLines(whoCan, t, { holdersKey }).join(' ')}</span>;
}

/**
 * Действие клиента (принять КП, подписать договор, приложить платёжку, принять акт или поставку, вернуть, оспорить).
 * С правом — кнопка как есть. Без права — та же кнопка, видимая и недоступная (`aria-disabled`, остаётся в порядке
 * обхода, причина — в `aria-describedby`): нажатие или Enter открывает причину и имя коллеги, который может.
 * Скрывать действие молча нельзя.
 */
export function GatedAction({ children }: { children: ReactElement<{ className?: string }> }) {
  const canAct = useCanAct();
  const { t } = useTranslation();
  const whoCan = useWhoCan();
  const reasonId = useId();
  if (canAct) return children;
  const lines = noRightLines(whoCan, t);
  return (
    <>
      <Popover>
        <PopoverTrigger asChild>
          {cloneElement(children, {
            ...({ onClick: undefined, 'aria-disabled': true, 'aria-describedby': reasonId, 'data-no-right': '' } as object),
            className: cn(children.props.className, 'cursor-not-allowed opacity-50'),
          })}
        </PopoverTrigger>
        <PopoverContent role="status" data-testid="no-right" side="top" align="start" collisionPadding={16}>
          {lines.map((line) => (
            <p key={line}>{line}</p>
          ))}
        </PopoverContent>
      </Popover>
      <span id={reasonId} className="sr-only">
        {lines.join(' ')}
      </span>
    </>
  );
}
