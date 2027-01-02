import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { canEdit } from "../../app/access";
import { useAuth } from "../../app/auth/useAuth";
import { holderNames, unnamedOrNobody, useHolders } from "../../features/capabilities/holders";
import { partnerClientPath } from "../../modules/crm/common/params";

/**
 * «Добавить человека» контрагента (WAY-OUT): ссылка открывает его карточку сразу с формой добавления. Кому раздел
 * «Клиенты» это не разрешает (та же проверка, что у самой карточки), вместо ссылки — кто может, только имена.
 */
export function AddPersonLink({
  companyId,
  label,
  testId,
  onClick,
  after,
}: {
  companyId: number | string;
  label: string;
  testId?: string;
  onClick?: () => void;
  /** Как вернуться после добавления — только тому, кому показана ссылка */
  after?: string;
}) {
  const { t } = useTranslation("ui");
  const { t: tc } = useTranslation("capabilities");
  const { me } = useAuth();
  const allowed = canEdit(me, "crm.clients");
  const holders = useHolders("crm.clients", "full", !allowed);
  if (allowed) {
    return (
      <>
        <Link
          className="pf-focusable"
          data-testid={testId}
          to={`${partnerClientPath(companyId)}&add=person`}
          {...(onClick ? { onClick } : {})}
        >
          {label}
        </Link>
        {after ? <span className="pf-hint"> {after}</span> : null}
      </>
    );
  }
  if (!holders.data?.known) return <span>{t("addPerson.someone")}</span>;
  return (
    <span>
      {holders.data.items.length === 0
        ? unnamedOrNobody(tc, holders.data.unnamed_holders)
        : t("addPerson.by", { names: holderNames(tc, holders.data.items) })}
    </span>
  );
}
