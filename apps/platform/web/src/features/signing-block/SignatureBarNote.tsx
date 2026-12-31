import { Alert, Space } from "antd";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { canEdit } from "../../app/access";
import { useAuth } from "../../app/auth/useAuth";
import type { SignatureBar } from "../../shared/api/generated/model";
import { holderNames } from "../capabilities/holders";

/**
 * SIGN-DEPUTY-3: подписант ставил визу этого документа за замещаемого и подписать его не может. Видно до нажатия: в окне
 * подписи и на карточке проекта — почему, что сделать и кто может.
 */
export function SignatureBarNote({ bar }: { bar: SignatureBar }) {
  const { t } = useTranslation("signing");
  const { t: tc } = useTranslation("capabilities");
  const { me } = useAuth();
  const mine = me.id === String(bar.signer.id);
  const list = (people: SignatureBar["visas_for"]) => ({ names: holderNames(tc, people) });
  const signer = bar.signer.name;
  return (
    <Alert
      type="info"
      showIcon
      data-testid="signature-bar"
      message={t(mine ? "bar.titleMine" : "bar.title", { signer })}
      description={
        <Space direction="vertical" size="small">
          <span>{t(mine ? "bar.whyMine" : "bar.why", { signer, ...list(bar.visas_for) })}</span>
          <span>{t(mine ? "bar.refuseMine" : "bar.refuse", { signer })}</span>
          {bar.own_visa_by.length > 0 ? (
            <span>{t("bar.ownVisa", list(bar.own_visa_by))}</span>
          ) : null}
          {bar.end_replacement_by.length > 0 ? (
            <span>{t("bar.endReplacement", list(bar.end_replacement_by))}</span>
          ) : null}
          {bar.other_signers.length > 0 ? (
            <span>{t("bar.others", list(bar.other_signers))}</span>
          ) : (
            <span>{t("bar.none")}</span>
          )}
          {bar.other_signers.length > 0 ? null : canEdit(me, "eds.signing.manage") ? (
            <span>
              <Link to="/admin/signing">{t("bar.grant")}</Link>
            </span>
          ) : bar.grant_by.length > 0 ? (
            <span>{t("bar.grantBy", list(bar.grant_by))}</span>
          ) : null}
        </Space>
      }
    />
  );
}
