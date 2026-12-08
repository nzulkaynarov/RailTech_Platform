import { useContext } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { canEdit } from "../../../app/access";
import { AuthContext } from "../../../app/auth/useAuth";
import type { QuoteChannels } from "../../../shared/api/generated/model";
import { partnerPath } from "../../crm/common/params";

/**
 * «Пригласить в Кабинет» (CLIENT-TRUTH-2): у контакта КП есть e-mail, но в кабинете клиента нет — ссылка в карточку
 * клиента, где живёт приглашение. Только тому, у кого есть право на клиентов; без e-mail сначала «Добавить e-mail».
 */
export function InviteToCabinetLink({ channels }: { channels: QuoteChannels | null }) {
  const { t } = useTranslation("quotes");
  const auth = useContext(AuthContext);
  if (!channels || channels.company_id == null || !auth) return null;
  if (channels.cabinet || channels.reasons.cabinet !== "no_cabinet") return null;
  if (channels.reasons.email === "no_email") return null;
  if (!canEdit(auth.me, "crm.clients")) return null;
  return (
    <Link
      className="pf-dec-add-email pf-focusable"
      to={partnerPath(channels.company_id, channels.contact_id)}
    >
      {t("card.delivery.inviteToCabinet")}
    </Link>
  );
}
