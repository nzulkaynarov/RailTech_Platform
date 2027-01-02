import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { doersSentence } from "../../../features/capabilities/holders";
import type { PaymentCard } from "../../../shared/api/generated/model";
import { useGetPayment } from "../../../shared/api/generated/platform-bff";
import { useFormat } from "../../../shared/lib/useFormat";
import { DefinitionList } from "../../../shared/ui/DefinitionList";
import { CompanyCell } from "../../../shared/ui/EntityCell";
import { EmptyState } from "../../../shared/ui/EmptyState";
import { QueryState } from "../../../shared/ui/FormParts";
import { MailState } from "../../../shared/ui/MailState";
import { MoneyText } from "../../../shared/ui/MoneyText";
import { DecisionSlot } from "../decision/DecisionSlot";
import { ConfirmForm } from "./ConfirmForm";
import { InvoiceStatus } from "./InvoiceStatus";
import { IssueForm } from "./IssueForm";
import { SendInvoiceForm } from "./SendInvoiceForm";
import { useLetterName, useSentText } from "./SentState";
import { ProofsBlock } from "./ProofsBlock";
import { useStateLabels } from "./labels";
import { invoicePath, isOpen, moneyProps } from "./model";

/** Сведения о счёте без номера и статуса (они в шапке): клиент, проект, оплачено, остаток, даты; `amount` — для списка. */
export function InvoiceFacts({ card, amount = false }: { card: PaymentCard; amount?: boolean }) {
  const { t } = useTranslation("payments");
  const { date } = useFormat();
  return (
    <DefinitionList
      items={[
        {
          label: t("brief.client"),
          value: <CompanyCell name={card.client_name} logoUrl={card.client_logo_url ?? null} />,
        },
        { label: t("brief.project"), value: card.project_number },
        ...(amount
          ? [{ label: t("brief.amount"), value: <MoneyText {...moneyProps(card.amount)} /> }]
          : []),
        { label: t("brief.paid"), value: <MoneyText {...moneyProps(card.paid)} /> },
        {
          label: t("brief.balance"),
          value: <MoneyText strong {...moneyProps(card.balance)} />,
        },
        { label: t("brief.issued"), value: card.issued_at ? date(card.issued_at) : null },
        {
          label: t("brief.due"),
          value: card.due_date ? (
            <>
              {date(card.due_date)}
              {card.days_overdue ? (
                <span className="pf-pay-overdue">
                  {" · "}
                  {t("list.overdueDays", { count: card.days_overdue })}
                </span>
              ) : null}
            </>
          ) : null,
        },
      ]}
    />
  );
}

/** Счёт в боковом окне списка: номер, статус и сведения; на карточке счёта сведения — во вкладке «Сведения». */
export function InvoiceBrief({ card, link = false }: { card: PaymentCard; link?: boolean }) {
  const { t } = useTranslation("payments");
  return (
    <section className="pf-dec-brief" aria-label={card.number}>
      <div className="pf-dec-brief-head">
        <h3 className="pf-fp-title">{card.number}</h3>
        <InvoiceStatus status={card.status} />
      </div>
      <InvoiceFacts card={card} amount />
      {link ? (
        <Link className="pf-focusable pf-dec-open" to={invoicePath(card.id)}>
          {t("panel.open")}
        </Link>
      ) : null}
    </section>
  );
}

function Body({
  card,
  variant,
  brief,
  onDone,
}: {
  card: PaymentCard;
  variant: "panel" | "sheet";
  brief: boolean;
  onDone?: (() => void) | undefined;
}) {
  const { t } = useTranslation("payments");
  const { t: tc } = useTranslation("capabilities");
  const sentText = useSentText();
  const letterName = useLetterName();
  // Окно выставления открыто: форма живёт, даже если счёт тем временем перестал быть черновиком
  const [issuing, setIssuing] = useState(false);
  let action: ReactNode;
  // WAY-TAILS-1: what this viewer may do is the server's answer, the screen keeps no rule of its own
  const issuers = doersSentence(tc, card.who_can.invoice, "payments:panel.issuedBy");
  if (card.can_issue || issuing) {
    // Черновик к выставлению (B-D24-4)
    action = (
      <IssueForm
        card={card}
        variant={variant}
        onOpenChange={setIssuing}
        {...(onDone ? { onDone } : {})}
      />
    );
  } else if (!isOpen(card.status) && !brief && card.status !== "draft") {
    // На карточке закрытый счёт говорит о себе статусом в шапке (ЕД-7)
    action = null;
  } else if (!isOpen(card.status)) {
    const closed =
      card.status === "paid" ? "paid" : card.status === "draft" ? "draft" : "cancelled";
    action = (
      <EmptyState
        level={3}
        compact
        title={t(`panel.closed.${closed}.title`)}
        text={t(`panel.closed.${closed}.text`)}
        {...(closed === "draft" ? { note: <span data-testid="who-can">{issuers}</span> } : {})}
      />
    );
  } else if (card.can_confirm) {
    // Форма начинается заново, когда изменился остаток. Новая платёжка клиента появляется в той же форме: введённое и
    // отказ «по счёту есть платёжка» не теряются.
    action = (
      <ConfirmForm
        key={`${String(card.id)}:${card.balance.amount}`}
        card={card}
        variant={variant}
        {...(onDone ? { onDone } : {})}
      />
    );
  } else {
    action = (
      <EmptyState
        level={3}
        compact
        title={t("panel.readOnly.title")}
        text={t("panel.readOnly.text")}
        note={
          <span data-testid="who-can">
            {doersSentence(tc, card.who_can.pay, "payments:panel.confirmedBy")}
          </span>
        }
      />
    );
  }
  return (
    <div
      className={`pf-dec-panel pf-fp-blocks pf-fp-quiet pf-pay-panel${brief ? "" : " pf-fp-framed"}`}
    >
      {brief ? <InvoiceBrief card={card} link /> : null}
      {/* OUTBOX: выставленный счёт клиенту отправляют (и повторно) только из окна «Отправка» */}
      {card.can_send ? (
        <SendInvoiceForm card={card} />
      ) : card.status !== "draft" && card.status !== "cancelled" ? (
        // one frame: `pf-fp-framed` frames every direct child
        <div>
          {card.mail ? (
            <MailState
              what={letterName(card.mail)}
              state={card.mail.state}
              reason={card.mail.reason}
            />
          ) : (
            <p className="pf-hint" role="status">
              {sentText(card)}
            </p>
          )}
          <p className="pf-hint" data-testid="invoice-send-who">
            {doersSentence(tc, card.who_can.invoice, "payments:send.by")}
          </p>
        </div>
      ) : null}
      {action}
      {/* На карточке счёта платёжки — блок в центре (один список); окно списка своего центра не имеет */}
      {brief ? <ProofsBlock card={card} /> : null}
    </div>
  );
}

/** Содержимое вкладки «Оплата»: счёт, форма «Подтвердить оплату», платёжки клиента (SPEC-v3 §7.3 «Вкладка Оплата»). */
export function PaymentPanel({
  invoiceId,
  brief = false,
  variant = "panel",
  onDone,
}: {
  invoiceId: number;
  brief?: boolean;
  variant?: "panel" | "sheet";
  onDone?: (() => void) | undefined;
}) {
  const query = useGetPayment(invoiceId);
  const labels = useStateLabels();
  return (
    <QueryState query={query} labels={labels} level={3} compact>
      {(card) => <Body key={card.id} card={card} variant={variant} brief={brief} onDone={onDone} />}
    </QueryState>
  );
}

function SheetTitle({ invoiceId }: { invoiceId: number }) {
  const { t } = useTranslation("payments");
  const query = useGetPayment(invoiceId);
  return (
    <>{query.data ? t("panel.sheetTitle", { number: query.data.number }) : t("panel.sheetLabel")}</>
  );
}

/** Где живёт «Оплата»: вкладка бокового окна каркаса, на телефоне — лист на весь экран (`?sheet=payment`). */
export function PaymentSlot({ invoiceId, brief = false }: { invoiceId: number; brief?: boolean }) {
  const { t } = useTranslation("payments");
  return (
    <DecisionSlot
      tab="payment"
      sheet="payment"
      title={<SheetTitle key={invoiceId} invoiceId={invoiceId} />}
      label={t("panel.sheetLabel")}
      closeLabel={t("panel.sheetClose")}
    >
      {(variant, onDone) => (
        <PaymentPanel
          key={invoiceId}
          invoiceId={invoiceId}
          brief={brief}
          variant={variant}
          onDone={onDone}
        />
      )}
    </DecisionSlot>
  );
}
