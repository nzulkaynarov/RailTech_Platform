import { Button } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { PaymentCard } from "../../../shared/api/generated/model";
import { ActionRow } from "../../../shared/ui/FormParts";
import { MailState } from "../../../shared/ui/MailState";
import { SendInvoiceWindow } from "./SendInvoiceWindow";
import { useLetterName, useSentText } from "./SentState";

/**
 * Выставленный счёт: получил ли его клиент и «Отправить клиенту» / «Отправить повторно» (OUTBOX): письмо, ссылка и PDF
 * уходят только из общего окна «Отправка».
 */
export function SendInvoiceForm({ card }: { card: PaymentCard }) {
  const { t } = useTranslation("payments");
  const sentText = useSentText();
  const letterName = useLetterName();
  const [open, setOpen] = useState(false);
  // SEND-TRUE-2: «Не дошло» несёт «Отправить ещё раз» — то же окно «Отправка»; второй кнопки рядом нет
  // оплаченный счёт повторно слать не зовём: и уведомление о нём закрывается само
  const refused = card.mail?.state === "failed" && card.status !== "paid";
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
          {card.mail ? (
            <MailState
              what={letterName(card.mail)}
              state={card.mail.state}
              reason={card.mail.reason}
              onResend={
                refused
                  ? () => {
                      setOpen(true);
                    }
                  : undefined
              }
            />
          ) : (
            <p className={card.sent_to_client ? "pf-hint" : "pf-dec-warn"} role="status">
              {sentText(card)}
            </p>
          )}
          {refused ? null : (
            <ActionRow>
              <Button htmlType="submit">
                {t(card.sent_to_client ? "send.resubmit" : "send.submit")}
              </Button>
            </ActionRow>
          )}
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
