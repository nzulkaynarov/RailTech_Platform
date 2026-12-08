import { useTranslation } from "react-i18next";

import type { LeadCard } from "../../../shared/api/generated/model";
import { LinkButton } from "../../../shared/ui/LinkButton";

import "../../eds/inbox/inbox.css";

/**
 * Вкладка «Похожие»: тот же блок «Похоже на», что на входящем письме (`.pf-sim`, ПОХ-1), — для лида в нём связанные с ним
 * лиды. Пока CRM отдаёт только оригинал, к которому лид закрыт как «Дубль» (`duplicate_of`); подбор кандидатов по контакту —
 * срез ПОХ-6, тогда список сюда придёт готовым. Вкладка есть, только когда есть что показать (`hasSimilar`).
 */
export function LeadSimilar({ card }: { card: LeadCard }) {
  const { t } = useTranslation("leads");
  if (!card.duplicate_of) return <p className="pf-fp-sub">{t("similar.none")}</p>;
  return (
    <div className="pf-fp-block pf-sim">
      <h4>{t("similar.title")}</h4>
      <ul className="pf-sim-list">
        <li className="pf-sim-item">
          <div className="pf-sim-main">
            <div className="pf-sim-head">
              <LinkButton
                type="link"
                size="small"
                style={{ padding: 0 }}
                to={`/crm/leads?lead=${card.duplicate_of}&panel=open&tab=dialog`}
              >
                {card.duplicate_of}
              </LinkButton>
            </div>
            <div className="pf-hint">{t("similar.original")}</div>
          </div>
        </li>
      </ul>
    </div>
  );
}
