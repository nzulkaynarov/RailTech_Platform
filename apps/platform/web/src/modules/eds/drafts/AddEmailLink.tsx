import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import type { QuoteChannels } from "../../../shared/api/generated/model";
import { partnerPath } from "../../crm/common/params";

/** «Добавить e-mail» (КОНТ-1): ведёт в карточку клиента сразу к форме контакта, которому уйдёт КП. */
export function AddEmailLink({ channels }: { channels: QuoteChannels | null }) {
  const { t } = useTranslation("quotes");
  if (!channels || channels.company_id == null) return null;
  return (
    <Link
      className="pf-dec-add-email pf-focusable"
      to={partnerPath(channels.company_id, channels.contact_id)}
    >
      {t("card.delivery.addEmail")}
    </Link>
  );
}
