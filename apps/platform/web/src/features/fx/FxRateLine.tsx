import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { levelOf } from "../../app/access";
import { useAuth } from "../../app/auth/useAuth";
import { useGetFxRateNotice } from "../../shared/api/generated/platform-bff";
import { usePollQuery } from "../../shared/api/polling";
import { useFormat } from "../../shared/lib/useFormat";
import { WarningIcon } from "../../shared/ui/icons";

import "../onboarding/telegram-step.css";

/** Где вводят курс: «Настройки · Налоги и валюты». */
const FX_RATE_HREF = "/admin/taxes";

function useFxNotice() {
  const { me } = useAuth();
  const canEnter = levelOf(me, "company.settings") === "full";
  const poll = usePollQuery();
  const state = useGetFxRateNotice({ query: { ...poll, enabled: canEnter } });
  return { canEnter, state };
}

/** Для места строки (`useHeldBack`): ответ ещё идёт и показать уже есть что. */
export function useFxRateState(): { pending: boolean; present: boolean } {
  const { canEnter, state } = useFxNotice();
  return {
    pending: canEnter && state.isPending,
    present: canEnter && Boolean(state.data?.notice),
  };
}

/**
 * Жёлтая строка на «Задачах» (FX-RETRY-1) тому, кто может ввести курс: курс не обновляется и расчёты в валюте скоро
 * встанут или уже встали (правило — в ERP). Называет дату курса и день, с которого цены не считаются; если это не все
 * валюты — их коды. Закрыть нельзя: уйдёт сама после загрузки или ручного ввода; пока данные грузятся и при сбое
 * чтения строки нет.
 */
export function FxRateLine() {
  const { t } = useTranslation("modules");
  const format = useFormat();
  const { canEnter, state } = useFxNotice();
  const notice = state.data?.notice;
  if (!canEnter || !notice) return null;
  const some = notice.currencies.length > 0;
  const key = notice.stopped ? (some ? "stoppedSome" : "stopped") : some ? "aheadSome" : "ahead";
  const values = {
    currencies: notice.currencies.join(", "),
    last: format.date(notice.last_rate_date, "short"),
    stops: format.date(notice.stops_on, "short"),
  };
  return (
    <div className="pf-tg-nudge pf-tg-nudge--warn" role="note">
      <span className="pf-tg-nudge-icon">
        <WarningIcon size={16} />
      </span>
      <span className="pf-tg-nudge-text">{t(`dashboard.queue.fxRate.${key}`, values)}</span>
      <Link className="pf-tg-nudge-link" to={FX_RATE_HREF}>
        {t("dashboard.queue.fxRate.link")}
      </Link>
    </div>
  );
}
