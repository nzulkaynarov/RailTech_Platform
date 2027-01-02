import type { Schemas } from '@/api/portal';

/**
 * Статусы из контракта → подпись (`status.<entity>.<code>` в словарях) и тон бейджа (семантический
 * токен: success / warning / danger / info / neutral). Код сравнивается как есть, показывается подпись
 * (CONVENTIONS.md §5). Тон отвечает на вопрос клиента «нужно ли что-то от меня»: warning — ждём его решения.
 */
export type StatusTone = 'success' | 'warning' | 'danger' | 'info' | 'neutral';

type StatusMaps = {
  request: Schemas['RequestStatus'];
  quote: Schemas['QuoteStatus'];
  contract: Schemas['ContractStatus'];
  invoice: Schemas['InvoiceStatus'];
  proof: Schemas['PaymentProofStatus'];
  act: Schemas['ActStatus'];
  delivery: Schemas['DeliveryStatus'];
  availability: Schemas['Availability'];
  /** Статус карточки партнёра («Мои товары»): цвет и подпись как у Ozon / Wildberries — серый, синий, оранжевый, зелёный. */
  partner: Schemas['PartnerCardStatus'];
  /** Свежесть цены партнёра. */
  freshness: Schemas['OfferFreshness'];
};

export type StatusEntity = keyof StatusMaps;

/** Код статуса сущности — единственное место, где сущность связана со своим перечнем из контракта. */
export type StatusCode<E extends StatusEntity> = StatusMaps[E];

const TONES: { [E in StatusEntity]: Record<StatusMaps[E], StatusTone> } = {
  request: { new: 'info', in_progress: 'info', quoted: 'warning', closed: 'neutral' },
  quote: {
    sent: 'warning',
    viewed: 'warning',
    accepted: 'success',
    rejected: 'neutral',
    expired: 'neutral',
    closed: 'neutral',
    withdrawn: 'neutral',
    superseded: 'neutral',
  },
  contract: {
    sent: 'warning',
    signed_by_client: 'info',
    signed_by_company: 'warning',
    signed: 'success',
    cancelled: 'neutral',
  },
  invoice: { issued: 'info', partially_paid: 'warning', paid: 'success', overdue: 'danger', cancelled: 'neutral' },
  proof: { pending: 'info', confirmed: 'success', rejected: 'danger' },
  // Решения самого клиента («Отклонено», «Возвращён с замечаниями», «Есть замечания») — его выбор, не сбой: нейтрально
  act: { issued: 'warning', accepted: 'success', returned: 'neutral' },
  delivery: {
    assembling: 'neutral',
    in_transit: 'info',
    ready_to_ship: 'info',
    shipped: 'info',
    delivered: 'success',
    accepted: 'success',
    disputed: 'neutral',
  },
  availability: { in_stock: 'success', on_order: 'neutral', expected: 'info' },
  // Черновик — серый (ничего не ждём), на проверке — синий (ждём нас), возвращена — оранжевый (нужно исправить), опубликована — зелёный
  partner: { draft: 'neutral', review: 'info', returned: 'warning', published: 'success', matched: 'neutral', set_aside: 'neutral' },
  freshness: { fresh: 'success', expiring: 'warning', stale: 'warning', expired: 'danger' },
};

/**
 * Тона статусов, подпись которых экран берёт из своего словаря (не из `status.<entity>.<code>`): заказ поставщику и запрос
 * цены партнёра, проверка нашим сотрудником (документ товара, смена реквизитов). Цвет по смыслу задаётся здесь, не на экране.
 */
const DISPLAY_TONES = {
  // «Отправлен» ждёт подтверждения партнёра — его ход
  partnerOrder: { draft: 'neutral', sent: 'warning', confirmed: 'info', received: 'success', cancelled: 'neutral' },
  partnerRfq: { sent: 'info', answered: 'success', failed: 'neutral' },
  // На проверке у нашего сотрудника — ждём нас, не клиента (как `partner.review`); отклонён — отказ
  review: { pending: 'info', approved: 'success', rejected: 'danger' },
} as const satisfies Record<string, Record<string, StatusTone>>;

export function displayTone<K extends keyof typeof DISPLAY_TONES>(kind: K, code: keyof (typeof DISPLAY_TONES)[K]): StatusTone {
  return (DISPLAY_TONES[kind] as Record<string, StatusTone>)[code as string] ?? 'neutral';
}

export function statusTone<E extends StatusEntity>(entity: E, code: StatusMaps[E]): StatusTone {
  return (TONES[entity] as Record<string, StatusTone>)[code] ?? 'neutral';
}

/** Ключ подписи статуса; полнота ключей во всех словарях проверяется тестом `status.test.ts`. */
export function statusLabelKey<E extends StatusEntity>(entity: E, code: StatusMaps[E]): string {
  return `status.${entity}.${code}`;
}

/** Все коды сущности — для тестов полноты словарей и фильтров. */
export function statusCodes<E extends StatusEntity>(entity: E): StatusMaps[E][] {
  return Object.keys(TONES[entity]) as StatusMaps[E][];
}

export const STATUS_ENTITIES = Object.keys(TONES) as StatusEntity[];

/** Действует ли ещё КП: решение клиента возможно только в статусах «отправлено / просмотрено». */
export function isQuoteOpen(status: Schemas['QuoteStatus']): boolean {
  return status === 'sent' || status === 'viewed';
}

/** Договор ждёт подписи клиента. */
export function contractAwaitsClient(status: Schemas['ContractStatus']): boolean {
  return status === 'sent' || status === 'signed_by_company';
}

/** The client still has to agree to the edition: the server says so (no remarks of the client wait for our answer). */
export function contractAwaitsAcceptance(contract: { awaits_client_acceptance?: boolean }): boolean {
  return contract.awaits_client_acceptance === true;
}

/**
 * Что дальше по договору после согласия клиента: подписаны ли мы — по факту подписи, а не по статусу. `null` — сторона
 * клиента ещё не сделана или договор уже подписан/отменён (об этом говорит сам статус).
 */
export function contractNextStepKey(contract: {
  status: string;
  signed_by_company_at?: string | null;
  awaits_client_signature?: boolean;
}): 'pages.contracts.next.ours' | 'pages.contracts.next.theirs' | null {
  if (contract.awaits_client_signature) return 'pages.contracts.next.theirs';
  if (contract.status !== 'signed_by_client') return null;
  return contract.signed_by_company_at ? 'pages.contracts.next.theirs' : 'pages.contracts.next.ours';
}
