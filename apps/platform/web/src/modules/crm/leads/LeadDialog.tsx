import { useTranslation } from "react-i18next";

import { useAuth } from "../../../app/auth/useAuth";
import type { ConversationCard, MessageInboxItem } from "../../../shared/api/generated/model";
import { canCreateFromLead } from "../common/access";
import { Composer } from "../messages/Composer";
import type { DraftState } from "../messages/draft";
import { HandoffNoteBox } from "../messages/HandoffNoteBox";
import { Thread } from "../messages/Thread";
import { useReplyFocus } from "../messages/useReplyFocus";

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

/**
 * Вкладка «Переписка»: записка передачи от бота, лента и поле ответа («От себя» / «Заметка команде»). Кто ведёт — строкой над
 * лентой; ответ клиенту у сотрудника с правом на лиды, у первой линии — подсказка «Ответ клиенту — менеджер».
 */
export function LeadDialog({
  card,
  item,
  canReply,
  canTriage,
  closed,
  draft,
}: {
  card: ConversationCard;
  item: MessageInboxItem | undefined;
  canReply: boolean;
  /** Первая линия (`crm.leads.triage`, D17G-1): «Передать менеджеру» вместо «Взять» и ответа */
  canTriage: boolean;
  closed: boolean;
  /** Черновик ответа этого лида: держит панель, чтобы смена вкладки его не стирала */
  draft?: DraftState;
}) {
  const { t } = useTranslation("messages");
  const { me } = useAuth();
  // «Ответить» с карточки письма (`?reply=1`): фокус в поле ответа, одного на лида
  useReplyFocus(canReply && !closed);
  return (
    <div className="pf-lead-dialog">
      {closed ? null : <p className="pf-hint pf-lead-owner">{ownerText(t, card, me.id)}</p>}
      {item && !closed ? (
        <HandoffNoteBox
          note={item.note}
          handoff={item.handoff}
          lead={card.lead}
          canAct={canReply && card.my?.snooze === true}
        />
      ) : null}
      <Thread
        key={`thread:${card.lead}`}
        lead={card.lead}
        name={card.name}
        canCreate={canCreateFromLead(me, card.my?.create_request)}
      />
      {closed ? null : canReply ? (
        <Composer key={`composer:${card.lead}`} card={card} {...(draft ? { draft } : {})} />
      ) : (
        <p className="pf-msg-readonly">
          {t(canTriage ? "composer.managerReplies" : "composer.readOnly")}
        </p>
      )}
    </div>
  );
}
