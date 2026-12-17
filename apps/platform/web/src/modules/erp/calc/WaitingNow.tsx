import { Button, Flex } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../../shared/api/errors";
import type { CalcWaiting } from "../../../shared/api/generated/model";
import { useRemindCalcWaiting } from "../../../shared/api/generated/platform-bff";
import { useFormat } from "../../../shared/lib/useFormat";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { ageOf, canRemind } from "../../dashboard/queueModel";
import { calcRef, useRefreshCalc } from "./api";

/**
 * «Сейчас ждём» (REQ-WAITING): какой шаг расчёта у других, у кого и с какого времени; «Напомнить» — та же кнопка и тот же
 * предел «раз в час на шаг», что у «Вы ждёте других» на «Главной». Показывается, пока ход не у ответственного заявки.
 */
export function WaitingNow({
  number,
  waiting,
}: {
  number: string;
  waiting: CalcWaiting | null | undefined;
}) {
  const { t } = useTranslation("calc");
  const { t: tm } = useTranslation("modules");
  const notify = useNotify();
  const format = useFormat();
  const refresh = useRefreshCalc();
  const [now] = useState(() => Date.now());
  const remind = useRemindCalcWaiting({
    mutation: {
      onSuccess: () => {
        notify.success(tm("dashboard.queue.waiting.reminded"));
      },
      onError: (failure) => {
        notify.warning(
          failure instanceof ApiError && failure.status === 429
            ? tm("dashboard.queue.waiting.again")
            : tm("dashboard.queue.waiting.failed"),
        );
      },
      onSettled: refresh,
    },
  });
  if (!waiting) return null;
  const age = waiting.since ? ageOf(waiting.since, now) : null;
  const zones = waiting.missing_zones.map((zone) => t(`waiting.zone.${zone}`)).join(", ");
  const names = [
    ...waiting.holders.map((h) => `${h.name ?? "—"} · ${t(`waiting.zone.${h.zone}`)}`),
    // Шаги без человека в ERP (резолюция, КП у директора): сервер называет тех, кто их решает (WAY-OUT)
    ...(waiting.who_can ?? []).map((p) => (p.position ? `${p.name} · ${p.position}` : p.name)),
  ];
  const canNudge = canRemind(
    {
      remindable: waiting.remindable,
      remind_available_at: waiting.remind_available_at ?? undefined,
    },
    now,
  );
  return (
    <Flex
      component="section"
      className="pf-card"
      wrap="wrap"
      align="center"
      justify="space-between"
      gap="middle"
      aria-labelledby="pf-calc-waiting-title"
    >
      <Flex vertical flex="1 1 16rem">
        <h2 id="pf-calc-waiting-title" className="pf-card-title">
          {t("waiting.title")}: {t(`waiting.step.${waiting.step}`)}
        </h2>
        {names.map((line) => (
          <div key={line}>{line}</div>
        ))}
        {zones ? <p className="pf-hint">{t("waiting.noExecutor", { zones })}</p> : null}
        <p className="pf-hint">
          {[
            age && waiting.since
              ? t("waiting.since", {
                  age: tm(`dashboard.queue.waiting.age.${age.unit}`, { count: age.count }),
                  date: format.date(waiting.since, "short"),
                })
              : null,
            waiting.last_reminded_at
              ? t("waiting.lastReminded", { when: format.rowTime(waiting.last_reminded_at) })
              : null,
            waiting.remind_available_at && !canNudge
              ? t("waiting.nextAt", { time: format.rowTime(waiting.remind_available_at) })
              : null,
          ]
            .filter(Boolean)
            .join(" · ")}
        </p>
      </Flex>
      {waiting.remindable ? (
        <Button
          disabled={!canNudge}
          loading={remind.isPending}
          onClick={() => {
            remind.mutate({ number: calcRef(number) });
          }}
        >
          {tm("dashboard.queue.waiting.remind")}
        </Button>
      ) : null}
    </Flex>
  );
}
