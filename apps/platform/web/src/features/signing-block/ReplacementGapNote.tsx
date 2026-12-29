import { Alert } from "antd";
import type { Dayjs } from "dayjs";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { canEdit } from "../../app/access";
import { useAuth } from "../../app/auth/useAuth";
import { useGetSigningReplacementGap } from "../../shared/api/generated/platform-bff";
import { useFormat } from "../../shared/lib/useFormat";
import { holderNames } from "../capabilities/holders";
import { DEPUTY_ISO } from "../profile/DeputyFields";

/**
 * Предупреждение при сохранении замещения (SIGN-DEPUTY-2): замещаемый подписывает, а у заместителя права подписи нет —
 * на время замещения документы встанут. Не запрет: сохранить можно.
 */
export function ReplacementGapNote({
  holder,
  deputy,
  from,
  to,
}: {
  holder: { id: string; name: string };
  deputy: { id: string; name: string } | undefined;
  /** Период замещения из формы: пока даты не названы, смотрим сегодняшний день */
  from: Dayjs | null;
  to: Dayjs | null;
}) {
  const format = useFormat();
  const { t } = useTranslation("signing");
  const { t: tc } = useTranslation("capabilities");
  const { me } = useAuth();
  const gap = useGetSigningReplacementGap(
    {
      user_id: holder.id,
      deputy_id: deputy?.id ?? "",
      ...(from ? { date_from: from.format(DEPUTY_ISO) } : {}),
      ...(to ? { date_to: to.format(DEPUTY_ISO) } : {}),
    },
    { query: { enabled: deputy !== undefined, retry: false, staleTime: 30_000 } },
  );
  if (deputy === undefined || gap.data?.gap !== true) return null;
  const cause = gap.data.cause ?? "no_authority";
  const { limit_amount: amount, limit_currency: currency } = gap.data;
  const values = {
    holder: holder.name,
    deputy: deputy.name,
    limit: amount && currency ? format.money(amount, { currency }) : "",
  };
  const rights =
    cause === "no_authority"
      ? { link: "block.grant", by: "block.grantBy" }
      : cause === "limit" || cause === "currency"
        ? { link: "block.raise", by: "block.raiseBy" }
        : null;
  return (
    <Alert
      type="info"
      showIcon
      data-testid="replacement-gap"
      message={t(`${me.id === holder.id ? "gap.own" : "gap.other"}.${cause}`, values)}
      description={
        rights === null ? undefined : canEdit(me, "eds.signing.manage") ? (
          <Link to="/admin/signing">{t(rights.link, values)}</Link>
        ) : gap.data.grant_by.length > 0 ? (
          t(rights.by, { names: holderNames(tc, gap.data.grant_by) })
        ) : undefined
      }
    />
  );
}
