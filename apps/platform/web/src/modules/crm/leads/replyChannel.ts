import { useTranslation } from "react-i18next";

import {
  useIssueCrmLeadBotLink,
  useRequestCrmLeadPhone,
} from "../../../shared/api/generated/platform-bff";
import type { LeadCard } from "../../../shared/api/generated/model";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { actionError } from "../messages/labels";
import { useRefreshMessages } from "../messages/actions";

/** Номер клиента: из карточки лида или его клиента — тогда просить нечего (КАН-4). */
export function phoneKnown(card: LeadCard): boolean {
  return Boolean(card.contacts.phone);
}

export type ReplyDivergence =
  | { key: "none"; chosen: "email" | "telegram" }
  | { key: "telegramNotOpened"; via: string }
  | { key: "other"; chosen: "email" | "telegram"; via: string };

/**
 * Выбор клиента (`reply_to`) и решение CRM (`reply_via`) разошлись — что сказать сотруднику. `null`, если выбора нет или
 * ответ уйдёт туда, куда клиент просил.
 */
export function replyDivergence(card: LeadCard): ReplyDivergence | null {
  const chosen = card.reply_to;
  if (!chosen || chosen === card.reply_via) return null;
  if (!card.reply_via) return { key: "none", chosen };
  if (chosen === "telegram" && !card.contacts.telegram && card.reply_via !== "telegram") {
    return { key: "telegramNotOpened", via: card.reply_via };
  }
  return { key: "other", chosen, via: card.reply_via };
}

/** «Запросить номер» нужен, пока номера нет и есть куда написать; закрытому лиду просьба не нужна. */
export function canRequestPhone(card: LeadCard, closed: boolean): boolean {
  return !closed && !phoneKnown(card) && card.reply_via !== null;
}

/**
 * «Скопировать ссылку на бота» (КАН-5): лиду, у которого только телефон или запись звонка, — ссылка не на экране, а в
 * буфере; у лида с Telegram или со своей почтой её не показывают (писать ему есть куда).
 */
export function canCopyBotLink(card: LeadCard, closed: boolean): boolean {
  // заявка компании по ссылке не присоединяется — ссылку ей не предлагают
  if (closed || !card.contacts.phone || card.client) return false;
  if (card.reply_via === "telegram" || card.contacts.telegram) return false;
  return card.channel === "phone" || !card.contacts.email;
}

/** «Запросить номер» и «Скопировать ссылку на бота»: итог словами, ничего не блокирует. */
export function useReplyChannel(lead: string) {
  const { t } = useTranslation(["leads", "messages"]);
  const notify = useNotify();
  const refresh = useRefreshMessages();
  const phone = useRequestCrmLeadPhone({
    mutation: {
      onSuccess: (result) => {
        if (result.sent && result.channel) {
          notify.success(t(`leads:phone.sent.${result.channel}`));
        } else {
          notify.info(t(`leads:phone.skipped.${result.reason ?? "recent"}`));
        }
        refresh();
      },
      onError: (error) => {
        notify.error(actionError(t, error));
      },
    },
  });
  const link = useIssueCrmLeadBotLink({
    mutation: {
      onSuccess: (result) => {
        void navigator.clipboard
          .writeText(result.url)
          .then(() => {
            notify.success(t("leads:botLink.copied"));
          })
          .catch(() => {
            notify.error(t("leads:botLink.failed"));
          });
      },
      // у ссылки один отказ — бот не настроен; общий «лид не вернуть боту» тут был бы неверен
      onError: () => {
        notify.error(t("leads:botLink.unavailable"));
      },
    },
  });
  return {
    requestPhone: () => {
      phone.mutate({ lead });
    },
    requesting: phone.isPending,
    copyBotLink: () => {
      link.mutate({ lead });
    },
    copying: link.isPending,
  };
}
