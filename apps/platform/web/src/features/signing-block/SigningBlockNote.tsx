import { Alert, Space } from "antd";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { canEdit } from "../../app/access";
import { useAuth } from "../../app/auth/useAuth";
import { useGetEmployee } from "../../shared/api/generated/platform-bff";
import type { SigningBlock } from "../../shared/api/generated/model";
import { useFormat } from "../../shared/lib/useFormat";
import { holderNames } from "../capabilities/holders";

/**
 * «Подписать пока некому» (SIGN-DEPUTY-2): подписант замещён, а подписать вместо него некому. Что именно мешает, кто это
 * исправит и что сделать — с путём туда у того, у кого действие получится, и с именем того, кто может, у остальных. Само
 * правило замещения не меняется.
 */
export function SigningBlockNote({ block }: { block: SigningBlock }) {
  const { t } = useTranslation("signing");
  const { t: tc } = useTranslation("capabilities");
  const { me } = useAuth();
  const format = useFormat();
  const mine = me.id === String(block.signer.id);
  const isDeputy = me.id === String(block.deputy.id);
  const manages = canEdit(me, "eds.signing.manage");
  // Чужое замещение снимает администратор, только если CRM разрешает ему править этого сотрудника (`can_manage`)
  const signerCard = useGetEmployee(String(block.signer.id), {
    query: { enabled: !mine && canEdit(me, "admin"), retry: false },
  });
  const managesSigner = signerCard.data?.can_manage === true;
  const values = {
    signer: block.signer.name,
    deputy: block.deputy.name,
    date: format.date(block.until, "date"),
    limit:
      block.limit_amount && block.limit_currency
        ? format.money(block.limit_amount, { currency: block.limit_currency })
        : "",
  };
  const rights =
    block.cause === "no_authority"
      ? { link: "block.grant", by: "block.grantBy" }
      : block.cause === "limit" || block.cause === "currency"
        ? { link: "block.raise", by: "block.raiseBy" }
        : null;
  const another = block.cause === "deputy_disabled";
  const ownLink = (
    <Link to="/me?part=deputy">{t(another ? "block.changeOwn" : "block.endOwn")}</Link>
  );
  const signerLink = (
    <Link to={`/admin/org/${String(block.signer.id)}`}>
      {t(another ? "block.changeOf" : "block.endOf", values)}
    </Link>
  );
  const either = block.cause === "deputy_absent";
  return (
    <Alert
      type="info"
      showIcon
      data-testid="signing-block"
      message={t("block.title")}
      description={
        <Space direction="vertical" size="small">
          <span>{t(`${mine ? "block.whyMine" : "block.why"}.${block.cause}`, values)}</span>
          {rights === null ? null : manages ? (
            <span>
              <Link to="/admin/signing">{t(rights.link, values)}</Link>
            </span>
          ) : block.grant_by.length > 0 ? (
            <span>{t(rights.by, { names: holderNames(tc, block.grant_by) })}</span>
          ) : null}
          {either ? <span>{t("block.endEither", values)}</span> : null}
          {mine || (either && isDeputy) ? (
            <span>{ownLink}</span>
          ) : managesSigner ? (
            <span>{signerLink}</span>
          ) : either ? null : (
            <span>{t(another ? "block.changeBy" : "block.endBy", values)}</span>
          )}
          {block.cause === "assigned" ? (
            <span>{t(mine ? "block.resendMine" : "block.resend", values)}</span>
          ) : null}
        </Space>
      }
    />
  );
}
