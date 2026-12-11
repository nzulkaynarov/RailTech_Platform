import { Alert } from "antd";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { ALERTS_SETTINGS_PATH } from "../../modules/admin/bot/alertsReach";

import "./ui.css";

/**
 * Одна строка-предупреждение: оповещения о сбоях сервисов сейчас никому не приходят. На странице «Сервисы» — со ссылкой
 * «Настроить» на блок настроек; в самом блоке — без ссылки. Предупреждает, сохранить не мешает.
 */
export function AlertsUnreachable({ withLink = false }: { withLink?: boolean }) {
  const { t } = useTranslation("ui");
  return (
    <Alert
      type="warning"
      showIcon
      className="pf-alerts-unreachable"
      message={t("alertsUnreachable.text")}
      action={
        withLink ? (
          <Link className="pf-focusable" to={ALERTS_SETTINGS_PATH}>
            {t("alertsUnreachable.configure")}
          </Link>
        ) : undefined
      }
    />
  );
}
