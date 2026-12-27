import { Tag } from "antd";
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";

import { canEdit, canSee } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { RefButton } from "../../../features/capabilities/RefLink";
import type { ClientInvitation, LeadCard, LeadNotice } from "../../../shared/api/generated/model";
import { useFormat } from "../../../shared/lib/useFormat";
import { DefinitionList } from "../../../shared/ui/DefinitionList";
import { DoNotWorkStrip } from "../../../shared/ui/DoNotWorkStrip";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { LongText } from "../../../shared/ui/LongText";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { TestTag } from "../../../shared/ui/TestTag";
import { calcPath } from "../../erp/calc/api";
import { canOpenClient } from "../common/access";
import { ClosedNote } from "../common/ClosedNote";
import { isClosedLead, leadActionRules } from "../common/leadActions";
import { useLostReasonText } from "../common/lostReason";
import { clientPath } from "../common/params";
import { channelLabel, factRows } from "../messages/labels";
import { ContactsBlock } from "./ContactsBlock";
import { LetterRef } from "./LetterRef";
import { replyDivergence } from "./replyChannel";

import "../crm.css";

type Format = ReturnType<typeof useFormat>;

/** «Откуда» одной строкой: канал словами, форма, страница, кампания (LID-5); без фактов — только канал. */
function originText(t: TFunction, card: LeadCard): string {
  const parts = [channelLabel(t, card.channel)];
  const origin = card.origin;
  if (origin) {
    if (origin.form) {
      parts.push(t(`leads:origin.forms.${origin.form}`, { defaultValue: origin.form }));
    }
    if (origin.page) parts.push(origin.page);
    if (origin.campaign) parts.push(t("leads:origin.campaign", { name: origin.campaign }));
  }
  return parts.join(" · ");
}

/** Канал приглашения словами: известные — «Почта», «Telegram», «Почта и Telegram»; незнакомое значение — «другой канал»,
 * сырой код («both», «none») в интерфейс не попадает (КЛИЕНТ-1). */
function noticeChannelWord(t: TFunction, channel: string): string {
  return ["email", "telegram", "both"].includes(channel)
    ? t(`clients:card.resendChannels.${channel}`)
    : channelLabel(t, channel);
}

/** «Заявка RQ-… создана» — по номеру ERP; без номера — без выдумок: «Заявка создана» или «не передана в учёт». */
function requestMadeText(t: TFunction, request: NonNullable<LeadCard["request"]>): string {
  if (request.transfer === "failed") return t("leads:request.madeFailed");
  return request.number
    ? t("leads:request.made", { number: request.number })
    : t("leads:request.madeNoNumber");
}

/** Итог уведомления клиенту (подтверждение заявки, приглашение) одной строкой: статус, канал, причина отказа. */
function noticeText(t: TFunction, fmt: Format, notice: LeadNotice | ClientInvitation): string {
  const parts = [
    notice.status === "sent"
      ? t("leads:card.notice.sent", {
          date: notice.sent_at ? fmt.date(notice.sent_at, "datetime") : "",
        })
      : notice.status === "failed"
        ? t("leads:card.notice.failed", { reason: notice.error_text ?? t("leads:card.none") })
        : t(`leads:card.notice.${notice.status}`),
  ];
  if (notice.channel) {
    parts.push(t("leads:card.notice.channel", { channel: noticeChannelWord(t, notice.channel) }));
  }
  return parts.join(" · ");
}

function consentText(t: TFunction, fmt: Format, card: LeadCard): string {
  const { given_at: at, method } = card.consent;
  // Основание = решение CRM о канале ответа (`reply_via`): почта и кабинет согласия не требуют — клиент написал сам
  if (!at && card.reply_via === "email") return t("messages:card.basisEmail");
  if (!at && card.reply_via === "cabinet") return t("messages:card.basisCabinet");
  if (!at) {
    return t(
      card.channel === "telegram" ? "leads:card.consentMissingBot" : "leads:card.consentMissing",
    );
  }
  if (method === null && card.channel === "web") {
    return t("leads:card.consentForm", { date: fmt.date(at) });
  }
  if (method === null) return t("leads:card.consentBot", { date: fmt.date(at) });
  return t("leads:card.consentStaff", {
    date: fmt.date(at),
    method: t(`leads:card.methods.${method}`),
  });
}

/** Шапка карточки (общая для всех вкладок): имя, номер, итог или статус, метка «не работать». */
export function LeadHead({ card }: { card: LeadCard }) {
  const { t } = useTranslation(["leads", "messages"]);
  const { me } = useAuth();
  const closed = isClosedLead(card.status);
  const lostReasonText = useLostReasonText()(card);
  const fmt = useFormat();
  // Настоящий канал ответа — решение CRM (`reply_via`); выбор клиента (`reply_to`) — только пояснение, если они разошлись
  const replyTo = card.reply_to
    ? card.reply_via
      ? t(`leads:card.replyToChannels.${card.reply_via}`)
      : t("leads:card.replyToNone")
    : null;
  const replyNote = replyDivergence(card);
  const asked = !card.contacts.phone && card.phone_requested_at;
  return (
    <>
      <div className="pf-fp-stack" style={{ gap: 4 }}>
        <h3 className="pf-fp-title">{card.name}</h3>
        <div className="pf-fp-row" style={{ alignItems: "center" }}>
          <span className="pf-hint">{card.lead}</span>
          <TestTag value={card.is_test} />
          {closed ? (
            <ClosedNote
              status={card.status}
              partner={card.handed_to_partner}
              discarded={card.discarded}
              lostReason={lostReasonText}
              duplicateOf={card.duplicate_of}
              partnerApplication={card.partner_application}
              linkable={
                canSee(me, { resource: "crm.clients" }) || canSee(me, { resource: "erp.stock" })
              }
            />
          ) : card.partner_application != null ? (
            <Tag>{t("leads:card.partner")}</Tag>
          ) : (
            <StatusTag kind="lead" status={card.status} />
          )}
          {!closed && card.discarded ? (
            <span className="pf-hint">
              {t(`leads:discarded.${card.discarded}`)}
              {card.duplicate_of ? (
                <>
                  {" · "}
                  <LinkButton
                    type="link"
                    size="small"
                    style={{ padding: 0 }}
                    to={`/crm/leads?lead=${card.duplicate_of}&panel=open&tab=lead`}
                  >
                    {card.duplicate_of}
                  </LinkButton>
                </>
              ) : null}
            </span>
          ) : null}
        </div>
        {replyTo ? (
          <span className="pf-hint" data-testid="lead-reply-to">
            {t("leads:card.replyTo", { channel: replyTo })}
            {asked
              ? ` · ${t("leads:card.phoneAsked", { date: fmt.date(card.phone_requested_at ?? "", "datetime") })}`
              : ""}
          </span>
        ) : null}
        {replyNote ? (
          <span className="pf-hint" data-testid="lead-reply-note">
            {replyNote.key === "none"
              ? t("leads:card.replyNote.none", {
                  chosen: t(`leads:card.replyChosen.${replyNote.chosen}`),
                })
              : replyNote.key === "telegramNotOpened"
                ? t("leads:card.replyNote.telegramNotOpened", {
                    via: t(`leads:card.replyGoes.${replyNote.via}`),
                  })
                : t("leads:card.replyNote.other", {
                    chosen: t(`leads:card.replyChosen.${replyNote.chosen}`),
                    via: t(`leads:card.replyGoes.${replyNote.via}`),
                  })}
          </span>
        ) : null}
      </div>

      <DoNotWorkStrip mark={card.client?.do_not_work} />
    </>
  );
}

/** Вкладка «О лиде»: контакты и компания, канал и источник, кто ведёт, основание обработки, заявка, что известно от бота. */
export function LeadAbout({ card }: { card: LeadCard }) {
  const { t } = useTranslation(["leads", "messages", "clients"]);
  const fmt = useFormat();
  const { me } = useAuth();
  const rules = leadActionRules(me, card.status, card.my);
  const facts = factRows(t, card.facts);
  // Сообщения лида — на вкладке «Переписка», здесь запрос показан один раз и целиком
  const need = card.need;
  return (
    <div className="pf-fp-stack">
      <ContactsBlock key={card.lead} card={card} canEdit={rules.edit} />

      <div className="pf-fp-block">
        <h4>{t("leads:card.about")}</h4>
        <DefinitionList
          items={[
            { label: t("leads:card.channel"), value: originText(t, card) },
            {
              label: t("leads:card.language"),
              value: t(`messages:card.languages.${card.language}`),
            },
            { label: t("leads:card.assigned"), value: card.assigned?.name ?? t("leads:nobody") },
            { label: t("leads:card.consent"), value: consentText(t, fmt, card) },
            {
              label: t("leads:card.client"),
              value:
                card.client && canOpenClient(me) ? (
                  <LinkButton
                    type="link"
                    size="small"
                    style={{
                      padding: 0,
                      height: "auto",
                      whiteSpace: "normal",
                      textAlign: "left",
                      overflowWrap: "anywhere",
                    }}
                    to={clientPath(card.client.id)}
                  >
                    {card.client.name}
                  </LinkButton>
                ) : card.client ? (
                  card.client.name
                ) : card.unconfirmed_company ? (
                  t("leads:card.unconfirmed", { company: card.unconfirmed_company })
                ) : null,
            },
            ...(card.request && card.client
              ? [
                  {
                    label: t("leads:card.request"),
                    value: (
                      <span data-testid="lead-request">
                        {requestMadeText(t, card.request)}{" "}
                        {card.request.number ? (
                          <RefButton
                            type="link"
                            style={{ padding: 0 }}
                            path={calcPath(card.request.number)}
                          >
                            {t("leads:actions.openRequest")}
                          </RefButton>
                        ) : (
                          <LinkButton
                            type="link"
                            size="small"
                            style={{ padding: 0 }}
                            to={clientPath(card.client.id)}
                          >
                            {t("leads:actions.openClient")}
                          </LinkButton>
                        )}
                      </span>
                    ),
                  },
                ]
              : []),
            ...(card.partner_application != null
              ? [
                  {
                    label: t("leads:card.partnerOpen"),
                    value: canEdit(me, "erp.stock") ? (
                      <LinkButton
                        type="link"
                        size="small"
                        style={{ padding: 0 }}
                        to="/crm/clients?view=waiting"
                      >
                        {`№ ${String(card.partner_application)}`}
                      </LinkButton>
                    ) : (
                      `№ ${String(card.partner_application)}`
                    ),
                  },
                ]
              : []),
            ...(card.first_response.due_at
              ? [
                  {
                    label: t("leads:card.firstResponse"),
                    value: card.first_response.overdue
                      ? t("leads:card.firstResponseOverdue", {
                          date: fmt.date(card.first_response.due_at, "datetime"),
                        })
                      : t("leads:card.firstResponseDue", {
                          date: fmt.date(card.first_response.due_at, "datetime"),
                        }),
                  },
                ]
              : []),
            ...(card.confirmation
              ? [
                  {
                    label: t("leads:card.confirmation"),
                    value: noticeText(t, fmt, card.confirmation),
                  },
                ]
              : []),
            ...(card.invitation
              ? [{ label: t("leads:card.invitation"), value: noticeText(t, fmt, card.invitation) }]
              : []),
          ]}
        />
      </div>

      {need || card.letter || facts.length > 0 || !card.need ? (
        <div className="pf-fp-block">
          <h4>{t(card.channel === "telegram" ? "leads:card.facts" : "leads:card.factsOther")}</h4>
          {card.letter ? (
            <DefinitionList
              items={[{ label: t("leads:card.need"), value: <LetterRef letter={card.letter} /> }]}
            />
          ) : need ? (
            <DefinitionList
              items={[{ label: t("leads:card.need"), value: <LongText text={need} /> }]}
            />
          ) : null}
          {facts.length ? (
            <DefinitionList items={facts} />
          ) : need || card.letter ? null : (
            <p className="pf-fp-sub">{t("leads:card.none")}</p>
          )}
        </div>
      ) : null}
    </div>
  );
}
