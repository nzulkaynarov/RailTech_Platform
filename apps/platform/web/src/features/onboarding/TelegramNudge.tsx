import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { canEdit } from "../../app/access";
import { useAuth } from "../../app/auth/useAuth";
import { useGetNotificationSettings } from "../../shared/api/generated/platform-bff";
import { BellIcon } from "../../shared/ui/icons";

import "./telegram-step.css";

function useNudgeState() {
  const { me } = useAuth();
  const receives = canEdit(me, "crm.leads");
  const settings = useGetNotificationSettings({ query: { enabled: receives, staleTime: 60_000 } });
  return { receives, settings };
}

/** Для места строки (`useHeldBack`): ответ ещё идёт и показать уже есть что. */
export function useTelegramNudgeState(): { pending: boolean; present: boolean } {
  const { receives, settings } = useNudgeState();
  const data = settings.data;
  return {
    pending: receives && settings.isPending,
    present:
      receives &&
      Boolean(data?.notify_leads && !(data.telegram_linked && !data.delivery_failed_at)),
  };
}

/**
 * Строка на «Главной» тому, кто может получить сигнал о запросе с сайта (право `crm.leads: full` и включённые сигналы о
 * лидах; сам сигнал идёт одному ответственному, LEAD-SIGNAL-1), пока Telegram не привязан или сообщения не доходят: сигналы идут на почту и в
 * колокольчик, а привязка — в «Профиль → Telegram». Закрыть нельзя: строка уйдёт сама, когда Telegram заработает.
 */
export function TelegramNudge() {
  const { t } = useTranslation("help");
  const { receives, settings } = useNudgeState();
  const data = settings.data;
  if (!receives || !data?.notify_leads) return null;
  if (data.telegram_linked && !data.delivery_failed_at) return null;
  return (
    <div className="pf-tg-nudge" role="note">
      <span className="pf-tg-nudge-icon">
        <BellIcon />
      </span>
      <span className="pf-tg-nudge-text">{t("telegramNudge.text")}</span>
      <Link className="pf-tg-nudge-link" to="/me?part=notifications">
        {t("telegramNudge.link")}
      </Link>
    </div>
  );
}
