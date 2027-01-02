import { useCallback } from "react";
import { useTranslation } from "react-i18next";

import { useNotify } from "../notify/NotifyProvider";
import { actionReason } from "./actionError";
import { downloadFile } from "./download";

/**
 * `downloadFile` for a button that has no line of its own for a refusal: the message names the reason, so a press never
 * ends in nothing. A screen with its own error line calls `downloadFile` and fills that line.
 */
export function useFileDownload(): (url: string, fallbackName: string) => void {
  const { t } = useTranslation(["ui", "common"]);
  const notify = useNotify();
  return useCallback(
    (url: string, fallbackName: string) => {
      void downloadFile(url, fallbackName).catch((error: unknown) => {
        const reason = actionReason(t, error, "ui");
        // the generic reasons say nothing a download message does not: one sentence with the way out instead of two
        if (error instanceof TypeError) notify.error(t("ui:download.offline"));
        else if (reason === t("common:actionError.unavailable"))
          notify.error(t("ui:download.later"));
        else if (reason === t("common:actionError.unknown")) notify.error(t("ui:download.retry"));
        else notify.error(t("ui:download.failed", { reason }));
      });
    },
    [t, notify],
  );
}
