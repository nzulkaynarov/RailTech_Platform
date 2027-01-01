import { useTranslation } from "react-i18next";

import { AskAdminLink } from "./AskAdminLink";
import { holdersSentence, isUnnamedOnly, useHolders } from "./holders";

/**
 * Кто может это сделать — фраза «Это могут: Имя (должность), …» рядом с причиной, почему действие недоступно (WAY-OUT).
 * Список берётся из общего шва ACCESS-HINT (`/me/capability-holders`); пока он не пришёл или раздел у сотрудника есть,
 * ничего не показывается. `enabled` — только когда действие уже отказано.
 */
export function WhoCan({
  resource,
  need = "full",
  enabled = true,
}: {
  resource: readonly string[] | string;
  need?: "read" | "full";
  enabled?: boolean;
}) {
  const { t } = useTranslation("capabilities");
  const holders = useHolders(resource, need, enabled);
  const sentence = holdersSentence(t, holders.data);
  return sentence === null ? null : (
    <span data-testid="who-can">
      {sentence}
      {isUnnamedOnly(holders.data) ? <AskAdminLink /> : null}
    </span>
  );
}
