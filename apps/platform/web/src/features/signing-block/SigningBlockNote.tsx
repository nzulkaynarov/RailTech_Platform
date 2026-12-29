import { Alert, Space } from "antd";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { canEdit } from "../../app/access";
import { useAuth } from "../../app/auth/useAuth";
import type { SigningBlock } from "../../shared/api/generated/model";
import { useFormat } from "../../shared/lib/useFormat";
import { holderNames, useHolders } from "../capabilities/holders";

/**
 * «Подпись стоит» (SIGN-DEPUTY-2): подписант замещён, а подписать вместо него некому. Почему стоит, кто это исправит и что
 * сделать — с путём туда у того, кто вправе, и с именем того, кто может, у остальных. Само правило замещения не меняется.
 */
export function SigningBlockNote({ block }: { block: SigningBlock }) {
  const { t } = useTranslation("signing");
  const { t: tc } = useTranslation("capabilities");
  const { me } = useAuth();
  const format = useFormat();
  const mine = me.id === String(block.signer.id);
  const manages = canEdit(me, "eds.signing.manage");
  const administers = canEdit(me, "admin");
  // кто ещё может снять замещение: называется только тому, кто сам этого не может
  const admins = useHolders("admin", "full", !mine && !administers);
  const values = {
    signer: block.signer.name,
    deputy: block.deputy.name,
    date: format.date(block.until, "date"),
  };
  const why = block.deputy_authorized
    ? mine
      ? "block.whyMineAssigned"
      : "block.whyAssigned"
    : mine
      ? "block.whyMine"
      : "block.why";
  const enders = [block.signer, ...(admins.data?.items ?? [])].filter(
    (person, i, all) => all.findIndex((other) => other.name === person.name) === i,
  );
  return (
    <Alert
      type="info"
      showIcon
      data-testid="signing-block"
      message={t("block.title")}
      description={
        <Space direction="vertical" size="small">
          <span>{t(why, values)}</span>
          {block.deputy_authorized ? null : manages ? (
            <span>
              <Link to="/admin/signing">{t("block.grant", values)}</Link>
            </span>
          ) : block.grant_by.length > 0 ? (
            <span>{t("block.grantBy", { names: holderNames(tc, block.grant_by) })}</span>
          ) : null}
          <span>
            {mine ? (
              <Link to="/me?part=deputy">{t("block.endOwn")}</Link>
            ) : administers ? (
              <Link to={`/admin/org/${String(block.signer.id)}`}>{t("block.endOf", values)}</Link>
            ) : (
              t("block.endBy", { names: holderNames(tc, enders) })
            )}
          </span>
          {block.deputy_authorized ? <span>{t("block.resend")}</span> : null}
        </Space>
      }
    />
  );
}
