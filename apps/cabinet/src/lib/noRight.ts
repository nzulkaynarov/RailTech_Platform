import type { TFunction } from 'i18next';

import type { WhoCan } from '@/api/portal';

/** Сколько имён называем подряд; остальные — «и ещё N». */
const MAX_SHOWN = 3;

/** Имена через запятую, не больше трёх, дальше «и ещё N»; пусто — `null`. */
export function nameList(people: readonly { name: string }[] | undefined, t: TFunction): string | null {
  const all = (people ?? []).map((person) => person.name).filter(Boolean);
  if (!all.length) return null;
  const shown = all.slice(0, MAX_SHOWN).join(', ');
  return all.length > MAX_SHOWN ? `${shown} ${t('noRight.more', { count: all.length - MAX_SHOWN })}` : shown;
}

/**
 * Что сказать контакту без права «действовать» (WAY-OUT): выход вместо причины — коллега, который может (только имя),
 * а если права нет ни у кого — тот, кто его назначит. Тексты — `noRight.*`; `isAdmin` — назначить право можно себе;
 * `holdersKey` — другая фраза о держателях для страницы (`noRight.banner`) и чата (`noRight.messages`).
 */
export function noRightLines(
  whoCan: WhoCan | null | undefined,
  t: TFunction,
  { isAdmin = false, holdersKey = 'noRight.holders' }: { isAdmin?: boolean; holdersKey?: string } = {},
): string[] {
  const holders = nameList(whoCan?.holders, t);
  if (holders) return [t(holdersKey, { names: holders })];
  if (isAdmin) return [t('noRight.nobody'), t('noRight.self')];
  const grantors = nameList(whoCan?.grantors, t);
  if (grantors) return [t('noRight.nobody'), t('noRight.grantors', { names: grantors })];
  return [t('noRight.nobody')];
}

/** Одной строкой, для тоста и текста ошибки диалога. */
export function noRightText(whoCan: WhoCan | null | undefined, t: TFunction, options?: { isAdmin?: boolean; holdersKey?: string }): string {
  return noRightLines(whoCan, t, options).join(' ');
}
