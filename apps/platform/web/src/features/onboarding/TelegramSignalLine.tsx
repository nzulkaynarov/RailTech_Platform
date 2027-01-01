import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { levelOf } from "../../app/access";
import { useAuth } from "../../app/auth/useAuth";
import { useGetWebLeadSignalState } from "../../shared/api/generated/platform-bff";
import { WarningIcon } from "../../shared/ui/icons";

import "./telegram-step.css";

/** Отбор списка сотрудников «Telegram не доходит» (адрес и чип списка) */
export const TELEGRAM_FAILING_HREF = "/admin/org?view=list&telegram=failing";

/** «Настройки → Люди и доступ → Зоны ответственности» */
const ZONES_HREF = "/admin/zones";

function useSignalState() {
  const { me } = useAuth();
  const isAdmin = levelOf(me, "admin") !== undefined;
  const state = useGetWebLeadSignalState({ query: { enabled: isAdmin, staleTime: 60_000 } });
  return { isAdmin, state };
}

/** Для места строки (`useHeldBack`): ответ ещё идёт и показать уже есть что. */
export function useTelegramSignalState(): { pending: boolean; present: boolean } {
  const { isAdmin, state } = useSignalState();
  const data = state.data;
  return {
    pending: isAdmin && state.isPending,
    present: isAdmin && Boolean(data && (data.no_responsible || data.web_lead_reaches_nobody)),
  };
}

/**
 * Жёлтая строка администратору на «Главной» (TG-STAFF-VISIBLE, доска 163; LEAD-SIGNAL-1): запрос с сайта получает один
 * ответственный — строка называет, что его нет ни в «Первом контакте», ни в «Продажах», или что у него не работает
 * Telegram. Видна тому, у кого доступен раздел `admin` (запрос чтения тоже только ему); пока данные
 * грузятся и при сбое строки нет. Закрыть нельзя: уйдёт сама, когда причина исправлена.
 */
export function TelegramSignalLine() {
  const { t } = useTranslation("help");
  const { isAdmin, state } = useSignalState();
  const data = state.data;
  if (!isAdmin || !data || !(data.no_responsible || data.web_lead_reaches_nobody)) return null;
  // Нет ответственного — корень: сначала назначить его, Telegram проверяется уже у него (LEAD-SIGNAL-1)
  const reason = data.responsible_invited
    ? "telegramSignal.responsibleInvited"
    : "telegramSignal.noResponsible";
  const [text, link, href] = data.no_responsible
    ? ([reason, "telegramSignal.assign", ZONES_HREF] as const)
    : (["telegramSignal.text", "telegramSignal.link", TELEGRAM_FAILING_HREF] as const);
  return (
    <div className="pf-tg-nudge pf-tg-nudge--warn" role="note">
      <span className="pf-tg-nudge-icon">
        <WarningIcon size={16} />
      </span>
      <span className="pf-tg-nudge-text">{t(text)}</span>
      <Link className="pf-tg-nudge-link" to={href}>
        {t(link)}
      </Link>
    </div>
  );
}
