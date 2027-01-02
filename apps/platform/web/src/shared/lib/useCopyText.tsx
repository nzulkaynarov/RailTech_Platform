import { App } from "antd";
import { useCallback } from "react";
import { useTranslation } from "react-i18next";

import { useNotify } from "../notify/NotifyProvider";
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
          content: (
            <textarea
              className="ant-input"
              aria-label={t("copy.text")}
              readOnly
              rows={6}
              value={text}
              ref={(field) => {
                field?.select();
              }}
              onFocus={(event) => {
                event.currentTarget.select();
              }}
            />
          ),
        });
      }
      return false;
    },
    [t, modal, notify],
  );
}
