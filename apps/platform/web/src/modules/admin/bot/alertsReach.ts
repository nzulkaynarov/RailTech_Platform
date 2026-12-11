/**
 * Оповещения о сбоях сервисов: есть ли у формы хоть один включённый путь (по значениям формы, в том числе не сохранённым).
 * Есть ли адресаты на путях — знает только CRM (`alerts` в «Сервисах»); здесь — только «все пути выключены».
 */
export const ALERTS_SETTINGS_ANCHOR = "pf-bot-section-service_alerts";
/** «Уведомления», блок «Оповещения о сбоях сервисов»: страница из `redirects.ts` (`service_alerts`) и якорь заголовка блока. */
export const ALERTS_SETTINGS_PATH = `/admin/notifications#${ALERTS_SETTINGS_ANCHOR}`;

export function hasNoAlertPath(values: Record<string, unknown> | undefined): boolean {
  if (!values) return false;
  const extra = values["extra_emails"];
  return (
    values["telegram_admins"] !== true &&
    (values["telegram_channel"] ?? "never") === "never" &&
    values["email_admins"] !== true &&
    !(Array.isArray(extra) && extra.length > 0)
  );
}
