import type { TFunction } from 'i18next';

import type { WhoCan } from '@/api/portal';

/**
 * Что сказать контакту без права «действовать» (WAY-OUT): одна короткая причина и выход — коллега, который может
 * (только имя), а если права нет ни у кого — тот, кто его выдаст. Тексты — `noRight.*`; `isAdmin` — выдать право можно себе.
 */
export function noRightLines(whoCan: WhoCan | null | undefined, t: TFunction, { isAdmin = false }: { isAdmin?: boolean } = {}): string[] {
  const holders = names(whoCan?.holders);
  if (holders) return [t('noRight.reason'), t('noRight.holders', { names: holders })];
  const grantors = names(whoCan?.grantors);
  if (isAdmin) return [t('noRight.nobody'), t('noRight.self')];
  if (grantors) return [t('noRight.nobody'), t('noRight.grantors', { names: grantors })];
  return [t('noRight.nobody')];
}

/** Одной строкой, для тоста и текста ошибки диалога. */
export function noRightText(whoCan: WhoCan | null | undefined, t: TFunction, options?: { isAdmin?: boolean }): string {
  return noRightLines(whoCan, t, options).join(' ');
}

/** Колонка «кто может» одной строкой; пусто — `null`. */
function names(people: readonly { name: string }[] | undefined): string | null {
  const list = (people ?? []).map((person) => person.name).filter(Boolean);
  return list.length ? list.join(', ') : null;
}
