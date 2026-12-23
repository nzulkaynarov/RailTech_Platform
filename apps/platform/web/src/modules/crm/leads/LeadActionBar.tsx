import { Button } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { canEdit } from "../../../app/access";
import { takeLineText } from "../common/TakeLine";
import { useAuth } from "../../../app/auth/useAuth";
import { useMediaQuery } from "../../../app/shell/useViewport";
import type { ConversationCard, LeadCard } from "../../../shared/api/generated/model";
import { ActionRow } from "../../../shared/ui/FormParts";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { CloseMenu } from "../messages/CloseMenu";
import { HandOverButton, ReassignButton } from "../messages/HandOver";
import { useLeadActions } from "../messages/actions";
import { ReopenButton } from "../messages/ReopenButton";
import { useReopen } from "../messages/useReopen";
import { canCreateFromLead } from "../common/access";
import {
  canTakeLead,
  canWorkLeads,
  dialogActionRules,
  isClosedLead,
  leadActionRules,
} from "../common/leadActions";
import { CallLogDialog } from "./CallLogDialog";
import { LeadPhoneBar, type PhoneAction } from "./LeadPhoneBar";
import { canCopyBotLink, canRequestPhone, useReplyChannel } from "./replyChannel";
import type { LeadTabKey } from "./leadTabs";

/** Что получит клиент, если взять лида или вернуть его боту, — человек видит это до нажатия. */
export function LeadNotes({
  card,
  conversation,
}: {
  card: LeadCard;
  conversation: ConversationCard | undefined;
}) {
  const { t } = useTranslation(["leads", "messages"]);
  const { me } = useAuth();
  const closed = isClosedLead(card.status);
  const my = conversation?.my ?? card.my ?? null;
  const takeLine = takeLineText(t, my?.take_notice, my?.take_asks_phone);
  return (
    <>
      {canTakeLead(me, my, closed) && takeLine ? (
        <p className="pf-hint pf-crm-close-note" data-testid="client-gets-take">
          {takeLine}
        </p>
      ) : null}
      {conversation?.can_return_to_bot &&
      my?.return_to_bot === true &&
      !closed &&
      my.return_notice ? (
        <p className="pf-hint pf-crm-close-note" data-testid="client-gets-return">
          {t("leads:actions.clientGets", { text: my.return_notice })}
        </p>
      ) : null}
    </>
  );
}

/**
 * Один набор действий над лидом (ЛИД-3): «Взять», «Ответить», «Создать заявку», «Передать», «Закрыть» (в нём «Спам», «Тест»,
 * «Дубль» и «Передать партнёру»), «Открыть заново». Правила считает CRM (`my`), здесь — только что не показывать зря; те же
 * кнопки и в строке списка, и на любой вкладке карточки. «Ответить» ведёт на вкладку «Переписка» и пропадает на ней самой.
 */
export function LeadActionBar({
  card,
  conversation,
  tab,
  sheet,
  onTab,
}: {
  card: LeadCard;
  conversation: ConversationCard | undefined;
  tab: LeadTabKey;
  sheet: boolean;
  onTab: (tab: LeadTabKey) => void;
}) {
  const { t } = useTranslation(["leads", "messages"]);
  const { me } = useAuth();
  const actions = useLeadActions(card.lead);
  const replyChannel = useReplyChannel(card.lead);
  const phoneLink = useMediaQuery("(max-width: 600px)");
  const [logging, setLogging] = useState(false);
  const reopen = useReopen(card.lead);
  const closed = isClosedLead(card.status);
  const my = conversation?.my ?? card.my ?? null;
  const rules = leadActionRules(me, card.status, my);
  const take = canTakeLead(me, my, closed);
  const canCreate =
    canCreateFromLead(me, my?.create_request) &&
    card.status !== "lost" &&
    card.status !== "handed_partner";
  // Первая линия (D17G-1): «Передать менеджеру» вместо «Взять» и ответа — пока лида не ведёт сотрудник
  const triage = !canWorkLeads(me) && canEdit(me, "crm.leads.triage");
  const handable = triage && my?.hand_over === true; // решает CRM (`decide` HAND_OVER), экран ведущего не сравнивает
  // Отвечать некуда (CH-1): вместо «Ответить» — «Позвонить» (только телефон) или «Открыть переписку»
  const noChannel = card.reply_via === null;
  const callOnly = noChannel ? card.contacts.phone : null;
  const dialog = conversation ? dialogActionRules(me, my, closed) : null;
  // «Вернуть боту»: решает CRM (`my.return_to_bot`, то же правило, что у самого действия), экран не сравнивает ведущего
  const returnable =
    conversation !== undefined && conversation.can_return_to_bot && my?.return_to_bot === true;
  const createTo = `/crm/leads?lead=${card.lead}&create=1&panel=open&tab=dialog`;
  const createLabel = t(card.request ? "leads:actions.another" : "leads:actions.create");
  const replyLabel = t(
    triage || noChannel || callOnly || my?.reply !== true
      ? "leads:actions.openChat"
      : "leads:actions.reply",
  );
  const logDialog = logging ? (
    <CallLogDialog
      lead={card.lead}
      onClose={() => {
        setLogging(false);
      }}
    />
  ) : null;
  if (sheet) {
    const phoneActions: PhoneAction[] = [
      ...(handable && !closed
        ? [
            {
              key: "handover",
              label: t("messages:actions.handOver"),
              ariaLabel: `${t("messages:actions.handOver")}: ${card.name}`,
              primary: true,
              opens: "handover" as const,
            },
          ]
        : []),
      ...(take
        ? [
            {
              key: "take",
              label: t("leads:actions.take"),
              primary: true,
              loading: actions.taking,
              run: actions.take,
            },
          ]
        : []),
      ...(canCreate
        ? [{ key: "create", label: createLabel, primary: !card.request, to: createTo }]
        : []),
      ...(conversation && returnable && !closed
        ? [
            {
              key: "return",
              label: t("messages:actions.returnToBot"),
              loading: actions.returning,
              run: actions.returnToBot,
            },
          ]
        : []),
      ...((dialog?.reassign || rules.reassign) && !closed
        ? [{ key: "reassign", label: t("messages:reassign.open"), opens: "reassign" as const }]
        : []),
      ...(callOnly && !closed && tab !== "dialog"
        ? [
            phoneLink
              ? {
                  key: "call",
                  label: t("leads:actions.call"),
                  href: `tel:${callOnly.replace(/[^\d+]/g, "")}`,
                }
              : {
                  key: "call",
                  label: t("leads:actions.logCall"),
                  run: () => {
                    setLogging(true);
                  },
                },
          ]
        : []),
      ...(rules.edit && canRequestPhone(card, closed)
        ? [
            {
              key: "phone",
              label: t("leads:actions.requestPhone"),
              loading: replyChannel.requesting,
              run: replyChannel.requestPhone,
            },
          ]
        : []),
      ...(rules.edit && canCopyBotLink(card, closed)
        ? [
            {
              key: "botlink",
              label: t("leads:actions.copyBotLink"),
              loading: replyChannel.copying,
              run: replyChannel.copyBotLink,
            },
          ]
        : []),
      ...(closed || tab === "dialog"
        ? []
        : [
            {
              key: "reply",
              label: replyLabel,
              run: () => {
                onTab("dialog");
              },
            },
          ]),
      ...(rules.reopen
        ? [
            {
              key: "reopen",
              label: t("leads:actions.reopen"),
              loading: reopen.pending,
              run: reopen.run,
            },
          ]
        : []),
    ];
    return (
      <>
        <LeadPhoneBar
          key={card.lead}
          lead={card.lead}
          name={card.name}
          actions={phoneActions}
          close={rules.close}
          discard={rules.discard}
        />
        {logDialog}
      </>
    );
  }
  return (
    <>
      <div className="pf-crm-actions" data-sheet={false} data-testid="lead-actions">
        <LeadNotes card={card} conversation={conversation} />
        <ActionRow pairs>
          {handable && !closed ? <HandOverButton lead={card.lead} name={card.name} /> : null}
          {take ? (
            <Button type="primary" loading={actions.taking} onClick={actions.take}>
              {t("leads:actions.take")}
            </Button>
          ) : null}
          {canCreate ? (
            <LinkButton
              // одна главная кнопка: пока лида можно взять — главная «Взять»
              {...(card.request || take ? {} : { type: "primary" as const })}
              to={createTo}
            >
              {createLabel}
            </LinkButton>
          ) : null}
          {conversation && returnable && !closed ? (
            <Button loading={actions.returning} onClick={actions.returnToBot}>
              {t("messages:actions.returnToBot")}
            </Button>
          ) : null}
          {(dialog?.reassign || rules.reassign) && !closed ? (
            <ReassignButton lead={card.lead} name={card.name} />
          ) : null}
          {callOnly && !closed && tab !== "dialog" ? (
            phoneLink ? (
              <Button href={`tel:${callOnly.replace(/[^\d+]/g, "")}`}>
                {t("leads:actions.call")}
              </Button>
            ) : (
              <Button
                onClick={() => {
                  setLogging(true);
                }}
              >
                {t("leads:actions.logCall")}
              </Button>
            )
          ) : null}
          {rules.edit && canRequestPhone(card, closed) ? (
            <Button loading={replyChannel.requesting} onClick={replyChannel.requestPhone}>
              {t("leads:actions.requestPhone")}
            </Button>
          ) : null}
          {rules.edit && canCopyBotLink(card, closed) ? (
            <Button loading={replyChannel.copying} onClick={replyChannel.copyBotLink}>
              {t("leads:actions.copyBotLink")}
            </Button>
          ) : null}
          {closed || tab === "dialog" ? null : (
            <Button
              onClick={() => {
                onTab("dialog");
              }}
            >
              {replyLabel}
            </Button>
          )}
          {rules.reopen ? <ReopenButton lead={card.lead} /> : null}
          <CloseMenu
            key={card.lead}
            lead={card.lead}
            name={card.name}
            close={rules.close}
            discard={rules.discard}
            ledBy={rules.ledBy}
            inline
          />
        </ActionRow>
      </div>
      {logDialog}
    </>
  );
}
