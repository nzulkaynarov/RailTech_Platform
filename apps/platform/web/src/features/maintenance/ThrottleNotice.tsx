import { useTranslation } from "react-i18next";

import { useThrottleWait } from "../../shared/api/throttle";
import { WarningIcon } from "../../shared/ui/icons";

import "./maintenance.css";

/**
 * While a wait lasts (SRV-LIMITS-2): the same strip above the header as the planned update, in the
 * page flow, so it covers nothing.
 */
export function ThrottleNotice() {
  const { t } = useTranslation("common");
  const seconds = useThrottleWait();
  if (seconds === 0) return null;
  return (
    <div className="pf-maint" role="status">
      <span className="pf-maint-icon">
        <WarningIcon />
      </span>
      <span className="pf-maint-text">
        {t("throttled.title")}. {t("throttled.wait", { seconds })}
      </span>
    </div>
  );
}
