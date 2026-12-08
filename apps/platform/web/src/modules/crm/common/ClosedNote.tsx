import { useTranslation } from "react-i18next";

import type { HandedToPartner, LeadPlatformStatus } from "../../../shared/api/generated/model";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { closedOutcome } from "./closedOutcome";

/**
 * Закрытый лид одной строкой: «Закрыт · Отказ» или «Закрыт · Передан партнёру · <компания>» (компания — ссылка на карточку
 * контрагента, комментарий — подсказкой). Вместо статуса, ведущего и бота в шапке диалога и карточке.
 */
export function ClosedNote({
  status,
  partner,
  linkable = false,
  discarded,
  duplicateOf,
  partnerApplication,
  lostReason,
}: {
  status: LeadPlatformStatus;
  /** Причина отказа из списка при закрытии: показывается после «Отказ» */
  lostReason?: string | null;
  /** Отброшен как спам/тест/дубль: итог — по нему, а не «Отказ» */
  discarded?: "spam" | "test" | "duplicate" | null;
  /** Номер оставшегося лида при дубле */
  duplicateOf?: string | null;
  /** Лид передан как партнёр (ЛП-1): итог «Передан как партнёр» */
  partnerApplication?: number | null;
  partner?: HandedToPartner | null;
  /** Есть право открыть карточку контрагента: компания — ссылка, иначе текст */
  linkable?: boolean;
}) {
  const { t } = useTranslation("leads");
  const outcomeText = closedOutcome(t, { status, discarded, partnerApplication });
  return (
    <span className="pf-hint" data-testid="lead-closed">
      {t("closed.line", { outcome: outcomeText })}
      {lostReason && !discarded && partnerApplication == null && status === "lost" ? (
        <>
          {" · "}
          <span data-testid="lead-lost-reason">{lostReason}</span>
        </>
      ) : null}
      {discarded === "duplicate" && duplicateOf ? (
        <>
          {" · "}
          <LinkButton
            type="link"
            size="small"
            style={{ padding: 0, height: "auto" }}
            to={`/crm/leads?lead=${duplicateOf}&panel=open&tab=lead`}
          >
            {duplicateOf}
          </LinkButton>
        </>
      ) : null}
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
