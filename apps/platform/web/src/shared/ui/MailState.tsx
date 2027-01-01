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
  expired = false,
  onResend,
  resending = false,
  disabled = false,
  describedBy,
}: {
  state: State;
  reason: MailRefusalReason | null;
  /** Что за письмо, когда рядом не видно («Приглашение») */
  what?: string;
  /** Письмо со ссылкой входа, срок которой прошёл: говорить об этом, а не «принято» */
  expired?: boolean;
  onResend?: (() => void) | undefined;
  resending?: boolean;
  disabled?: boolean;
  /** Почему кнопка выключена */
  describedBy?: string | undefined;
}) {
  const { t } = useTranslation("messages");
  // Отказ важнее срока: причина говорит, что чинить
  const shown = state !== "failed" && expired ? "expired" : state;
  const words =
    shown === "failed"
      ? t("thread.mail.failed", { reason: t(`thread.mail.reason.${reason ?? "other"}`) })
      : t(`thread.mail.${shown}`);
  return (
    <div className={`pf-mail-state pf-mail-state--${shown}`} role="status">
      <span>{what ? `${what} · ${words}` : words}</span>
      {(shown === "failed" || shown === "expired") && onResend ? (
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
