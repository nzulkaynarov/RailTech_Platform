import { Button } from "antd";
import type { ComponentProps } from "react";
import { useTranslation } from "react-i18next";

import { useNotify } from "../../../shared/notify/NotifyProvider";
import { useReopenCrmLead } from "../../../shared/api/generated/platform-bff";
import { useRefreshMessages } from "./actions";
import { actionError } from "./labels";

/** «Открыть заново» закрытого лида: единственное действие закрытого лида в диалоге и в строке списка. */
export function ReopenButton({
  lead,
  size,
}: {
  lead: string;
  size?: ComponentProps<typeof Button>["size"];
}) {
  const { t } = useTranslation(["leads", "messages"]);
  const notify = useNotify();
  const refresh = useRefreshMessages();
  const reopen = useReopenCrmLead({
    mutation: {
      onSuccess: refresh,
      onError: (error) => {
        notify.error(actionError(t, error));
      },
    },
  });
  return (
    <Button
      size={size}
      loading={reopen.isPending}
      onClick={() => {
        reopen.mutate({ lead });
      }}
    >
      {t("leads:actions.reopen")}
    </Button>
  );
}
