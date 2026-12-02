import { Alert, Button, Drawer, Spin } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useSearchParams } from "react-router";

import { useAuth } from "../../../app/auth/useAuth";
import { PanelPortal } from "../../../app/shell/PanelSlot";
import type { ConversationCard, MessageInboxItem } from "../../../shared/api/generated/model";
import { useGetCrmConversation, useGetCrmLead } from "../../../shared/api/generated/platform-bff";
import { canEdit, canSee } from "../../../app/access";
import { ReopenButton } from "./ReopenButton";
import { ClosedNote } from "../common/ClosedNote";
import { canCreateFromLead } from "../common/access";
import { dialogActionRules, isClosedLead } from "../common/leadActions";
import { withParams } from "../kb/refresh";
import { useLeadActions } from "./actions";
import { Composer } from "./Composer";
import { CloseMenu } from "./CloseMenu";
import { HandOverButton, ReassignButton } from "./HandOver";
import { HandoffNoteBox } from "./HandoffNoteBox";
import { channelLabel } from "./labels";
import { LeadCard } from "./LeadCard";
import { canHandOver, canTake, canTakeCard } from "./logic";
import { Thread } from "./Thread";

function ownerText(
  t: (key: string, values?: Record<string, string>) => string,
  card: ConversationCard,
  me: string,
) {
  if (card.owner_mode === "manager") {
    return card.assigned?.id === me
      ? t("owner.you")
      : t("owner.manager", { name: card.assigned?.name ?? "—" });
  }
  return t(`owner.${card.owner_mode}`);
}

function Actions({
  card,
  item,
  canReply,
  canTriage,
  closed,
}: {
  card: ConversationCard;
  item?: MessageInboxItem;
  canReply: boolean;
  canTriage: boolean;
  closed: boolean;
}) {
  const { t } = useTranslation("messages");
  const { me } = useAuth();
  const actions = useLeadActions(card.lead);
  if (closed) {
    // Закрытый лид: единственное действие — «Открыть заново», и только с правом на лиды
    return canEdit(me, "crm.leads") ? <ReopenButton lead={card.lead} /> : null;
  }
  if (!canReply) {
    // Первая линия (D17G-1): разобрать и передать менеджеру с запиской; «Забрать» и ответ — менеджер.
    return canTriage && canHandOver(card) ? (
      <HandOverButton lead={card.lead} name={card.name} />
    ) : null;
  }
  // A lead assigned to me but still run by the bot is taken from the card too, not only from the queue group.
  const takeable = (item ? canTake(item, me.id) : false) || canTakeCard(card, me.id);
  const mine = card.owner_mode === "manager" && card.assigned?.id === me.id;
  const rules = dialogActionRules(me, card.owner_mode, card.assigned, card.my);
  return (
    <>
      {takeable ? (
        <Button type="primary" loading={actions.taking} onClick={actions.take}>
          {t("actions.take")}
        </Button>
      ) : null}
      {mine && card.can_return_to_bot ? (
        <Button loading={actions.returning} onClick={actions.returnToBot}>
          {t("actions.returnToBot")}
        </Button>
      ) : null}
      {rules.reassign ? <ReassignButton lead={card.lead} name={card.name} /> : null}
      <CloseMenu
        lead={card.lead}
        name={card.name}
        close={rules.close}
        discard={rules.discard}
        ledBy={rules.ledBy}
      />
    </>
  );
}

/**
 * Диалог лида: шапка (имя, канал, кто ведёт, «Забрать» / «Вернуть боту»), записка передачи, лента и поле ответа. Карточка
 * лида — в боковом окне; на 390 px диалог занимает экран (назад — «Все диалоги»), карточка — полноэкранный лист с кнопками
 * внизу.
 */
export function Dialog({
  lead,
  item,
  canReply,
  canTriage = false,
  mobile,
}: {
  lead: string;
  item?: MessageInboxItem;
  canReply: boolean;
  /** Первая линия (`crm.leads.triage`, D17G-1): «Передать менеджеру» вместо «Забрать» и ответа */
  canTriage?: boolean;
  mobile: boolean;
}) {
  const { t } = useTranslation("messages");
  const { me } = useAuth();
  const [params] = useSearchParams();
  const [sheet, setSheet] = useState(false);
  const conversation = useGetCrmConversation(lead);
  const card = conversation.data;
  // Закрыт ли лид: статус и итог — в карточке лида; без неё (нет права, ошибка) диалог остаётся как был
  const lc = useGetCrmLead(lead).data;
  const closed = isClosedLead(lc?.status);
  const closedNote =
    closed && lc ? (
      <ClosedNote
        status={lc.status}
        partner={lc.handed_to_partner}
        discarded={lc.discarded}
        lostReason={lc.lost_reason}
        duplicateOf={lc.duplicate_of}
        partnerApplication={lc.partner_application}
        linkable={canSee(me, { resource: "crm.clients" }) || canSee(me, { resource: "erp.stock" })}
      />
    ) : null;

  if (conversation.isPending) {
    return (
      <section className="pf-msg-dialog pf-msg-center">
        <Spin />
      </section>
    );
  }
  if (!card) {
    return (
      <section className="pf-msg-dialog">
        <Alert type="error" showIcon message={t("errors.NOT_FOUND")} />
      </section>
    );
  }
  const takeable = canReply && ((item ? canTake(item, me.id) : false) || canTakeCard(card, me.id));
  return (
    <section className="pf-msg-dialog" aria-labelledby="pf-msg-dialog-title">
      <header className="pf-msg-dialog-head">
        {mobile ? (
          <Link className="pf-msg-back" to={withParams(params, { lead: null, panel: null })}>
            ‹ {t("actions.back")}
          </Link>
        ) : null}
        <div className="pf-msg-dialog-title">
          <h2 id="pf-msg-dialog-title">{card.name}</h2>
          <p>
            {card.lead} · {channelLabel(t, card.channel)} ·{" "}
            {closedNote ?? ownerText(t, card, me.id)}
          </p>
        </div>
        <div className="pf-msg-dialog-actions">
          {mobile ? (
            <Button
              onClick={() => {
                setSheet(true);
              }}
            >
              {t("actions.card")}
            </Button>
          ) : null}
          {mobile ? null : (
            <Actions
              card={card}
              item={item}
              canReply={canReply}
              canTriage={canTriage}
              closed={closed}
            />
          )}
        </div>
      </header>
      {takeable && !mobile ? null : null}
      {item && !closed ? (
        <HandoffNoteBox
          note={item.note}
          handoff={item.handoff}
          lead={card.lead}
          canAct={canReply && (!card.assigned || card.assigned.id === me.id)}
        />
      ) : null}
      <Thread lead={lead} name={card.name} canCreate={canCreateFromLead(me, card.assigned)} />
      {closed ? null : canReply ? (
        <Composer card={card} />
      ) : (
        <p className="pf-msg-readonly">
          {t(canTriage ? "composer.managerReplies" : "composer.readOnly")}
        </p>
      )}
      {mobile ? (
        <Drawer
          open={sheet}
          placement="bottom"
          height="100%"
          title={t("card.title")}
          onClose={() => {
            setSheet(false);
          }}
          closable={false}
          styles={{ body: { padding: 16 } }}
          footer={
            <div className="pf-msg-sheet-foot">
              <Actions
                card={card}
                item={item}
                canReply={canReply}
                canTriage={canTriage}
                closed={closed}
              />
              <Button
                onClick={() => {
                  setSheet(false);
                }}
              >
                {t("actions.close")}
              </Button>
            </div>
          }
        >
          <LeadCard card={card} closed={closedNote} />
        </Drawer>
      ) : (
        <PanelPortal tab="card">
          <LeadCard card={card} closed={closedNote} />
        </PanelPortal>
      )}
    </section>
  );
}
