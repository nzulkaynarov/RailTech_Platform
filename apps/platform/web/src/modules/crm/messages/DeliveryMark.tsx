import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../../shared/api/errors";
import type { ThreadMail, ThreadMessage } from "../../../shared/api/generated/model";
import {
  getListNotificationsQueryKey,
  useResendSentMail,
} from "../../../shared/api/generated/platform-bff";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { MailState } from "../../../shared/ui/MailState";
import { useRefreshMessages } from "./actions";
import { actionError } from "./labels";

/** Письмо ответа: состояние и «Отправить ещё раз», когда почтовый сервер его не принял или вернул */
function ReplyMail({ mail }: { mail: ThreadMail }) {
  const { t } = useTranslation(["messages", "leads"]);
  const notify = useNotify();
  const refresh = useRefreshMessages();
  const client = useQueryClient();
  const resend = useResendSentMail({
    mutation: {
      onSuccess: () => {
        notify.success(t("composer.sentEmail"));
        refresh();
        void client.invalidateQueries({ queryKey: getListNotificationsQueryKey() });
      },
      onError: (error) => {
        notify.error(
          error instanceof ApiError && error.details["why"] === "address_changed"
            ? t("errors.address_changed")
            : actionError(t, error),
        );
        refresh();
      },
    },
  });
  // Лента ещё показывает прежнее письмо: новое уже в очереди
  const queued = resend.data !== undefined && resend.data.id !== mail.id;
  return (
    <MailState
      state={queued ? "queued" : mail.state}
      reason={queued ? null : mail.reason}
      resending={resend.isPending}
      onResend={
        mail.can_resend
          ? () => {
              resend.mutate({ id: Number(mail.id) });
            }
          : undefined
      }
    />
  );
}

/**
 * Пометка у ответа менеджера. Письмо (SEND-TRUE-1) — его состояние из журнала почты. Telegram (B-013): `sending` —
 * «Отправляется…»; `unconfirmed` (таймаут или сбой записи итога, дольше срока CRM) — «Доставка не подтверждена —
 * проверьте у клиента». «Повторить» тем же ключом живёт в поле ответа: в ленте он бесполезен — повтор такого ответа CRM
 * не отправит.
 */
export function DeliveryMark({ message }: { message: ThreadMessage }) {
  const { t } = useTranslation("messages");
  if (message.mail) return <ReplyMail mail={message.mail} />;
  if (message.delivery === "sending") {
    return (
      <p className="pf-msg-delivery pf-msg-delivery--sending">{t("thread.delivery.sending")}</p>
    );
  }
  if (message.delivery === "unconfirmed") {
    return (
      <p className="pf-msg-delivery" role="status">
        {t("thread.delivery.unconfirmedFinal")}
      </p>
    );
  }
  return null;
}
