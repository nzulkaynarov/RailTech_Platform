import { Button } from "antd";
import { useTranslation } from "react-i18next";

import type { ApiError } from "../api/errors";
import { useRestAfterWait } from "../api/throttle";
import { EmptyState } from "./EmptyState";

/**
 * The page's main request was put off and the automatic repeats are used up: the reason, what to do,
 * and a button. Nothing is sent from here until it is pressed.
 */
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
  const seconds = useRestAfterWait(error);
  return (
    <EmptyState
      level={level}
      compact={compact}
      title={t("throttled.title")}
      text={seconds > 0 ? t("throttled.rest", { seconds }) : t("throttled.ready")}
      action={
        <Button
          onClick={() => {
            void retry();
          }}
        >
          {t("throttled.retry")}
        </Button>
      }
    />
  );
}
