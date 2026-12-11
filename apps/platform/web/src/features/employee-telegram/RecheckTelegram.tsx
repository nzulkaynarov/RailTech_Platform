import { useQueryClient } from "@tanstack/react-query";
import { Button } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import type { TelegramCheckResult } from "../../shared/api/generated/model";
import {
  getGetEmployeeQueryKey,
  getGetWebLeadSignalStateQueryKey,
  getListEmployeesQueryKey,
  useCheckEmployeeTelegram,
} from "../../shared/api/generated/platform-bff";
import { useFormat } from "../../shared/lib/useFormat";

import "./employee-telegram.css";

/**
 * «Проверить ещё раз»: CRM шлёт сотруднику пробное сообщение. Пока идёт — кнопка в загрузке (повторное нажатие
 * невозможно); итог — короткая строка рядом. Отказ Telegram (`not_started`, `blocked`, `other`) отдельного сообщения не
 * несёт: метка и причина строки обновляются после перечитывания списка. Окон подтверждения нет.
 */
export function RecheckTelegram({ employeeId }: { employeeId: string }) {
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
      },
      onError: () => {
        setResult("failed");
      },
      // Метка в списке и карточке и строка администратора на «Главной» зависят от итога
      onSettled: async () => {
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: getListEmployeesQueryKey() }),
          queryClient.invalidateQueries({ queryKey: getGetEmployeeQueryKey(employeeId) }),
          queryClient.invalidateQueries({ queryKey: getGetWebLeadSignalStateQueryKey() }),
        ]);
      },
    },
  });

  return (
    <span className="pf-tgs-check">
      <Button
        size="small"
        loading={check.isPending}
        onClick={() => {
          if (!check.isPending) check.mutate({ id: employeeId });
        }}
      >
        {t("admin.org.telegram.recheck")}
      </Button>
      <span className="pf-hint pf-tgs-result" role="status" aria-live="polite">
        {result ? <CheckResult result={result} time={format} /> : null}
      </span>
    </span>
  );
}

function CheckResult({
  result,
  time,
}: {
  result: TelegramCheckResult | "failed";
  time: ReturnType<typeof useFormat>;
}) {
  const { t } = useTranslation("modules");
  if (result === "failed") return <>{t("admin.org.telegram.result.temporary")}</>;
  if (result.delivered) {
    return (
      <>
        {t("admin.org.telegram.result.delivered", { time: time.date(result.checked_at, "time") })}
      </>
    );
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
      return null;
  }
}
