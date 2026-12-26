import { App, Button, Flex } from "antd";
import { useTranslation } from "react-i18next";
import { useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router";

import type { QueueItem } from "../../shared/api/generated/model";
import {
  useAcknowledgeLetter,
  useSetCalcZoneExecutor,
  useTakeCrmLead,
} from "../../shared/api/generated/platform-bff";
import { useReasonOf } from "../../shared/api/actionError";
import { useFormat } from "../../shared/lib/useFormat";
import { LinkButton } from "../../shared/ui/LinkButton";
import { StatusTag } from "../../shared/ui/StatusTag";
import { TestTag } from "../../shared/ui/TestTag";
import { canSee } from "../../app/access";
import { useAuth } from "../../app/auth/useAuth";
import { objectLink, routeTarget } from "../objectLinks";
import { findModule } from "../registry";
import { dueBadge, isUrgent } from "./queue";
import { takeLineText } from "../crm/common/TakeLine";
import { actionKeyOf, acquaintLetterId, quickActionOf } from "./queueModel";

/** Строки очереди и меню после быстрого действия перечитываются; источник строки сам погасит её. */
function useRefreshQueue(): () => void {
  const client = useQueryClient();
  return () => {
    void client.invalidateQueries({
      predicate: (query) => {
        const head = String(query.queryKey[0]);
        return (
          head.startsWith("/api/v1/queue") ||
          head.startsWith("/api/v1/menu-counters") ||
          head.startsWith("/api/v1/eds/letters") ||
          head.startsWith("/api/v1/erp/calc") ||
          head.startsWith("/api/v1/crm/")
        );
      },
    });
  };
}

/**
 * Строка «Что ждёт вас» (ГЛ-1): срок, заголовок, «Почему у вас: …» из факта источника и кнопка с названием действия.

 * Главная кнопка на экране одна (стандарт «одна главная кнопка»): её получает только первая срочная строка (`primary`).
 * Быстрое действие в самой строке — только простое («Ознакомлен», «Взять»); остальное открывает объект, где решение.
 */
export function QueueRow({ item, primary = false }: { item: QueueItem; primary?: boolean }) {
  const { t } = useTranslation(["modules", "ui", "leads"]);
  const format = useFormat();
  const { message } = App.useApp();
  const refresh = useRefreshQueue();
  const navigate = useNavigate();
  const acknowledge = useAcknowledgeLetter();
  const take = useTakeCrmLead();
  const takeCalc = useSetCalcZoneExecutor();
  const calcReason = useReasonOf("calc");
  const { me } = useAuth();
  // Объект, чей раздел сотруднику закрыт (клиент без «Клиентов»), не предлагаем открыть: кнопка вела бы на «Нет доступа» (G4)
  const target = routeTarget(item.object.path);
  const section = target
    ? findModule(target.module)?.sections.find((s) => s.key === target.section)
    : undefined;
  const openable = section === undefined || canSee(me, section.access);
  const quick = quickActionOf(item);
  const takeLine = takeLineText(t, item.take_notice, item.take_asks_phone);
  const actionKey = actionKeyOf(item);
  // Подпись кнопки — из i18n по виду строки; глагол BFF — запасной вариант для вида без ключа
  const action = actionKey
    ? t(`modules:dashboard.queue.actions.${actionKey}`)
    : (item.action_label ?? t("ui:open"));
  const badge = dueBadge(
    item,
    (key, options) => t(key, options),
    (value) => format.date(value, "short"),
  );
  const label = t("modules:dashboard.queue.openLabel", { action, title: item.title });
  const onSuccess = (text: string) => () => {
    void message.success(text);
    refresh();
  };
  const onError = () => {
    void message.error(t("modules:dashboard.queue.quick.failed"));
  };
  // Обе свободные зоны берутся по очереди тем же вызовом, что и в расчёте; отказ — словами, строки перечитываются
  const takeZones = async () => {
    try {
      for (const zone of item.take_zones ?? []) {
        await takeCalc.mutateAsync({
          number: encodeURIComponent(item.object.number),
          zone,
          data: {},
        });
      }
    } catch (error) {
      void message.error(calcReason(error));
      refresh();
      return;
    }
    onSuccess(t("modules:dashboard.queue.quick.takenCalc"))();
    void navigate(objectLink(item.object));
  };
  // Без `reason` (старый ответ BFF) строка «за {имя}» остаётся помеченной, как раньше
  const caption =
    !item.reason && item.on_behalf_of
      ? `${t("modules:dashboard.queue.onBehalf", { name: item.on_behalf_of.name })} · ${item.subtitle}`
      : item.subtitle;
  return (
    <li className="pf-queue-row">
      <StatusTag kind="due" status={item.due_label}>
        {badge.label}
      </StatusTag>
      <div className="pf-queue-body">
        <div className="pf-queue-title">
          {item.title} <TestTag value={item.object.is_test} />
        </div>
        {item.reason ? (
          <div className="pf-queue-why">
            <span className="pf-hint">{t("modules:dashboard.queue.why")}</span> {item.reason}
          </div>
        ) : null}
        {caption ? <div className="pf-hint">{caption}</div> : null}
        {quick === "take" && takeLine ? (
          <div className="pf-hint" data-testid="client-gets-queue">
            {takeLine}
          </div>
        ) : null}
      </div>
      {quick === "take_calc" ? (
        <Flex wrap gap="small">
          <Button
            type={primary && isUrgent(item) ? "primary" : "default"}
            aria-label={t("modules:dashboard.queue.openLabel", {
              action: t("modules:dashboard.queue.actions.take_calc"),
              title: item.title,
            })}
            loading={takeCalc.isPending}
            onClick={() => {
              void takeZones();
            }}
          >
            {t("modules:dashboard.queue.actions.take_calc")}
          </Button>
          {/* «Рассчитать» рядом с «Взять расчёт» читается как то же действие: здесь ссылка только открывает */}
          {openable ? (
            <LinkButton
              to={objectLink(item.object)}
              aria-label={t("modules:dashboard.queue.openLabel", {
                action: t("ui:open"),
                title: item.title,
              })}
            >
              {t("ui:open")}
            </LinkButton>
          ) : null}
        </Flex>
      ) : quick === "acknowledge" ? (
        <Button
          aria-label={label}
          loading={acknowledge.isPending}
          onClick={() => {
            acknowledge.mutate(
              { id: acquaintLetterId(item.id) },
              { onSuccess: onSuccess(t("modules:dashboard.queue.quick.acknowledged")), onError },
            );
          }}
        >
          {action}
        </Button>
      ) : quick === "take" ? (
        <Button
          aria-label={label}
          loading={take.isPending}
          onClick={() => {
            take.mutate(
              { lead: item.object.number },
              {
                onSuccess: () => {
                  onSuccess(t("modules:dashboard.queue.quick.taken"))();
                  // как «Взять» в «Лидах»: взяли — сразу в диалог с клиентом
                  void navigate(objectLink(item.object));
                },
                onError,
              },
            );
          }}
        >
          {action}
        </Button>
      ) : !openable ? null : (
        <LinkButton
          to={objectLink(item.object)}
          type={primary && isUrgent(item) ? "primary" : "default"}
          aria-label={label}
        >
          {action}
        </LinkButton>
      )}
    </li>
  );
}
