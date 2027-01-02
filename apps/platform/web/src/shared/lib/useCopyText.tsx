import { App } from "antd";
import { useCallback } from "react";
import { useTranslation } from "react-i18next";

import { useNotify } from "../notify/NotifyProvider";
import { SelectedText } from "../ui/SelectedText";
import { copyText, type CopySource } from "./clipboard";

/**
 * `copyText` that speaks for itself on refusal: the text on screen (`source`) is already selected and a message asks to
 * copy it by hand; text that is not on screen is shown in a window, selected. Success is the caller's to announce.
 */
export function useCopyText(): (text: string, source?: CopySource) => Promise<boolean> {
  const { t } = useTranslation("ui");
  const { modal } = App.useApp();
  const notify = useNotify();
  return useCallback(
    async (text: string, source?: CopySource) => {
      const copied = await copyText(text, source);
      if (copied) return true;
      if (source) {
        notify.error(t("copy.failed"));
      } else {
        modal.info({
          title: t("copy.failed"),
          okText: t("copy.close"),
          // the text takes the focus instead of the button, so Ctrl+C works as soon as the window is there
          autoFocusButton: null,
          content: <SelectedText label={t("copy.text")} text={text} />,
        });
      }
      return false;
    },
    [t, modal, notify],
  );
}
