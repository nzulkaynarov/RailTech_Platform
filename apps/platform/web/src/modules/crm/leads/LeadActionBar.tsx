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
import { canCreateFromLead } from "../common/access";
import {
  canTakeLead,
  canWorkLeads,
  dialogActionRules,
  isClosedLead,
  leadActionRules,
} from "../common/leadActions";
import { CallLogDialog } from "./CallLogDialog";
import { canCopyBotLink, canRequestPhone, useReplyChannel } from "./replyChannel";
import type { LeadTabKey } from "./leadTabs";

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
  onClose,
}: {
  card: LeadCard;
  conversation: ConversationCard | undefined;
  tab: LeadTabKey;
  sheet: boolean;
  onTab: (tab: LeadTabKey) => void;
  onClose: () => void;
}) {
  const { t } = useTranslation(["leads", "messages"]);
  const { me } = useAuth();
  const actions = useLeadActions(card.lead);
  const replyChannel = useReplyChannel(card.lead);
  const phoneLink = useMediaQuery("(max-width: 600px)");
  const [logging, setLogging] = useState(false);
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
  const takeLine = takeLineText(t, my?.take_notice, my?.take_asks_phone);
  return (
    <>
      <div className="pf-crm-actions" data-sheet={sheet} data-testid="lead-actions">
        {take && takeLine ? (
          <p className="pf-hint pf-crm-close-note" data-testid="client-gets-take">
            {takeLine}
          </p>
        ) : null}
        {conversation && returnable && !closed && my.return_notice ? (
          <p className="pf-hint pf-crm-close-note" data-testid="client-gets-return">
            {t("leads:actions.clientGets", { text: my.return_notice })}
          </p>
        ) : null}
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
              to={`/crm/leads?lead=${card.lead}&create=1&panel=open&tab=dialog`}
            >
              {t(card.request ? "leads:actions.another" : "leads:actions.create")}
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
              {t(
                triage || noChannel || callOnly || my?.reply !== true
                  ? "leads:actions.openChat"
                  : "leads:actions.reply",
              )}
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
          {sheet ? <Button onClick={onClose}>{t("leads:card.close")}</Button> : null}
        </ActionRow>
      </div>
      {logging ? (
        <CallLogDialog
          lead={card.lead}
          onClose={() => {
            setLogging(false);
          }}
        />
      ) : null}
    </>
  );
}
