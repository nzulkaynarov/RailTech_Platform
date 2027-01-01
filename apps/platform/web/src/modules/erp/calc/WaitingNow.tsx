import { Button } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../../shared/api/errors";
import type { CalcSheet, CalcWaiting } from "../../../shared/api/generated/model";
import { useRemindCalcWaiting } from "../../../shared/api/generated/platform-bff";
import { holderNames, unnamedOrNobody } from "../../../features/capabilities/holders";
import { useFormat } from "../../../shared/lib/useFormat";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { ageOf, canRemind } from "../../dashboard/queueModel";
import { calcRef, freeZones, useRefreshCalc } from "./api";
import { FreeZones, type Zone } from "./ZoneExecutors";

/**
 * «Сейчас ждём» (REQ-WAITING): какой шаг расчёта у других, у кого и с какого времени; «Напомнить» — та же кнопка и тот же
 * предел «раз в час на шаг», что у «Вы ждёте других» на «Главной». Показывается, пока ход не у ответственного заявки.
 * Зоны без исполнителя стоят здесь же со своим действием (ZONE-EXEC-1) — и тогда, когда ждать больше некого.
 */
export function WaitingNow({
  number,
  waiting,
  calc,
}: {
  number: string;
  waiting: CalcWaiting | null | undefined;
  /** Расчёт заявки (у карточки без расчёта его нет): зоны без исполнителя и их действия */
  calc?: { sheet: CalcSheet; onAssign: (zone: Zone) => void };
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
  const free = calc ? freeZones(calc.sheet) : [];
  const isFree = (zone: Zone) => free.some((z) => z.zone === zone);
  if (!waiting) {
    return calc && free.length ? (
      <section className="pf-card pf-waiting-now" aria-labelledby="pf-calc-waiting-title">
        <div className="pf-waiting-now-body">
          <h2 id="pf-calc-waiting-title" className="pf-card-title">
            {t("zoneExecutor.title")}
          </h2>
          <FreeZones {...calc} />
        </div>
      </section>
    ) : null;
  }
  const age = waiting.since ? ageOf(waiting.since, now) : null;
  const zones = waiting.missing_zones
    .filter((zone) => !isFree(zone))
    .map((zone) => t(`waiting.zone.${zone}`))
    .join(", ");
  // Свободную зону называет её строка ниже — держателей права здесь не повторяем
  const names = [
    ...waiting.holders
      .filter((h) => !isFree(h.zone))
      .map((h) => `${h.name ?? "—"} · ${t(`waiting.zone.${h.zone}`)}`),
    // Шаги без человека в ERP (резолюция, КП у директора): сервер называет тех, кто их решает (WAY-OUT)
    ...(waiting.who_can?.length ? [holderNames(t, waiting.who_can)] : []),
    ...(waiting.unnamed_holders === true ? [unnamedOrNobody(t, true)] : []),
  ];
  const canNudge = canRemind(
    {
      remindable: waiting.remindable,
      remind_available_at: waiting.remind_available_at ?? undefined,
    },
    now,
  );
  return (
    <section className="pf-card pf-waiting-now" aria-labelledby="pf-calc-waiting-title">
      <div className="pf-waiting-now-body">
        <h2 id="pf-calc-waiting-title" className="pf-card-title">
          {t("waiting.title")}: {t(`waiting.step.${waiting.step}`)}
        </h2>
        {names.map((line) => (
          <div key={line}>{line}</div>
        ))}
        {zones ? <p className="pf-hint">{t("waiting.noExecutor", { zones })}</p> : null}
        {calc ? <FreeZones {...calc} /> : null}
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
              ? t("waiting.nextAt", { time: format.date(waiting.remind_available_at, "time") })
              : null,
          ]
            .filter(Boolean)
            .join(" · ")}
        </p>
      </div>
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
    </section>
  );
}
