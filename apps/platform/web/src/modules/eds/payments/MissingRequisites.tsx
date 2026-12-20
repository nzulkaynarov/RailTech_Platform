import { Alert } from "antd";
import { useTranslation } from "react-i18next";

import { canEdit } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { WhoCan } from "../../../features/capabilities/WhoCan";
import { BANK_DETAILS_PATH } from "../../../entities/setup/steps";
import { LinkButton } from "../../../shared/ui/LinkButton";
import type { Requisite } from "./requisites";

/**
 * Что именно не заполнено у компании, чтобы выставить счёт (LIST 8): список пунктов, затем действие. Кто правит раздел
 * «Реквизиты и бланк» (`company.settings`) — получает ссылку туда; остальным сказано, к кому идти, ссылки в закрытый раздел нет.
 */
export function MissingRequisites({ missing }: { missing: readonly Requisite[] }) {
  const { t } = useTranslation("payments");
  const { me } = useAuth();
  const canFix = canEdit(me, "company.settings");
  return (
    <Alert
      type="info"
      showIcon
      role="alert"
      message={t("missingRequisites.title")}
      description={
        <>
          <ul className="pf-hint" style={{ margin: "4px 0", paddingInlineStart: 20 }}>
            {missing.map((code) => (
              <li key={code}>{t(`missingRequisites.${code}`)}</li>
            ))}
          </ul>
          {canFix ? (
            <LinkButton size="small" to={BANK_DETAILS_PATH}>
              {t("missingRequisites.open")}
            </LinkButton>
          ) : (
            <p className="pf-hint">
              {t("missingRequisites.text")} <WhoCan resource="company.settings" />
            </p>
          )}
        </>
      }
    />
  );
}
