import { useCompanyPartnerApplication, useHome } from '@/api/queries';
import { useUnread } from '@/hooks/useUnread';
import { useHasModule } from '@/session/useMe';

/**
 * Счётчики дел по разделам для бейджей меню. Дела — из того же ответа `GET /home`, что и «Что от вас нужно», поэтому число
 * в меню и число действий на главной не расходятся; чат — `/me.unread`; проект партнёрского договора — заявка компании.
 */
export function useNavBadges(): Record<string, number> {
  const home = useHome().data;
  const unread = useUnread();
  const isPartner = useHasModule('my_products');
  const application = useCompanyPartnerApplication({ enabled: !isPartner });
  const count = (...kinds: string[]) => (home?.actions ?? []).filter((action) => kinds.includes(action.kind)).length;
  return {
    '/quotes': count('quote_accept'),
    '/contracts': count('contract_accept') + count('contract_sign'),
    '/invoices': count('invoice_pay'),
    '/acts': count('act_accept'),
    '/deliveries': count('delivery_accept'),
    '/my-products': count('prices_update', 'products_fix'),
    '/partner/orders': count('price_request_answer', 'order_confirm'),
    '/company': application.data?.has_application && application.data.application?.status === 'contract_sent' ? 1 : 0,
    '/messages': unread,
  };
}
