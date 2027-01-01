import { Alert, Space } from "antd";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { canEdit } from "../../app/access";
import { useAuth } from "../../app/auth/useAuth";
import type { SigningBlock } from "../../shared/api/generated/model";
import { useFormat } from "../../shared/lib/useFormat";
import { holderNames } from "../capabilities/holders";

/**
 * «Подписать может только …» (SIGN-DEPUTY-2, -3): подписант замещён, шаг назначен ему и заместителю не перейдёт. Сам он
 * подписывает как обычно (ему эта заметка не приходит); остальным — что мешает заместителю и кто это исправит.
 */
export function SigningBlockNote({ block }: { block: SigningBlock }) {
  const { t } = useTranslation("signing");
  const { t: tc } = useTranslation("capabilities");
  const { me } = useAuth();
  const format = useFormat();
  const manages = canEdit(me, "eds.signing.manage");
  const values = {
    signer: block.signer.name,
    deputy: block.deputy.name,
    date: format.date(block.until, "date"),
  };
  // Заместитель сам замещён: выданное ему право не поможет
  const rights = block.deputy_away
    ? null
    : block.cause === "no_authority"
      ? { link: "block.grant", by: "block.grantBy" }
      : block.cause === "limit" || block.cause === "currency"
        ? { link: "block.raise", by: "block.raiseBy" }
        : null;
  return (
    <Alert
      type="info"
      showIcon
      data-testid="signing-block"
      message={t("block.title", values)}
      description={
        <Space direction="vertical" size="small">
          <span>{t(`block.why.${block.cause}`, values)}</span>
          {rights === null ? null : manages ? (
            <span>
              <Link to="/admin/signing">{t(rights.link, values)}</Link>
            </span>
          ) : block.grant_by.length > 0 ? (
            <span>{t(rights.by, { names: holderNames(tc, block.grant_by) })}</span>
          ) : null}
          {block.cause === "assigned" ? <span>{t("block.resend", values)}</span> : null}
        </Space>
      }
    />
  );
}
