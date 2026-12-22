import { Button } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { PaymentCard } from "../../../shared/api/generated/model";
import { ActionRow } from "../../../shared/ui/FormParts";
import { SendInvoiceWindow } from "./SendInvoiceWindow";
import { useSentText } from "./SentState";

/**
 * Выставленный счёт: получил ли его клиент и «Отправить клиенту» / «Отправить повторно» (OUTBOX): письмо, ссылка и PDF
 * уходят только из общего окна «Отправка».
 */
export function SendInvoiceForm({ card }: { card: PaymentCard }) {
  const { t } = useTranslation("payments");
  const sentText = useSentText();
  const [open, setOpen] = useState(false);
  return (
    <>
      {card.status === "cancelled" ? null : (
        <form
          className="pf-dec pf-dec--panel pf-fp-column"
          aria-label={t("send.name")}
          noValidate
          onSubmit={(event) => {
            event.preventDefault();
            setOpen(true);
          }}
        >
          <p className={card.sent_to_client ? "pf-hint" : "pf-dec-warn"} role="status">
            {sentText(card)}
          </p>
          <ActionRow>
            <Button htmlType="submit">
              {t(card.sent_to_client ? "send.resubmit" : "send.submit")}
            </Button>
          </ActionRow>
        </form>
      )}
      {open ? (
        <SendInvoiceWindow
          invoiceId={card.id}
          number={card.number}
          projectRef={card.project_number}
          hasPdf={card.has_pdf}
          invoice={card}
          onClose={() => {
            setOpen(false);
          }}
        />
      ) : null}
    </>
  );
}
