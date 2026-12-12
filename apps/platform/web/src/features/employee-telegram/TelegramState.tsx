import { useQueryClient } from "@tanstack/react-query";
import { Button } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import type { Employee, TelegramCheckResult } from "../../shared/api/generated/model";
import {
  getGetEmployeeQueryKey,
  getGetWebLeadSignalStateQueryKey,
  getListEmployeesQueryKey,
  useCheckEmployeeTelegram,
} from "../../shared/api/generated/platform-bff";
import { useFormat } from "../../shared/lib/useFormat";

import "./employee-telegram.css";

/** «Не доходит» — привязан, но Telegram отказывает (`blocked`); причина — слова, а «другая» и «нет причины» — без уточнения. */
function reasonWord(employee: Pick<Employee, "telegram" | "telegram_reason">) {
  if (employee.telegram !== "blocked") return null;
  const reason = employee.telegram_reason;
  return reason === "not_started" || reason === "blocked" ? reason : null;
}

/**
 * Состояние Telegram сотрудника словами (TG-STAFF-VISIBLE, доски 163–164): «Привязан» / «Не привязан» / «Не доходит» с
 * причиной; у «Не доходит» администратору — «Проверить ещё раз». Один компонент для строки списка и для блока «Сведения»
 * карточки: одна сущность — одно место. Итог проверки живёт здесь, а не в кнопке: после доставки строка становится
 * «Привязан», кнопка уходит, а «Сообщение доставлено в ЧЧ:ММ» остаётся под состоянием.
 */
export function TelegramState({
  employee,
  canCheck,
  onChecked,
}: {
  employee: Employee;
  canCheck: boolean;
  /** Ответ на проверку получен (любой): список держит строку в отборе, пока человек на странице */
  onChecked?: (id: string) => void;
}) {
  const { t } = useTranslation("modules");
  const format = useFormat();
  const queryClient = useQueryClient();
  const [result, setResult] = useState<TelegramCheckResult | "failed" | null>(null);
  const check = useCheckEmployeeTelegram({
    mutation: {
      onMutate: () => {
        setResult(null);
      },
      onSuccess: (data) => {
        setResult(data);
        onChecked?.(employee.id);
      },
      onError: () => {
        setResult("failed");
      },
      // Метка в списке и карточке и строка администратора на «Главной» зависят от итога
      onSettled: async () => {
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: getListEmployeesQueryKey() }),
          queryClient.invalidateQueries({ queryKey: getGetEmployeeQueryKey(employee.id) }),
          queryClient.invalidateQueries({ queryKey: getGetWebLeadSignalStateQueryKey() }),
        ]);
      },
    },
  });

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
      {canCheck && state === "blocked" && employee.status !== "disabled" ? (
        <Button
          size="small"
          loading={check.isPending}
          onClick={() => {
            if (!check.isPending) check.mutate({ id: employee.id });
          }}
        >
          {t("admin.org.telegram.recheck")}
        </Button>
      ) : null}
      <span className="pf-hint pf-tgs-result" role="status" aria-live="polite">
        {result ? <CheckResult result={result} time={(iso) => format.date(iso, "time")} /> : null}
      </span>
    </span>
  );
}

function CheckResult({
  result,
  time,
}: {
  result: TelegramCheckResult | "failed";
  time: (iso: string) => string;
}) {
  const { t } = useTranslation("modules");
  if (result === "failed") return <>{t("admin.org.telegram.result.temporary")}</>;
  if (result.delivered) {
    return <>{t("admin.org.telegram.result.delivered", { time: time(result.checked_at) })}</>;
  }
  switch (result.reason) {
    case "not_linked":
    case "inactive":
    case "temporary":
      return <>{t(`admin.org.telegram.result.${result.reason}`)}</>;
    case "bot_off":
      return (
        <>
          {t("admin.org.telegram.result.bot_off")}{" "}
          <Link to="/admin/telegram">{t("admin.org.telegram.result.setup")}</Link>
        </>
      );
    default:
      // not_started, blocked, other: причина в своей строке, здесь — что проверка была
      return <>{t("admin.org.telegram.result.checked", { time: time(result.checked_at) })}</>;
  }
}
