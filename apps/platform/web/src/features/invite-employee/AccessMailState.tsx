import { useQueryClient } from "@tanstack/react-query";
import { Alert } from "antd";
import { useTranslation } from "react-i18next";

import { grantDeniedText } from "../../entities/employee/errors";
import { ApiError } from "../../shared/api/errors";
import type { AccessMail, Employee } from "../../shared/api/generated/model";
import {
  getListEmployeesQueryKey,
  getListNotificationsQueryKey,
  useResendInvite,
  useResetEmployeePasswordByEmail,
} from "../../shared/api/generated/platform-bff";
import { useNotify } from "../../shared/notify/NotifyProvider";
import { MailState } from "../../shared/ui/MailState";
import { accountAboveId, isAboveYou } from "../assign-role/aboveYou";
import { isStepUpError, useStepUp } from "../step-up/useStepUp";

/**
 * Письмо сотруднику со ссылкой входа (SEND-TRUE-1): в отправке, принято почтовым сервером или не доставлено. Повтор — то
 * же действие заново: пароля и ссылки в письме-копии нет, уходит новая ссылка.
 */
export function AccessMailState({ employee, mail }: { employee: Employee; mail: AccessMail }) {
  const { t } = useTranslation("modules");
  const { t: ta } = useTranslation("audit");
  const notify = useNotify();
  const queryClient = useQueryClient();
  const done = (text: string) => {
    void queryClient.invalidateQueries({ queryKey: getListEmployeesQueryKey() });
    void queryClient.invalidateQueries({ queryKey: getListNotificationsQueryKey() });
    notify.success(text);
  };
  const invite = useResendInvite({
    mutation: {
      onSuccess: () => {
        done(t("admin.org.invite.sent", { email: employee.email }));
      },
    },
  });
  const reset = useResetEmployeePasswordByEmail({
    mutation: {
      onSuccess: () => {
        done(ta("resetPassword.sent", { email: employee.email }));
      },
    },
  });
  const stepUp = useStepUp();
  const action = mail.kind === "invite" ? invite : reset;
  const send = () => {
    action.mutate(
      { id: employee.id },
      {
        onError: (error) => {
          stepUp.ask(error, send);
        },
      },
    );
  };
  const tooMany = action.error instanceof ApiError && action.error.code === "TOO_MANY_REQUESTS";
  return (
    <div className="pf-mail-access">
      <MailState
        state={mail.state}
        reason={mail.reason}
        expired={mail.link_expired ?? false}
        what={t(`admin.org.invite.letter.${mail.kind}`)}
        resending={action.isPending}
        disabled={isAboveYou(employee)}
        describedBy={isAboveYou(employee) ? accountAboveId(employee) : undefined}
        onResend={send}
      />
      {action.isError && !isStepUpError(action.error) ? (
        <Alert
          type="error"
          showIcon
          role="alert"
          message={
            grantDeniedText(t, action.error) ??
            t(tooMany ? "admin.org.invite.tooMany" : "admin.org.invite.resendNotSent")
          }
        />
      ) : null}
      {stepUp.dialog}
    </div>
  );
}
