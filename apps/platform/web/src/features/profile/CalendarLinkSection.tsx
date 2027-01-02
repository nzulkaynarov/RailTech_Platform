import { useQueryClient } from "@tanstack/react-query";
import { Alert, App, Button, Input, type InputRef, Popconfirm, Space } from "antd";
import { useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  getGetCalendarLinkQueryKey,
  useGetCalendarLink,
  useIssueCalendarLink,
} from "../../shared/api/generated/platform-bff";
import { useCopyText } from "../../shared/lib/useCopyText";
import { useFormat } from "../../shared/lib/useFormat";
import { ActionRow, FormField } from "../../shared/ui/FormParts";
import { Section } from "./Section";

/**
 * Ссылка на личный календарь: подписка в календарном приложении (Яндекс, Google, Outlook) показывает сроки сотрудника
 * из «Моих задач» — названия и даты, без сумм. Секрет виден один раз, при выдаче: BFF хранит только хеш. «Сменить
 * ссылку» гасит прежнюю. Сроки обновляются, когда сотрудник работает в Платформе (снимок очереди).
 */
export function CalendarLinkSection() {
  const { t } = useTranslation("profile");
  const { date } = useFormat();
  const { message } = App.useApp();
  const queryClient = useQueryClient();
  const status = useGetCalendarLink();
  const [fresh, setFresh] = useState<string | null>(null);
  const fieldId = useId();
  const field = useRef<InputRef>(null);
  const copyText = useCopyText();
  const issue = useIssueCalendarLink({
    mutation: {
      onSuccess: (result) => {
        setFresh(result.url);
        void queryClient.invalidateQueries({ queryKey: getGetCalendarLinkQueryKey() });
      },
    },
  });
  const active = status.data?.active ?? false;

  const copy = () => {
    if (fresh) {
      void copyText(fresh, field.current).then((ok) => {
        if (ok) void message.success(t("calendarLink.copied"));
      });
    }
  };

  // Кнопки обычные: главная на «Профиле» одна — «Включить» вход с кодом (ui-standard, одна главная на экран).
  return (
    <Section
      title={t("calendarLink.title")}
      lead={t("calendarLink.lead")}
      testId="profile-calendar-link"
    >
      {fresh ? (
        <div className="pf-profile-link">
          <FormField id={fieldId} label={t("calendarLink.field")} hint={t("calendarLink.once")}>
            <Space.Compact>
              <Input id={fieldId} ref={field} readOnly value={fresh} className="pf-num" />
              <Button onClick={copy}>{t("calendarLink.copy")}</Button>
            </Space.Compact>
          </FormField>
        </div>
      ) : active ? (
        <p>
          {t("calendarLink.active", {
            date: status.data?.issued_at ? date(status.data.issued_at) : "",
          })}
        </p>
      ) : (
        <p>{t("calendarLink.none")}</p>
      )}
      {issue.isError ? (
        <Alert type="error" showIcon role="alert" message={t("calendarLink.error")} />
      ) : null}
      <div className="pf-profile-action">
        <ActionRow>
          {active || fresh ? (
            <Popconfirm
              title={t("calendarLink.rotateTitle")}
              okText={t("calendarLink.rotate")}
              cancelText={t("calendarLink.cancel")}
              onConfirm={() => {
                issue.mutate();
              }}
            >
              <Button loading={issue.isPending}>{t("calendarLink.rotate")}</Button>
            </Popconfirm>
          ) : (
            <Button
              loading={issue.isPending}
              disabled={status.isPending}
              onClick={() => {
                issue.mutate();
              }}
            >
              {t("calendarLink.get")}
            </Button>
          )}
        </ActionRow>
        <p className="pf-hint">{t("calendarLink.refreshHint")}</p>
      </div>
    </Section>
  );
}
