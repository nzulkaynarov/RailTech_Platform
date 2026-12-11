import { useTranslation } from "react-i18next";

import type { Employee } from "../../shared/api/generated/model";
import { RecheckTelegram } from "./RecheckTelegram";

import "./employee-telegram.css";

/** «Не доходит» — привязан, но Telegram отказывает (`blocked`); причина — слова, а «другая» и «нет причины» — без уточнения. */
function reasonWord(employee: Pick<Employee, "telegram" | "telegram_reason">) {
  if (employee.telegram !== "blocked") return null;
  const reason = employee.telegram_reason;
  return reason === "not_started" || reason === "blocked" ? reason : null;
}

/**
 * Состояние Telegram сотрудника словами (TG-STAFF-VISIBLE, доски 163–164): «Привязан» / «Не привязан» / «Не доходит» с
 * причиной и «Проверить ещё раз» (администратору; у «Не привязан» проверять нечего). Один компонент для строки списка и
 * для блока «Сведения» карточки: одна сущность — одно место.
 */
export function TelegramState({ employee, canCheck }: { employee: Employee; canCheck: boolean }) {
  const { t } = useTranslation("modules");
  const state = employee.telegram;
  const reason = reasonWord(employee);
  const word =
    state === "linked"
      ? t("admin.org.telegram.linked")
      : state === "blocked"
        ? t("admin.org.telegram.unreachable")
        : t("admin.org.telegram.notLinked");
  return (
    <span className="pf-tgs" data-state={state}>
      <span className="pf-tgs-word">
        <span className="pf-tgs-dot" aria-hidden="true" />
        {word}
      </span>
      {reason ? (
        <span className="pf-hint pf-tgs-reason">{t(`admin.org.telegram.reason.${reason}`)}</span>
      ) : null}
      {canCheck && state !== "not_linked" ? <RecheckTelegram employeeId={employee.id} /> : null}
    </span>
  );
}
