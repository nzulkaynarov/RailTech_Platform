import { Alert } from "antd";
import { useTranslation } from "react-i18next";

import type { ApiError } from "../api/errors";
import { useRetryAfterWait, useThrottleWait } from "../api/throttle";
import { EmptyState } from "./EmptyState";

/** The page's main request was put off: the reason, the wait, and the repeat happens by itself. */
export function ThrottledState({
  error,
  retry,
  level,
  compact,
}: {
  error: ApiError;
  retry: () => unknown;
  level?: 2 | 3;
  compact?: boolean;
}) {
  const { t } = useTranslation("common");
  const seconds = useRetryAfterWait(error, retry);
  return (
    <EmptyState
      level={level}
      compact={compact}
      title={t("throttled.title")}
      text={t("throttled.wait", { seconds })}
    />
  );
}

/** Over every screen while the wait lasts: requests are waiting, nothing is broken. */
export function ThrottleNotice() {
  const { t } = useTranslation("common");
  const seconds = useThrottleWait();
  if (seconds === 0) return null;
  return (
    <div
      role="status"
      style={{
        position: "fixed",
        top: 8,
        left: 8,
        right: 8,
        maxWidth: 560,
        margin: "0 auto",
        zIndex: 2000,
      }}
    >
      <Alert
        type="warning"
        showIcon
        message={t("throttled.title")}
        description={t("throttled.wait", { seconds })}
      />
    </div>
  );
}
