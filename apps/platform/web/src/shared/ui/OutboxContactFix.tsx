import { Button } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { calcRef } from "../../modules/erp/calc/api";
import { RequestContactPicker } from "../../modules/erp/calc/RequestContact";
import { useGetCalcRequestCard } from "../api/generated/platform-bff";

/**
 * «Чтобы письмо получал и этот человек» (WAY-OUT): контакт заявки меняется здесь же, в окне — после расчёта поля
 * «Контакт заявки» на экранах нет. Кто меняет, решает ERP (`can_change`); остальным сказано, у кого это право.
 */
export function OutboxContactFix({
  requestNumber,
  onChanged,
}: {
  requestNumber: string | null | undefined;
  /** The contact is changed: the window must show the new recipients */
  onChanged: () => void;
}) {
  const { t } = useTranslation("ui");
  const id = useId();
  const [picking, setPicking] = useState(false);
  const card = useGetCalcRequestCard(calcRef(requestNumber ?? ""), {
    query: { enabled: Boolean(requestNumber), retry: false },
  });
  const contact = card.data?.contact;
  const companyId = contact?.can_change ? contact.company_id : null;
  return (
    <div className="pf-hint" data-testid="outbox-contact-fix">
      {t("outbox.howToAdd")}
      {companyId && requestNumber ? (
        picking ? (
          <RequestContactPicker
            id={id}
            number={requestNumber}
            companyId={companyId}
            contactId={contact?.is_archived ? "" : (contact?.id ?? "")}
            onChanged={() => {
              setPicking(false);
              onChanged();
            }}
          />
        ) : (
          <div>
            <Button
              type="link"
              className="pf-focusable pf-send-change-contact__btn"
              onClick={() => {
                setPicking(true);
              }}
            >
              {t("outbox.changeContact")}
            </Button>
          </div>
        )
      ) : requestNumber && !card.isPending ? (
        <> {t("outbox.contactByOwner", { number: requestNumber })}</>
      ) : null}
    </div>
  );
}
