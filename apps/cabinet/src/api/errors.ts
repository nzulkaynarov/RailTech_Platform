import i18n from '@/i18n';
import type { TFunction } from 'i18next';

import { formatDateTime } from '@/lib/format';
import { noRightText } from '@/lib/noRight';

import { isPortalApiError, type DeliveryDecision } from './portal';

/**
 * Ошибка портала → ключ i18n (CONVENTIONS.md §5): код из `{"detail": CODE}`, для которого есть текст
 * `apiErrors.<CODE>`, показывается своим текстом; иначе — общий текст по HTTP-статусу.
 * 404 всегда «не найдено» — без намёка, существует ли чужая сущность.
 */
const BY_STATUS: Record<number, string> = {
  0: 'NETWORK',
  401: 'UNAUTHORIZED',
  403: 'FORBIDDEN',
  404: 'NOT_FOUND',
  410: 'MAGIC_LINK_EXPIRED',
  // 413 прокси приходит без тела (SEC-AUTH-1)
  413: 'PAYLOAD_TOO_LARGE',
  422: 'VALIDATION_ERROR',
};

export function apiErrorKey(error: unknown): string {
  if (!isPortalApiError(error)) return 'apiErrors.UNKNOWN';
  if (error.status === 404) return 'apiErrors.NOT_FOUND';
  const own = `apiErrors.${error.code}`;
  if (i18n.exists(own)) return own;
  const byStatus = BY_STATUS[error.status];
  return byStatus ? `apiErrors.${byStatus}` : 'apiErrors.UNKNOWN';
}

/** Отказ по строке поставки: что с ней сейчас и кто и когда это записал (`delivery_decision`, WAY-ACCEPT-2). */
function decisionText({ state, side, by, at }: DeliveryDecision, t: TFunction): string {
  const reason = t(`deliveryRefusal.${state}`);
  if (!side || !at) return reason;
  const who = side === 'you' || !by ? t(`deliveryRefusal.who.${side}`) : t(`deliveryRefusal.who.${side}Named`, { name: by });
  return `${reason} ${t('deliveryRefusal.recorded', { who, at: formatDateTime(at) })}`;
}

/** Отказ «решение по строке уже не принять»: окно решения устарело — повторная отправка ничего не даст. */
export function isStaleLine(error: unknown): boolean {
  return isPortalApiError(error, 409) && error.code === 'DELIVERY_LINE_NOT_ACCEPTABLE';
}

/**
 * Единственный переводчик отказа действию клиента (WAY-OUT): текст по коду `apiErrors.<CODE>`, а отказ «нет права
 * действовать» (403 `FORBIDDEN` с `who_can`) называет коллегу, который может, или того, кто выдаст право. Экран свой разбор
 * кода и статуса не заводит — зовёт эту функцию.
 */
export function refusalText(error: unknown, t: TFunction): string {
  if (isPortalApiError(error, 403) && error.code === 'FORBIDDEN' && error.whoCan) return noRightText(error.whoCan, t);
  if (isPortalApiError(error) && error.deliveryDecision) return decisionText(error.deliveryDecision, t);
  return t(apiErrorKey(error));
}

/**
 * Код ошибки строки (построчные ответы «Моих товаров» и подобные) → ключ i18n: известный — свой текст `<prefix>.<CODE>`,
 * незнакомый — общий текст. ErrorCode портала — открытое множество (CONTRACTS §7.2): новый код ERP не должен показываться
 * клиенту ключом перевода.
 */
export function rowErrorKey(prefix: string, code: string): string {
  const own = `${prefix}.${code}`;
  return i18n.exists(own) ? own : 'apiErrors.UNKNOWN';
}

/**
 * Ошибка входа (magic-link, Telegram): 429 — лимит попыток входа, 403 — доступ закрыт
 * (компания в архиве, Q-18); остальное — как везде.
 */
export function loginErrorKey(error: unknown): string {
  // B-MAIL-1: пять неверных кодов — свой текст «запросите новый код», а не общий лимит входа.
  if (isPortalApiError(error, 429) && error.code === 'LOGIN_CODE_LOCKED') return 'apiErrors.LOGIN_CODE_LOCKED';
  // SEC-CODE-1: дневные границы — свой текст «войдите по ссылке из письма / повторите завтра».
  if (isPortalApiError(error, 429) && (error.code === 'LOGIN_CODE_DAY_LIMIT' || error.code === 'LOGIN_LINK_DAY_LIMIT')) {
    return `apiErrors.${error.code}`;
  }
  if (isPortalApiError(error, 429)) return 'auth.errors.TOO_MANY_REQUESTS';
  if (isPortalApiError(error, 403)) return 'auth.errors.FORBIDDEN';
  return apiErrorKey(error);
}

/** «N сек» / «N мин» для ожидания по `Retry-After`: до минуты — секунды, дальше — минуты с округлением вверх. */
export function waitText(seconds: number, t: TFunction): string {
  return seconds < 60 ? t('auth.errors.waitSeconds', { n: Math.max(1, seconds) }) : t('auth.errors.waitMinutes', { n: Math.ceil(seconds / 60) });
}

/**
 * Текст ошибки входа. 429 с `Retry-After` — «повторите через N мин/сек»; без заголовка — «попробуйте позже»;
 * остальное — по `loginErrorKey`.
 */
export function loginErrorText(error: unknown, t: TFunction): string {
  if (isPortalApiError(error, 429) && error.code !== 'LOGIN_CODE_LOCKED' && error.retryAfter !== null && error.retryAfter > 0) {
    return t('auth.errors.TOO_MANY_REQUESTS_WAIT', { wait: waitText(error.retryAfter, t) });
  }
  return t(loginErrorKey(error));
}

/**
 * Отказ на просьбу прислать письмо входа. Часовой предел писем на адрес приходит без `Retry-After` (429 с `Retry-After` —
 * лимит с одного узла): письмо уже у человека, поэтому называем его ссылку и менеджера, а не «попробуйте позже».
 */
export function loginLetterErrorText(error: unknown, t: TFunction): string {
  if (isPortalApiError(error, 429) && error.code === 'TOO_MANY_REQUESTS' && !(error.retryAfter !== null && error.retryAfter > 0)) {
    return t('auth.errors.LETTER_HOUR_LIMIT');
  }
  return loginErrorText(error, t);
}
