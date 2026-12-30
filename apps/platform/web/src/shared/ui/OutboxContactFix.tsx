import { Button } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { calcRef } from "../../modules/erp/calc/api";
import { RequestContactPicker } from "../../modules/erp/calc/RequestContact";
import { useGetCalcRequestCard } from "../api/generated/platform-bff";

/**
 * «Чтобы письмо получал и этот человек» (WAY-OUT): контакт заявки меняется здесь же, в окне — после расчёта поля
 * «Контакт заявки» на экранах нет. Кто меняет, решает ERP (`can_change`); остальным назван ответственный заявки.
 * Заявка не загрузилась — так и сказано: о праве в этом случае ничего не известно.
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
  const owner = card.data?.executor?.name;
  return (
    <div className="pf-hint" data-testid="outbox-contact-fix">
      {t("outbox.howToAdd")}
      {requestNumber && card.isError ? (
        <div role="alert">
          {t("outbox.contactLoadFailed", { number: requestNumber })}{" "}
          <Button
            type="link"
            className="pf-focusable pf-send-change-contact__btn"
            loading={card.isFetching}
            onClick={() => void card.refetch()}
          >
            {t("outbox.contactRetry")}
          </Button>
        </div>
      ) : companyId && requestNumber ? (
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
      ) : requestNumber && contact && !contact.can_change ? (
        <>
          {" "}
          {owner
            ? t("outbox.contactByNamed", { number: requestNumber, name: owner })
            : t("outbox.contactByOwner", { number: requestNumber })}
        </>
      ) : null}
    </div>
  );
}
