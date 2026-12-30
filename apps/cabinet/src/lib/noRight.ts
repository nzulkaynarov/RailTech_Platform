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
 * Что сказать контакту без права «действовать» (WAY-OUT): выход вместо причины.
 * Есть коллега, который входил в кабинет, — называем его; право держат только те, кто ещё не входил, — называем их;
 * не названо никого — право вернёт менеджер (имя и телефон, если сервер их знает), а без менеджера — наша компания. `null` — данных нет (гость по ссылке
 * на документ): нейтральный отказ без имён. `holdersKey` — другая фраза о держателях для страницы и чата.
 */
export function noRightLines(
  whoCan: WhoCan | null | undefined,
  t: TFunction,
  { holdersKey = 'noRight.holders' }: { holdersKey?: string } = {},
): string[] {
  if (!whoCan) return [t('apiErrors.FORBIDDEN')];
  const holders = nameList(whoCan.holders, t);
  if (holders) return [t(holdersKey, { names: holders })];
  const pending = nameList(whoCan.pending, t);
  if (pending) return [t('noRight.pending', { names: pending })];
  const manager = whoCan.manager;
  if (manager?.phone) return [t('noRight.nobody'), t('noRight.manager', { name: manager.name, phone: manager.phone })];
  if (manager) return [t('noRight.nobody'), t('noRight.managerName', { name: manager.name })];
  // no manager to name: nothing is promised on his behalf
  return [t('noRight.nobody'), t('noRight.contactUs')];
}

/** Одной строкой, для тоста и текста ошибки диалога. */
export function noRightText(whoCan: WhoCan | null | undefined, t: TFunction, options?: { holdersKey?: string }): string {
  return noRightLines(whoCan, t, options).join(' ');
}
