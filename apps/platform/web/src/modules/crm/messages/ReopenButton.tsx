import { Button } from "antd";
import type { ComponentProps } from "react";
import { useTranslation } from "react-i18next";
import { useReopen } from "./useReopen";

/** «Открыть заново» закрытого лида: единственное действие закрытого лида в диалоге и в строке списка. */
export function ReopenButton({
  lead,
  size,
}: {
  lead: string;
  size?: ComponentProps<typeof Button>["size"];
}) {
  const { t } = useTranslation("leads");
  const reopen = useReopen(lead);
  return (
    <Button size={size} loading={reopen.pending} onClick={reopen.run}>
      {t("actions.reopen")}
    </Button>
  );
}
