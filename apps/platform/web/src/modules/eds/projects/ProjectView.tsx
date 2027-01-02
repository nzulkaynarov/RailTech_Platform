import { Button, Card, Skeleton, Typography, Flex } from "antd";
import { Fragment, type ReactNode, useCallback, useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { TrackNumbers } from "../../../shared/ui/TrackNumbers";
import { useSearchParams } from "react-router";
import type { TFunction } from "i18next";

import { INVOICES_TO_ISSUE_PATH, invoiceCardPath } from "../../objectLinks";
import { canEdit, canSee } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { useDeniedReason } from "../../../features/capabilities/useDeniedReason";
import { SendInvoiceWindow } from "../payments/SendInvoiceWindow";
import { useSentText } from "../payments/SentState";
import { ApiError } from "../../../shared/api/errors";
import type {
  ProjectCancelledDocument,
  ProjectCard,
  ProjectContract,
  ProjectInvoice,
} from "../../../shared/api/generated/model";
import { useGetEdsProject } from "../../../shared/api/generated/platform-bff";
import { leadingStatus } from "../../../shared/lib/statuses";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { useDocumentTitle } from "../../../shared/lib/useDocumentTitle";
import { useCrumbTitle } from "../../../shared/lib/crumbTitle";
import { useFormat } from "../../../shared/lib/useFormat";
import { DefinitionList } from "../../../shared/ui/DefinitionList";
import { DoNotWorkStrip } from "../../../shared/ui/DoNotWorkStrip";
import { DocList, DocRow } from "../../../shared/ui/DocRow";
import { EmptyState } from "../../../shared/ui/EmptyState";
import { QueryState } from "../../../shared/ui/FormParts";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { MailState } from "../../../shared/ui/MailState";
import { PageHeader } from "../../../shared/ui/PageHeader";
import { RequestSteps } from "../../../shared/ui/RequestSteps";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { SignatureBarNote } from "../../../features/signing-block/SignatureBarNote";
import { SigningBlockNote } from "../../../features/signing-block/SigningBlockNote";
import { AwaitingLine } from "./AwaitingLine";
import { SigningButton, signingHintKey } from "./SigningButton";
import { SigningDecision } from "../approvals/SigningDecision";
import { fileUrl, projectRef } from "./api";
import { FileLinks } from "./FileLinks";
import { LineClientActions, LineRecord } from "./ClientRecord";
import { ClientReceives } from "../../../shared/ui/ClientReceives";
import { NextStep } from "./NextStep";
import { MissingItems } from "./SupplyHints";
import { useStateLabels } from "./labels";
import { signingStep, actNotSent, partlyShipped, clientStatusKey } from "./model";
import { doersSentence, holderNames } from "../../../features/capabilities/holders";
import { ActStatusTag, ContractStatusTag, ProjectStatusTag, QuoteAcceptedTag } from "./status";
import { ActIssueButton, ActPanel } from "./ActPanel";
import { claimOpen, mainActionOf, MainActionContext, useIsMain } from "./mainAction";
import { type ActSendMode, ActSendWindow } from "./ActSendWindow";
import { ContractCreateButton, ContractPanel } from "./ContractPanel";
import { ContractSendWindow } from "./ContractSendWindow";
import { DocumentClientLink } from "./DocumentClientLink";
import { InvoiceCancelBlock } from "./InvoiceCancelBlock";
import { InvoiceCreateBlock } from "./InvoiceCreateBlock";
import { ProjectFactsTab, ProjectHistoryTab } from "./Slots";
import { PageFrame } from "../../../shared/ui/PageFrame";

import "../decision/decision.css";
import "./projects.css";

/**
 * Отменённые счета и акты проекта (DOC-CANCEL): документ был, его отменили — номер зачёркнут, слово «Отменён», дата и
 * причина из журнала. Остаётся в проекте, чтобы по карточке было видно историю (у каждой записи есть история).
 */
function CancelledRows({
  items,
  kind,
}: {
  items: readonly ProjectCancelledDocument[];
  kind: "invoice" | "act";
}) {
  const { t } = useTranslation("projects");
  const { date } = useFormat();
  return (
    <>
      {items.map((doc) => (
        <DocRow
          key={`${kind}-${String(doc.id)}`}
          struck
          number={doc.number}
          type={t(kind === "invoice" ? "card.documents.invoiceType" : "card.documents.actType")}
          status={<ProjectStatusTag kind={kind} status="cancelled" />}
          note={[
            doc.cancelled_at ? t("invoice.cancelled.at", { date: date(doc.cancelled_at) }) : null,
            doc.reason.trim() === "" ? t("invoice.cancelled.noReason") : doc.reason,
          ]
            .filter(Boolean)
            .join(" · ")}
        />
      ))}
    </>
  );
}

/** Счёт, окно «Отправка» которого открыто: держится здесь, выше строк, — отменённая строка не уносит окно. */
interface Sending {
  id: number;
  number: string;
  has_pdf: boolean;
}

/** Оговорка к «Отправлен клиенту»: последнее сообщение кому-то из получателей не дошло (OUT-D). */
function Undelivered() {
  const { t } = useTranslation("projects");
  return (
    <Typography.Text type="danger" className="pf-inherit-size">
      {" "}
      {t("card.documents.notDelivered")}
    </Typography.Text>
  );
}

function InvoiceRows({ card, objectId }: { card: ProjectCard; objectId: string }) {
  const [sending, setSending] = useState<Sending | null>(null);
  // Всё о счёте — из нынешней карточки; отменённого среди живых уже нет
  const current = card.invoices.find((invoice) => invoice.id === sending?.id) ?? null;
  return (
    <>
      <InvoiceList card={card} objectId={objectId} onSend={setSending} />
      {sending ? (
        <SendInvoiceWindow
          invoiceId={sending.id}
          number={current?.number ?? sending.number}
          projectRef={objectId}
          hasPdf={current?.has_pdf ?? sending.has_pdf}
          invoice={current}
          onClose={() => {
            setSending(null);
          }}
        />
      ) : null}
    </>
  );
}

function InvoiceList({
  card,
  objectId,
  onSend,
}: {
  card: ProjectCard;
  objectId: string;
  onSend: (invoice: Sending) => void;
}) {
  const { t } = useTranslation("projects");
  const { t: tc } = useTranslation("capabilities");
  const { t: tp } = useTranslation("payments");
  const sentText = useSentText();
  const dueShown = (invoice: ProjectInvoice) =>
    Boolean(invoice.due_date) && invoice.status !== "paid";
  const signingHint = (invoice: ProjectInvoice) => {
    const key = signingHintKey("invoice", invoice.signing_refusal);
    return key ? t(key) : null;
  };
  const notify = useNotify();
  const { me } = useAuth();
  const { date } = useFormat();
  const linkable = canSee(me, { resource: "eds.payments" });
  // Выставлен (не черновик и не отменён): клиенту он уходит только из окна «Отправка»
  const issued = (invoice: ProjectInvoice) =>
    invoice.status !== "to_issue" && invoice.status !== "cancelled";
  // Сообщение о только что выставленном счёте не переживает карточку: его кнопка открывает окно здесь
  const toasts = useRef<string[]>([]);
  useEffect(
    () => () => {
      for (const key of toasts.current) notify.close(key);
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );
  const created = (next: ProjectCard) => {
    const known = new Set(card.invoices.map((invoice) => invoice.id));
    const fresh = next.invoices.find((invoice) => !known.has(invoice.id));
    if (!fresh?.can_send) {
      notify.success(t("invoice.create.done"));
      return;
    }
    const key = `invoice-created-${String(fresh.id)}`;
    toasts.current.push(key);
    notify.push({
      key,
      title: t("invoice.create.done"),
      duration: 0,
      action: {
        label: tp("send.submit"),
        onClick: () => {
          notify.close(key);
          onSend(fresh);
        },
      },
    });
  };
  // Причина отказа по счетам называется один раз под строками, а не у каждой кнопки и пометки
  const projectsDenied = useDeniedReason("eds.projects", "full");
  const paymentsDenied = useDeniedReason("eds.payments", "full");
  const deniedText = paymentsDenied ?? projectsDenied;
  // WAY-TAILS-1: «Отправить» is the server's answer; where an issued invoice has none, say who sends it
  const sendHidden = card.invoices.some((invoice) => issued(invoice) && !invoice.can_send);
  const noteId = useId();
  const isMain = useIsMain();
  // One phrase about who works with invoices, with the names of the card's own answer: the holders of the section are not
  // the server's rule, and two lists next to each other named different people. It stands for «send» and «sign» alike.
  const billers = card.who_can.create_invoice ?? [];
  const noteText =
    paymentsDenied !== null && billers.length > 0
      ? doersSentence(tc, billers, "projects:invoice.billedBy")
      : deniedText;
  const note = noteText === null ? undefined : { id: noteId, text: noteText };
  const action = (invoice: ProjectInvoice) => (
    <InvoiceCancelBlock objectId={objectId} invoice={invoice}>
      {invoice.can_send && !(invoice.mail?.state === "failed" && invoice.status !== "paid") ? (
        <Button
          size="small"
          type={
            isMain(`invoice:${String(invoice.id)}`) && !invoice.sent_to_client
              ? "primary"
              : "default"
          }
          aria-label={t(invoice.sent_to_client ? "invoice.resendLabel" : "invoice.sendLabel", {
            number: invoice.number,
          })}
          onClick={() => {
            onSend(invoice);
          }}
        >
          {tp(invoice.sent_to_client ? "send.resubmit" : "send.submit")}
        </Button>
      ) : null}
      {invoice.has_pdf ? (
        <FileLinks
          items={[
            {
              url: fileUrl(objectId, "invoice", invoice.id, "pdf"),
              label: t("card.documents.file"),
              name: `${invoice.number}.pdf`,
            },
          ]}
        />
      ) : null}
      {linkable ? (
        <LinkButton size="small" to={invoiceCardPath(invoice.id)}>
          {t(
            invoice.status === "to_issue" ? "card.documents.openDraft" : "card.documents.payments",
          )}
        </LinkButton>
      ) : null}
      {/* Which invoice «На подпись» accepts is the server's rule; the reason instead of the button is in the row's note */}
      {invoice.can_request_signing === false ? null : (
        <SigningButton objectId={objectId} kind="invoice" documentId={invoice.id} note={note} />
      )}
    </InvoiceCancelBlock>
  );
  // Сумма КП подставляется, только пока живых счетов нет: при счёте на предоплату полная сумма дала бы двойной счёт, а
  // остаток без НДС здесь точно не посчитать — поле остаётся пустым (QUOTE-V2-CLIENT)
  const suggested = card.invoices.some((invoice) => invoice.status !== "cancelled")
    ? undefined
    : card.quote?.total_excl_vat?.amount;
  const create = card.can_create_invoice ? (
    // key: после отмены единственного счёта форма начинается заново — уже с суммой КП
    <InvoiceCreateBlock
      key={suggested ?? ""}
      objectId={objectId}
      suggestedAmount={suggested}
      // черновик уже есть: второй счёт — тихой ссылкой, чтобы не завести дубль вместо выставления
      hasDraft={card.invoices.some((invoice) => invoice.status === "to_issue")}
      onCreated={created}
    />
  ) : null;
  if (card.invoices.length === 0) {
    return (
      <>
        <CancelledRows items={card.cancelled_invoices} kind="invoice" />
        <DocRow
          number="—"
          type={t("card.documents.invoice")}
          status={
            <span className="pf-hint">
              {t(
                card.contract?.status === "signed"
                  ? "card.documents.invoiceMissingSigned"
                  : "card.documents.invoiceMissing",
              )}
            </span>
          }
          action={
            card.contract?.status === "signed" && linkable && card.can_create_invoice ? (
              <LinkButton size="small" to={INVOICES_TO_ISSUE_PATH}>
                {t("card.documents.issueInvoice")}
              </LinkButton>
            ) : undefined
          }
        />
        {card.contract?.status === "signed" && !card.can_create_invoice ? (
          <li className="pf-doc pf-doc--note">
            <p className="pf-hint" data-testid="invoice-issue-who">
              {doersSentence(
                tc,
                card.who_can.create_invoice ?? [],
                "projects:card.execution.wait.invoicedBy",
              )}
            </p>
          </li>
        ) : null}
        {create}
      </>
    );
  }
  return (
    <>
      <CancelledRows items={card.cancelled_invoices} kind="invoice" />
      {card.invoices.map((invoice) => (
        <Fragment key={invoice.id}>
          <DocRow
            number={invoice.number}
            type={t("card.documents.invoiceType")}
            status={<ProjectStatusTag kind="invoice" status={invoice.status} />}
            note={
              <>
                {dueShown(invoice)
                  ? t("card.documents.invoiceDue", { date: date(invoice.due_date) })
                  : null}
                {signingHint(invoice) ? (
                  <span>
                    {dueShown(invoice) ? " · " : null}
                    {signingHint(invoice)}
                  </span>
                ) : null}
                {issued(invoice) && !invoice.mail ? (
                  <span role="status">
                    {dueShown(invoice) || signingHint(invoice) ? " · " : null}
                    {sentText(invoice)}
                    {invoice.not_delivered ? <Undelivered /> : null}
                  </span>
                ) : null}
                {/* письмо принято или в очереди, а ссылка боту не дошла — прежняя отметка остаётся */}
                {invoice.mail && invoice.mail.state !== "failed" && invoice.not_delivered ? (
                  <Undelivered />
                ) : null}
              </>
            }
            action={action(invoice)}
          />
          {issued(invoice) && invoice.mail ? (
            <li className="pf-doc pf-doc--note">
              <MailState
                what={
                  invoice.mail.queued_on
                    ? t("card.documents.invoiceLetterOn", { date: date(invoice.mail.queued_on) })
                    : t("card.documents.invoiceLetter")
                }
                state={invoice.mail.state}
                reason={invoice.mail.reason}
                onResend={
                  invoice.can_send && invoice.mail.state === "failed" && invoice.status !== "paid"
                    ? () => {
                        onSend(invoice);
                      }
                    : undefined
                }
              />
            </li>
          ) : null}
          <DocumentClientLink
            key={`invoice:${String(invoice.id)}`}
            objectId={objectId}
            kind="invoice"
            documentId={invoice.id}
            number={invoice.number}
            resendInRow={Boolean(invoice.can_send)}
          />
        </Fragment>
      ))}
      {sendHidden && paymentsDenied === null ? (
        <li className="pf-doc pf-doc--note">
          <p className="pf-hint" data-testid="invoice-send-who">
            {doersSentence(tc, card.who_can.create_invoice ?? [], "projects:invoice.sentBy")}
          </p>
        </li>
      ) : null}
      {note ? (
        <li className="pf-doc pf-doc--note">
          <p className="pf-hint" id={note.id} data-testid="signing-why">
            {note.text}
          </p>
        </li>
      ) : null}
      {create}
      {linkable ? null : (
        <li className="pf-doc pf-doc--note">
          <p className="pf-hint">{t("card.documents.invoiceHint")}</p>
        </li>
      )}
    </>
  );
}

function Documents({ card, objectId }: { card: ProjectCard; objectId: string }) {
  const { t } = useTranslation("projects");
  const { t: tc } = useTranslation("capabilities");
  const { me } = useAuth();
  const { date } = useFormat();
  const quote = card.quote;
  const contract = card.contract;
  const act = card.act;
  const canOpenQuote = quote !== null && canSee(me, { resource: "eds.drafts" });
  const canCreate = card.can_create_contract;
  const canIssueAct = act === null && card.act_blocker === null;
  // OUTBOX: окно договора держится здесь — отменённый договор не уносит его вместе со строкой
  const [sending, setSending] = useState<ProjectContract | null>(null);
  const [actSending, setActSending] = useState<ActSendMode | null>(null);
  const { t: tp } = useTranslation("payments");
  const isMain = useIsMain();
  // Поиск ведёт к договору или акту его строкой в проекте: `?focus=contract:<id>|act:<id>`. Строка текущего договора/акта
  // выделяется только при совпадении id: у сделки их несколько, старый не должен подсветить текущий.
  const focus = useSearchParams()[0].get("focus");

  return (
    <DocList title={t("card.documents.title")}>
      {sending ? (
        <ContractSendWindow
          objectId={objectId}
          opened={sending}
          current={contract}
          onClose={() => {
            setSending(null);
          }}
        />
      ) : null}
      {actSending ? (
        <ActSendWindow
          objectId={objectId}
          mode={actSending}
          act={act}
          onClose={() => {
            setActSending(null);
          }}
        />
      ) : null}
      {quote ? (
        <DocRow
          number={quote.number || "—"}
          type={t("card.documents.quoteType", { version: quote.version })}
          status={<QuoteAcceptedTag />}
          note={
            quote.outgoing_number
              ? `${quote.outgoing_number}${quote.valid_until ? ` · ${date(quote.valid_until)}` : ""}`
              : undefined
          }
          action={
            canOpenQuote && quote.number ? (
              <LinkButton
                size="small"
                to={`/eds/drafts/${encodeURIComponent(quote.number)}`}
                aria-label={t("card.documents.openQuoteLabel", { number: quote.number })}
              >
                {t("card.documents.openQuote")}
              </LinkButton>
            ) : null
          }
        />
      ) : null}

      {contract ? (
        <>
          <DocRow
            number={contract.number}
            type={t("card.documents.contractType")}
            status={<ContractStatusTag contract={contract} />}
            focused={focus === `contract:${String(contract.id)}`}
            note={contract.not_delivered ? <Undelivered /> : undefined}
            action={
              contract.can_resend ? (
                <Button
                  size="small"
                  aria-label={t("contract.resendLabel", { number: contract.number })}
                  onClick={() => {
                    setSending(contract);
                  }}
                >
                  {tp("send.resubmit")}
                </Button>
              ) : null
            }
          />
          <li className="pf-doc pf-doc--detail">
            <ContractPanel
              key={contract.id}
              card={card}
              objectId={objectId}
              onSend={() => {
                setSending(contract);
              }}
            />
          </li>
          <DocumentClientLink
            key={`contract:${String(contract.id)}`}
            objectId={objectId}
            kind="contract"
            documentId={contract.id}
            number={contract.number}
            resendInRow={Boolean(contract.can_resend)}
          />
        </>
      ) : (
        <DocRow
          number="—"
          type={t("card.documents.contract")}
          status={<span className="pf-hint">{t("card.documents.contractMissing")}</span>}
          action={canCreate ? <ContractCreateButton objectId={objectId} /> : null}
        />
      )}

      <InvoiceRows card={card} objectId={objectId} />

      <CancelledRows items={card.cancelled_acts} kind="act" />
      {act ? (
        <>
          <DocRow
            number={act.number}
            type={t("card.documents.actType")}
            status={<ActStatusTag act={act} />}
            focused={focus === `act:${String(act.id)}`}
            note={
              act.status === "issued" && act.sent_to_client && !act.mail ? (
                <span role="status">
                  {act.sent_to_client_on
                    ? t("act.send.sentOn", { date: date(act.sent_to_client_on) })
                    : t("act.send.sent")}
                  {act.not_delivered ? <Undelivered /> : null}
                </span>
              ) : act.status === "issued" && act.not_delivered && act.mail?.state !== "failed" ? (
                <Undelivered />
              ) : undefined
            }
            action={
              act.can_send && act.mail?.state !== "failed" ? (
                <Button
                  size="small"
                  type={isMain("act") && !act.sent_to_client ? "primary" : "default"}
                  aria-label={t(
                    act.sent_to_client ? "act.send.resendLabel" : "act.send.sendLabel",
                    {
                      number: act.number,
                    },
                  )}
                  onClick={() => {
                    setActSending("send");
                  }}
                >
                  {tp(act.sent_to_client ? "send.resubmit" : "send.submit")}
                </Button>
              ) : null
            }
          />
          {act.status === "issued" && act.mail ? (
            <li className="pf-doc pf-doc--note">
              <MailState
                what={
                  act.mail.queued_on
                    ? t("card.documents.actLetterOn", { date: date(act.mail.queued_on) })
                    : t("card.documents.actLetter")
                }
                state={act.mail.state}
                reason={act.mail.reason}
                onResend={
                  act.can_send && act.mail.state === "failed"
                    ? () => {
                        setActSending("send");
                      }
                    : undefined
                }
              />
            </li>
          ) : null}
          {act.status === "issued" &&
          !act.can_send &&
          (!act.sent_to_client || act.not_delivered) ? (
            <li className="pf-doc pf-doc--note">
              <p className="pf-hint" data-testid="act-send-who">
                {doersSentence(tc, card.who_can.issue_act, "projects:act.send.sentBy")}
              </p>
            </li>
          ) : null}
          <li className="pf-doc pf-doc--detail">
            <ActPanel
              key={act.id}
              card={card}
              objectId={objectId}
              onReissue={() => {
                setActSending("reissue");
              }}
            />
          </li>
          <DocumentClientLink
            key={`act:${String(act.id)}`}
            objectId={objectId}
            kind="act"
            documentId={act.id}
            number={act.number}
            resendInRow={act.can_send}
          />
        </>
      ) : (
        <DocRow
          number="—"
          type={t("card.documents.act")}
          status={
            <span className="pf-hint">
              {actHint(card.act_blocker, t, contract !== null, card.who_can.issue_act, tc)}
            </span>
          }
          action={
            canIssueAct ? (
              <ActIssueButton
                onOpen={() => {
                  setActSending("issue");
                }}
              />
            ) : null
          }
        />
      )}
    </DocList>
  );
}

/** Статус строки «Акт» из факта `act_blocker` (почему акт нельзя выпустить), а не общая фраза. */
function actHint(
  blocker: ProjectCard["act_blocker"],
  t: TFunction<"projects">,
  hasContract: boolean,
  actHolders: readonly { name: string }[],
  tc: TFunction,
): ReactNode {
  switch (blocker) {
    case "no_invoice":
      // До договора счёта не будет и просить его выставить нельзя (ui-standard §14.2)
      return hasContract ? t("act.none.noInvoice") : t("card.documents.actMissing");
    case "forbidden":
      // КОНТРАКТ-РОЛИ: «Недостаточно прав» без адреса — тупик; называем, кто выпускает акт
      return actHolders.length === 0
        ? t("act.none.forbidden")
        : t("act.none.forbiddenBy", { names: holderNames(tc, actHolders) });
    case "not_delivered":
      return t("card.documents.actAfterDelivery");
    case null:
      return t("act.none.ready");
    default:
      return t("card.documents.actMissing");
  }
}

function Execution({ card, objectId }: { card: ProjectCard; objectId: string }) {
  const { t } = useTranslation("projects");
  const { date, qty } = useFormat();
  const f = card.fulfillment;
  const acceptable = card.delivery_lines.filter((line) => line.actions.includes("accept")).length;
  const claims = card.delivery_lines.filter((line) => line.actions.includes("settle"));
  const claimed = claims.length;
  // `NextStep` shows the single claim's button only while the delivery is being closed
  const claimLead = claimed === 1 && card.delivery_closing != null ? undefined : claims[0]?.line_no;
  return (
    <Card size="small" title={<h2 className="pf-dec-title">{t("card.execution.title")}</h2>}>
      <Flex vertical gap="middle">
        <NextStep card={card} objectId={objectId} />
        <div className="pf-proj-exec">
          <section aria-label={t("card.execution.shipment")}>
            <h3 className="pf-dec-subhead">{t("card.execution.shipment")}</h3>
            {f ? (
              <DefinitionList
                items={[
                  {
                    label: t("card.execution.status"),
                    value: partlyShipped(card)
                      ? t("card.execution.partlyShipped")
                      : f.status === null
                        ? f.status_name
                        : f.status === "DELIVERED"
                          ? // «Доставлено» уже есть подписью даты этой же карточки
                            t("card.execution.delivered")
                          : t(`card.execution.fulfillmentStatus.${f.status}`, {
                              defaultValue: f.status_name ?? f.status,
                            }),
                  },
                  {
                    label: t("card.execution.expected"),
                    value: f.expected_delivery_date ? date(f.expected_delivery_date) : null,
                  },
                  {
                    label: t("card.execution.shipped"),
                    value: f.shipped_at ? date(f.shipped_at) : null,
                  },
                  {
                    label: t("card.execution.delivered"),
                    value: f.delivered_at ? date(f.delivered_at) : null,
                  },
                  {
                    label: t("card.execution.accepted"),
                    value: f.accepted_at ? date(f.accepted_at) : null,
                  },
                  { label: t("card.execution.carrier"), value: f.carrier },
                  // SHIP-NEXT-1: трек-номера всех отгрузок, а не только последней
                  {
                    label: t("card.execution.tracking"),
                    value:
                      f.tracking_number || (card.shipment_trackings ?? []).length > 0 ? (
                        <TrackNumbers
                          values={[...(card.shipment_trackings ?? []), f.tracking_number]}
                        />
                      ) : null,
                  },
                  {
                    label: t("card.execution.proof"),
                    value: f.proof_url ? (
                      <a className="pf-focusable" href={f.proof_url} download>
                        {f.proof_name ?? t("card.execution.proofFile")}
                      </a>
                    ) : null,
                  },
                ]}
              />
            ) : (
              <p className="pf-hint">{t("card.execution.none")}</p>
            )}
            {f ? (
              <ClientReceives ifChanged info={card.client_receives.change_delivery_term} />
            ) : null}
            <MissingItems card={card} />
          </section>
          <section aria-label={t("card.execution.lines")}>
            <h3 className="pf-dec-subhead">{t("card.execution.lines")}</h3>
            {card.delivery_lines.length === 0 ? (
              <p className="pf-hint">{t("card.execution.linesNone")}</p>
            ) : (
              <ul className="pf-proj-lines">
                {card.delivery_lines.map((line) => (
                  <li key={line.line_no}>
                    <span>
                      {line.title}
                      {line.quantity !== null ? ` · ${qty(line.quantity)} ${line.unit}` : ""}
                    </span>
                    <span className="pf-hint">
                      {t(`card.execution.lineStatus.${line.status}`, { defaultValue: line.status })}
                      {line.eta ? ` · ${t("card.execution.line.eta")} ${date(line.eta)}` : ""}
                    </span>
                    {line.shipped_quantity != null && line.quantity !== null ? (
                      <span className="pf-hint">
                        {t("card.execution.line.shipped", {
                          shipped: qty(line.shipped_quantity),
                          total: qty(line.quantity),
                          unit: line.unit,
                        })}
                      </span>
                    ) : null}
                    <LineRecord line={line} />
                    <LineClientActions
                      objectId={objectId}
                      line={line}
                      acceptAbove={acceptable === 1}
                      settleAbove={claimed === 1 && card.delivery_closing === "claim"}
                      settleMain={line.line_no === claimLead}
                    />
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      </Flex>
    </Card>
  );
}

function Content({ card, objectId }: { card: ProjectCard; objectId: string }) {
  const { t } = useTranslation("projects");
  const { me } = useAuth();
  // Действия по договору и акту — директор и бухгалтер (`eds.projects` полный); что именно сейчас можно, решает ERP.
  const writer = canEdit(me, "eds.projects");
  const problems = card.problems;
  // ДОГОВОР-ПОДПИСЬ: пока проект договора не ушёл клиенту, шапка называет шаг пути подписи (тот же `signing_state`, что строка
  // договора и слово в карточке), а не «Готовим договор»; для клиента слово остаётся прежним (его считает ERP).
  const signingStepNow =
    card.client_status === "contract_preparing" &&
    card.contract &&
    !card.contract.sent_to_client &&
    card.contract.status === "project"
      ? signingStep(card.contract.signing_state)
      : null;
  const headerWord = (): string => {
    if (actNotSent(card.act)) return t("act.notSentStatus");
    return signingStepNow === null
      ? t(`clientStatus.${clientStatusKey(card.client_status, card.contract)}`)
      : t(`signingStatus.${signingStepNow}`);
  };
  // КОНТРАКТ-РОЛИ: что сделка ждёт по договору и от кого — одна строка рядом с правилом «Выполнено»
  const awaiting = card.awaiting;
  // SIGN-NEXT-1: вправе ли этот сотрудник подписать или завизировать сейчас — решает сервер (маршрут EDS)
  const myStep = awaiting?.signing_approval_id ?? null;
  const [signingId, setSigningId] = useState<string | null>(null);
  const closeSigning = useCallback(() => {
    setSigningId(null);
  }, []);
  // CONTRACT-ROLE (F2): «Ждём» с именами и указанием — тому, кто может действовать; без права «Проекты · Работать» строки нет
  // (у закрытой кнопки причину и имена называет её собственная строка).
  // SIGN-DEPUTY-2, -3: a signature the viewer cannot give is only opened (to read why, or to refuse), never promised
  const stalled =
    Boolean(awaiting?.block ?? awaiting?.signature_bar) && awaiting?.signing_step === "sign";
  const myAction =
    myStep === null ? undefined : (
      <Button
        type={stalled ? "default" : "primary"}
        onClick={() => {
          setSigningId(myStep);
        }}
      >
        {t(
          stalled
            ? "card.awaiting.open"
            : awaiting?.signing_step === "visa"
              ? "card.awaiting.visa"
              : "card.awaiting.sign",
        )}
      </Button>
    );
  // SIGN-NEXT-1: строка говорит о клиенте, а маршрут подписи ещё открыт — чью подпись ждут, видят все, рядом с кнопкой
  const signers = awaiting?.signing_who?.map((person) => person.name) ?? [];
  // SIGN-DEPUTY-1: whoever puts the visa for an absent one is named on the line about the route
  const deputies = awaiting?.deputies ?? [];
  const signersLine =
    signers.length === 0 ? null : (
      <AwaitingLine
        what={t("card.awaiting.step.visas")}
        names={signers}
        signing={awaiting?.signing_step === "sign"}
        deputies={deputies}
        action={myAction}
        testId="project-signers"
      />
    );
  // SIGN-NEXT-2: whose visa or signature is awaited is said to everyone who sees the card, not only to who can act
  const onSigningPath =
    awaiting !== null && ["visas", "sign", "sign_ours"].includes(awaiting.waits_for);
  const awaitingLine =
    awaiting === null || (!writer && myStep === null && !onSigningPath) ? null : (
      <AwaitingLine
        what={t(`card.awaiting.step.${awaiting.waits_for}`)}
        names={awaiting.who.map((person) => person.name)}
        signing={awaiting.waits_for === "sign" || awaiting.waits_for === "sign_ours"}
        deputies={signersLine === null ? deputies : []}
        action={signersLine === null ? myAction : undefined}
      />
    );
  const note: ReactNode =
    card.step === "DONE" ? (
      // WAY-OUT: a completed project with an open claim says so — the claim still waits below
      <p className="pf-proj-done">{t(claimOpen(card) ? "card.doneClaimNote" : "card.doneNote")}</p>
    ) : (
      <p className="pf-hint">{t("card.doneRule")}</p>
    );
  return (
    <MainActionContext.Provider value={mainActionOf(card, myAction !== undefined && !stalled)}>
      <PageFrame layout="object">
        <div className="pf-dec-page pf-overlay-aware">
          <PageHeader
            title={t("card.title", { number: card.number })}
            subtitle={card.title}
            extra={
              <div className="pf-dec-row">
                {problems.length > 0 ? (
                  // Один статус в шапке (СЦ-8): проблема важнее слова для клиента; где проект по пути — показывает шкала.
                  <StatusTag
                    kind="projectProblem"
                    status={leadingStatus("projectProblem", problems) ?? "no_contract"}
                  >
                    {problems.map((p) => t(`problem.${p}`)).join(" · ")}
                  </StatusTag>
                ) : (
                  <StatusTag kind="stage" status={card.step}>
                    {headerWord()}
                  </StatusTag>
                )}
                {writer ? null : <StatusTag tone="default">{t("card.readOnly")}</StatusTag>}
              </div>
            }
          />
          <DoNotWorkStrip mark={card.do_not_work} />
          <section className="pf-card pf-dec-steps" aria-label={t("card.steps")}>
            <RequestSteps stage={card.step} number={card.request_number} />
          </section>
          {awaitingLine}
          {signersLine}
          {awaiting?.block ? (
            <SigningBlockNote key={awaiting.block.signer.id} block={awaiting.block} />
          ) : null}
          {awaiting?.signature_bar ? <SignatureBarNote bar={awaiting.signature_bar} /> : null}
          {card.signer_bar && !awaiting?.signature_bar ? (
            <SignatureBarNote bar={card.signer_bar} />
          ) : null}
          {(card.deputy_visas ?? []).map((put) => (
            <p
              key={put.visa}
              className="pf-dec-note pf-proj-awaiting"
              data-testid="project-deputy-visa"
            >
              {t(`card.deputyVisa.${put.visa}`, {
                by: put.by.name,
                holder: put.on_behalf_of.name,
              })}
            </p>
          ))}
          {note}
          <Documents card={card} objectId={objectId} />
          <Execution card={card} objectId={objectId} />
          <ProjectFactsTab card={card} />
          <ProjectHistoryTab card={card} />
          <SigningDecision id={signingId} onClose={closeSigning} onCard />
        </div>
      </PageFrame>
    </MainActionContext.Provider>
  );
}

const PDF_POLL_MS = 2000;
const PDF_POLL_MAX = 15;

/** Счёт выставлен, а PDF ещё рисуется (ERP делает это после ответа): карточку надо перечитать. */
function waitsForInvoicePdf(card: ProjectCard | undefined): boolean {
  return (card?.invoices ?? []).some(
    (invoice) =>
      !invoice.has_pdf && invoice.status !== "to_issue" && invoice.status !== "cancelled",
  );
}

/** Карточка проекта (SPEC-v3 §7.3 «Все проекты»): шкала, документы КП · Договор · Счёт · Акт с историей и действиями, исполнение, журнал. */
export function ProjectView({ objectId }: { objectId: string }) {
  const { t } = useTranslation("projects");
  const polls = useRef(0);
  const query = useGetEdsProject(projectRef(objectId), {
    query: {
      // Кнопка «PDF» появляется сама, когда ERP дорисует файл; не дольше ~30 с.
      refetchInterval: (q) => {
        if (!waitsForInvoicePdf(q.state.data)) {
          polls.current = 0;
          return false;
        }
        polls.current += 1;
        return polls.current <= PDF_POLL_MAX ? PDF_POLL_MS : false;
      },
    },
  });
  const labels = useStateLabels();
  useDocumentTitle(t("card.title", { number: query.data?.number ?? objectId }));
  useCrumbTitle(query.data?.number);

  const error = query.error;
  if (error instanceof ApiError && error.status === 404) {
    return (
      <EmptyState
        title={t("state.notFound.title")}
        text={t("state.notFound.text")}
        action={<LinkButton to="/eds/projects">{t("state.notFound.action")}</LinkButton>}
      />
    );
  }
  if (query.isPending) {
    return (
      <div className="pf-dec-page">
        <Skeleton active paragraph={{ rows: 6 }} />
      </div>
    );
  }
  return (
    <QueryState query={query} labels={labels}>
      {/* key: другой проект — другие формы, введённое и открытое на прежнем не переносятся */}
      {(card) => <Content key={card.number} card={card} objectId={objectId} />}
    </QueryState>
  );
}
