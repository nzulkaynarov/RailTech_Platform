import { Button } from "antd";
import { useTranslation } from "react-i18next";

import type { MailRefusalReason, MailState as State } from "../api/generated/model";
import "./mailState.css";

/**
 * Состояние письма на самом предмете (SEND-TRUE-1): один словарь для переписки и сотрудников — «поставлено в отправку»,
 * «почтовый сервер принял» (это не «доставлено») или «не доставлено» с причиной и «Отправить ещё раз».
 */
export function MailState({
  state,
  reason,
  what,
  onResend,
  resending = false,
  disabled = false,
  describedBy,
}: {
  state: State;
  reason: MailRefusalReason | null;
  /** Что за письмо, когда рядом не видно («Приглашение») */
  what?: string;
  onResend?: (() => void) | undefined;
  resending?: boolean;
  disabled?: boolean;
  /** Почему кнопка выключена */
  describedBy?: string | undefined;
}) {
  const { t } = useTranslation("messages");
  const words =
    state === "failed"
      ? t("thread.mail.failed", { reason: t(`thread.mail.reason.${reason ?? "other"}`) })
      : t(`thread.mail.${state}`);
  return (
    <div className={`pf-mail-state pf-mail-state--${state}`} role="status">
      <span>{what ? `${what} · ${words}` : words}</span>
      {state === "failed" && onResend ? (
        <Button
          size="small"
          loading={resending}
          disabled={disabled}
          aria-describedby={describedBy}
          onClick={onResend}
        >
          {t("thread.mail.resend")}
        </Button>
      ) : null}
    </div>
  );
}
