/**
 * Адреса записей кабинета — один помощник на сторону (ФРОНТ-1.9): договор, счёт и акт открываются в своём разделе со
 * строкой, выделенной по `?focus=<id>` (`ResponsiveList`); экраны и `start_param` Mini App собирают адрес только здесь.
 */
export type RecordKind = 'contract' | 'invoice' | 'act';

const SECTION: Record<RecordKind, string> = { contract: '/contracts', invoice: '/invoices', act: '/acts' };

/** Раздел документа целиком — когда id записи неизвестен (ссылка по токену отдаёт только номер). */
export function recordSection(kind: RecordKind): string {
  return SECTION[kind];
}

/** Запись в своём разделе: строка выделена и прокручена в видимую область. */
export function recordPath(kind: RecordKind, id: number | string): string {
  return `${SECTION[kind]}?focus=${encodeURIComponent(String(id))}`;
}

/** Куда ведёт «Открыть кабинет» со страницы ссылки на документ: раздел его вида; неизвестный вид — главная. */
export function docLinkSection(kind: string): string {
  switch (kind) {
    case 'quote':
      return '/quotes';
    case 'contract':
    case 'invoice':
    case 'act':
      return SECTION[kind];
    case 'price_request':
    case 'supplier_order':
      return '/partner/orders';
    default:
      return '/';
  }
}
