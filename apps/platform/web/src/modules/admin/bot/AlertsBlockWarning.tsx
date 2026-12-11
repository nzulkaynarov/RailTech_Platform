import { useGetIntegrationsOverview } from "../../../shared/api/generated/platform-bff";
import { AlertsUnreachable } from "../../../shared/ui/AlertsUnreachable";
import { hasNoAlertPath } from "./alertsReach";

/**
 * Предупреждение под блоком «Оповещения о сбоях сервисов». Пока в разделе ничего не менялось, к правилу «все пути выключены»
 * добавляется ответ CRM из обзора «Сервисов»: пути включены, но адресатов нет (`no_recipients`). После правки раздела
 * действует только состояние формы, чтобы строка не спорила с несохранёнными изменениями. Нет ответа, ошибка или нет
 * `alerts` — эта часть правила молчит.
 */
export function AlertsBlockWarning({
  live,
  dirty,
}: {
  live: Record<string, unknown> | undefined;
  dirty: boolean;
}) {
  const overview = useGetIntegrationsOverview();
  const alerts = overview.data?.alerts;
  const noRecipients = alerts?.reachable === false && alerts.reason === "no_recipients";
  return hasNoAlertPath(live) || (!dirty && noRecipients) ? <AlertsUnreachable /> : null;
}
