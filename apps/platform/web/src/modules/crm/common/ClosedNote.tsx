import { useTranslation } from "react-i18next";

import type { HandedToPartner, LeadPlatformStatus } from "../../../shared/api/generated/model";
import { LinkButton } from "../../../shared/ui/LinkButton";

/**
 * Закрытый лид одной строкой: «Закрыт · Отказ» или «Закрыт · Передан партнёру · <компания>» (компания — ссылка на карточку
 * контрагента, комментарий — подсказкой). Вместо статуса, ведущего и бота в шапке диалога и карточке.
 */
export function ClosedNote({
  status,
  partner,
  linkable = false,
}: {
  status: LeadPlatformStatus;
  partner?: HandedToPartner | null;
  /** Есть право открыть карточку контрагента: компания — ссылка, иначе текст */
  linkable?: boolean;
}) {
  const { t } = useTranslation("leads");
  const outcome = status === "handed_partner" ? "handed_partner" : "lost";
  return (
    <span className="pf-hint" data-testid="lead-closed">
      {t("closed.line", { outcome: t(`closed.${outcome}`) })}
      {partner ? (
        <>
          {" · "}
          {linkable ? (
            <LinkButton
              type="link"
              size="small"
              style={{ padding: 0, height: "auto", whiteSpace: "normal", textAlign: "left" }}
              to={`/crm/clients?partner=${partner.company}&panel=open&tab=card`}
            >
              {partner.name}
            </LinkButton>
          ) : (
            partner.name
          )}
          {partner.comment ? ` · ${partner.comment}` : null}
        </>
      ) : null}
    </span>
  );
}
