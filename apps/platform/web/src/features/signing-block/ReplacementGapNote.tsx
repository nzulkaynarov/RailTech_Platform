import { Alert } from "antd";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { canEdit } from "../../app/access";
import { useAuth } from "../../app/auth/useAuth";
import { useGetSigningReplacementGap } from "../../shared/api/generated/platform-bff";
import { holderNames } from "../capabilities/holders";

/**
 * Предупреждение при сохранении замещения (SIGN-DEPUTY-2): замещаемый подписывает, а у заместителя права подписи нет —
 * на время замещения документы встанут. Не запрет: сохранить можно.
 */
export function ReplacementGapNote({
  holder,
  deputy,
}: {
  holder: { id: string; name: string };
  deputy: { id: string; name: string } | undefined;
}) {
  const { t } = useTranslation("signing");
  const { t: tc } = useTranslation("capabilities");
  const { me } = useAuth();
  const gap = useGetSigningReplacementGap(
    { user_id: holder.id, deputy_id: deputy?.id ?? "" },
    { query: { enabled: deputy !== undefined, retry: false, staleTime: 30_000 } },
  );
  if (deputy === undefined || gap.data?.gap !== true) return null;
  const values = { holder: holder.name, deputy: deputy.name };
  return (
    <Alert
      type="info"
      showIcon
      data-testid="replacement-gap"
      message={t(me.id === holder.id ? "gap.own" : "gap.other", values)}
      description={
        canEdit(me, "eds.signing.manage") ? (
          <Link to="/admin/signing">{t("block.grant", values)}</Link>
        ) : gap.data.grant_by.length > 0 ? (
          t("block.grantBy", { names: holderNames(tc, gap.data.grant_by) })
        ) : undefined
      }
    />
  );
}
