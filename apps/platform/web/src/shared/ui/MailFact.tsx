import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { canSee } from "../../app/access";
import { useAuth } from "../../app/auth/useAuth";
import { ADMIN_MAIL_PATH } from "../../modules/eds/mail/mailModel";
import { bounceReason } from "../lib/bounceReason";

export type MailFactState = "queued" | "sent" | "failed";

/**
 * Итог письма по факту (ui-standard §14.1): «передано почте» не значит «отправлено». «Отправлено» — только по
 * подтверждению почты, до итога — «в очереди», сбой — «не отправлено» с причиной словами и, если причина в
 * настройках почты, ссылкой туда для того, кому страница открыта. Один помощник на все экраны с письмом.
 */
export function MailFact({
  subject,
  state,
  reason,
}: {
  subject: string;
  state: MailFactState;
  reason?: string | null;
}) {
  const { t } = useTranslation("ui");
  const { me } = useAuth();
  if (state !== "failed") return <>{t(`mailFact.${state}`, { subject })}</>;
  const notConfigured = reason === "smtp_not_configured";
  const words = notConfigured
    ? t("mailFact.reasons.smtp_not_configured")
    : reason
      ? bounceReason(t, reason)
      : t("mailFact.reasons.other");
  return (
    <>
      {t("mailFact.failed", { subject, reason: words })}
      {notConfigured && canSee(me, { resource: "admin.system" }) ? (
        <>
          {" "}
          <Link to={ADMIN_MAIL_PATH}>{t("mailFact.openSettings")}</Link>
        </>
      ) : null}
    </>
  );
}
