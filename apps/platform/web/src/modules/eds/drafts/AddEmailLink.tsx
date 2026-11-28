import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import type { QuoteChannels } from "../../../shared/api/generated/model";

/** «Добавить e-mail» (КОНТ-1): ведёт в карточку клиента сразу к форме контакта, которому уйдёт КП. */
export function AddEmailLink({ channels }: { channels: QuoteChannels | null }) {
  const { t } = useTranslation("quotes");
  if (!channels || channels.company_id == null) return null;
  const contact = channels.contact_id != null ? `&contact=${String(channels.contact_id)}` : "";
  return (
    <Link
      className="pf-dec-add-email pf-focusable"
      to={`/crm/clients?partner=${String(channels.company_id)}${contact}`}
    >
      {t("card.delivery.addEmail")}
    </Link>
  );
}
