import {
  ClipboardCheck,
  FileSignature,
  FileText,
  ListChecks,
  MessageSquare,
  PackageOpen,
  Receipt,
  Tag,
  Truck,
  type LucideIcon,
} from 'lucide-react';

import type { HomeAction, HomeWork } from '@/api/portal';
import { businessToday, daysBetween } from '@/lib/format';
import { recordPath } from '@/lib/recordLinks';

/** Значок действия на главной. */
export const ACTION_ICONS: Record<HomeAction['kind'], LucideIcon> = {
  quote_accept: FileText,
  contract_accept: FileSignature,
  contract_sign: FileSignature,
  act_accept: ClipboardCheck,
  delivery_accept: Truck,
  invoice_pay: Receipt,
  partner_contract_accept: FileSignature,
  price_request_answer: Tag,
  order_confirm: ListChecks,
  prices_update: PackageOpen,
  products_fix: PackageOpen,
  messages_unread: MessageSquare,
};

/**
 * Адрес, куда ведёт одна кнопка действия: сразу к самому действию, а не к списку раздела (КП — страница решения,
 * договор, счёт и акт — своя строка раздела, запрос цены и заказ партнёра — открытая карточка).
 */
export function actionPath(action: HomeAction): string {
  const id = action.id;
  switch (action.kind) {
    case 'quote_accept':
      return id != null ? `/quotes/${id}` : '/quotes';
    case 'contract_accept':
    case 'contract_sign':
      return id != null ? recordPath('contract', id) : '/contracts';
    case 'act_accept':
      return id != null ? recordPath('act', id) : '/acts';
    case 'invoice_pay':
      return id != null ? recordPath('invoice', id) : '/invoices';
    case 'delivery_accept':
      return `/deliveries?focus=${encodeURIComponent(String(action.id))}`;
    case 'partner_contract_accept':
      return '/company';
    case 'messages_unread':
      return '/messages';
    case 'price_request_answer':
      return id != null ? `/partner/orders?view=rfq&rfqId=${id}` : '/partner/orders?view=rfq';
    case 'order_confirm':
      return id != null ? `/partner/orders?orderId=${id}` : '/partner/orders';
    case 'prices_update':
      return '/my-products';
    case 'products_fix':
      return '/my-products?tab=returned';
  }
}

/** Куда ведёт строка «В работе у нас». */
export function workPath(work: HomeWork): string {
  if (work.kind === 'order') return `/partner/orders?orderId=${work.id}`;
  if (work.kind === 'price_request') return `/partner/orders?view=rfq&rfqId=${work.id}`;
  if (work.kind === 'quote') return `/quotes/${work.id}`;
  if (work.kind === 'contract') return recordPath('contract', work.id);
  if (work.kind === 'invoice') return recordPath('invoice', work.id);
  return `/requests/${work.id}`;
}

/** Сколько дней до срока по календарю Ташкента: меньше нуля — просрочено; `null` — срока нет. */
export function daysLeft(due: string | null | undefined, now: number): number | null {
  if (!due) return null;
  const days = daysBetween(businessToday(now), due.slice(0, 10));
  return Number.isNaN(days) ? null : days;
}
