import type { TextAreaRef } from "antd/es/input/TextArea";
import { Alert, App, Button, Input } from "antd";
import { useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import type {
  ServiceAction,
  ServiceGroup,
  ServiceOwner,
  ServiceState,
} from "../../../shared/api/generated/model";
import {
  useChangeProviderKey,
  useListAiModels,
  useListExternalServices,
} from "../../../shared/api/generated/platform-bff";
import { useCopyText } from "../../../shared/lib/useCopyText";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { mailtoLink, telegramShareLink } from "./copy";
import { ActionForm, Field, PanelState } from "./parts";
import { useRefreshIntegrations } from "./refresh";
import { SwitchForm } from "./SwitchForm";

export function StateTag({ state }: { state: ServiceState }) {
  const { t } = useTranslation("integrations");
  return (
    <StatusTag kind="service" status={state}>
      {t(`health.state.${state}`)}
    </StatusTag>
  );
}

/** «Кто исправляет: …» — одна строка, слово из словаря; без владельца (исправлять нечего) строки нет. */
export function OwnerLine({
  owner,
  action,
}: {
  owner: ServiceOwner | null;
  action?: ServiceAction | null;
}) {
  const { t } = useTranslation("integrations");
  if (owner === null) return null;
  // Ключ вводит администратор, а ключ и оплата — у владельца компании
  const key = owner === "owner" && action === "enter_key" ? "ownerKey" : owner;
  return (
    <span>
      <span className="pf-health-label">{t("health.ownerLabel")}:</span> {t(`health.owner.${key}`)}
    </span>
  );
}

/**
 * «Технические подробности»: сырой ответ провайдера или сервиса. Свёрнуты по умолчанию — человеку нужны причина, срок и
 * действие, а не текст исключения; поддержке — «Скопировать для поддержки». Секреты маскирует CRM до того, как текст
 * доходит сюда.
 */
export function TechnicalDetails({
  lines,
  context,
}: {
  lines: readonly string[];
  /** Что приложить к тексту для поддержки: сервисы, состояние, «с …» */
  context: { services: string; state: string; since: string };
}) {
  const { t } = useTranslation("integrations");
  const { message } = App.useApp();
  const [open, setOpen] = useState(false);
  const regionId = useId();
  const copyText = useCopyText();
  if (lines.length === 0) return null;
  const details = lines.join("\n");
  const support = t("health.technical.support", { ...context, details });
  return (
    <div className="pf-health-tech">
      <Button
        type="link"
        size="small"
        className="pf-health-tech-toggle"
        aria-expanded={open}
        aria-controls={open ? regionId : undefined}
        onClick={() => {
          setOpen(!open);
        }}
      >
        {t("health.technical.summary")}
      </Button>
      {open ? (
        <div id={regionId} className="pf-health-tech-body">
          <pre className="pf-health-pre" tabIndex={0}>
            {details}
          </pre>
          <div className="pf-int-row">
            <Button
              size="small"
              onClick={() => {
                void copyText(support).then((ok) => {
                  if (ok) void message.success(t("health.technical.copied"));
                });
              }}
            >
              {t("health.technical.copy")}
            </Button>
          </div>
        </div>
      ) : null}
    </div>
  );
}

/**
 * Готовый текст владельцу или хостингу: «Скопировать» и ссылки в почту и Telegram. Платформа ничего не отправляет —
 * сообщение составляет и отправляет сам сотрудник.
 */
export function WriteBox({
  who,
  text,
  headline,
}: {
  who: "owner" | "hosting";
  text: string;
  headline: string;
}) {
  const { t } = useTranslation("integrations");
  const { message } = App.useApp();
  const id = useId();
  const copyText = useCopyText();
  const field = useRef<TextAreaRef>(null);
  return (
    <div
      className="pf-health-write"
      role="group"
      aria-label={t("health.write.title", { who: t(`health.write.who.${who}`) })}
    >
      <label htmlFor={id} className="pf-health-label">
        {t("health.write.label")}
      </label>
      <Input.TextArea
        id={id}
        ref={field}
        value={text}
        readOnly
        autoSize={{ minRows: 3, maxRows: 8 }}
      />
      <div className="pf-int-row">
        <Button
          onClick={() => {
            void copyText(text, field.current?.resizableTextArea?.textArea).then((ok) => {
              if (ok) void message.success(t("health.write.copied"));
            });
          }}
        >
          {t("health.write.copy")}
        </Button>
        <Button href={mailtoLink(t("health.write.mailSubject", { headline }), text)}>
          {t("health.write.mail")}
        </Button>
        <Button href={telegramShareLink(text)} target="_blank" rel="noopener noreferrer">
          {t("health.write.telegram")}
        </Button>
      </div>
      <p className="pf-hint" style={{ margin: 0 }}>
        {t("health.write.note")}
      </p>
    </div>
  );
}

/**
 * «Ввести новый ключ» прямо в строке: один ключ ложится на все роли провайдера (сохраняется зашифрованным и не
 * показывается), затем сразу проверяем провайдера. Пароль администратора — как везде, где меняются секреты.
 */
export function KeyForm({ group, onDone }: { group: ServiceGroup; onDone: () => void }) {
  const { t } = useTranslation("integrations");
  const refresh = useRefreshIntegrations();
  const vendorKey = group.service_keys.find((key) => key.startsWith("vendor."));
  const provider = (vendorKey?.slice("vendor.".length) ?? "") as "anthropic" | "gemini" | "openai";
  const models = useListAiModels();
  const change = useChangeProviderKey();
  const [key, setKey] = useState("");
  const [done, setDone] = useState<string[] | null>(null);
  const roles = (models.data?.items ?? []).filter((model) => model.provider === provider);
  const roleNames = roles.map((model) =>
    t(`models.alias.${model.alias}`, { defaultValue: model.alias }),
  );
  return (
    <PanelState query={models}>
      {() =>
        roles.length === 0 ? (
          <Alert type="info" showIcon message={t("health.key.noRoles")} />
        ) : done ? (
          <Alert
            type="success"
            showIcon
            role="status"
            message={t("health.key.done", { roles: done.join(", ") })}
          />
        ) : (
          <ActionForm
            id={`key-${group.id}`}
            title={t("health.key.title", {
              vendor: t(`models.provider.${provider}`, { defaultValue: provider }),
            })}
            submitLabel={t("health.key.submit")}
            pending={change.isPending}
            error={change.error}
            invalid={key.length < 8}
            consequence={[t("health.key.step1"), t("health.key.step2"), t("health.key.step3")]}
            onCancel={onDone}
            onSubmit={(password) => {
              // Одна операция CRM: один пароль, все роли провайдера или ни одной (без частичного применения)
              change.mutate(
                { provider, data: { api_key: key, password } },
                {
                  onSuccess: (result) => {
                    setDone(
                      result.roles.map((role) =>
                        t(`models.alias.${role.alias}`, { defaultValue: role.alias }),
                      ),
                    );
                    setKey("");
                    refresh();
                  },
                },
              );
            }}
          >
            <Field
              id={`key-${group.id}-value`}
              label={t("health.key.label")}
              hint={t("health.key.hint", { roles: roleNames.join(", ") })}
            >
              <Input
                id={`key-${group.id}-value`}
                type="password"
                autoComplete="off"
                value={key}
                onChange={(event) => {
                  setKey(event.target.value);
                }}
              />
            </Field>
          </ActionForm>
        )
      }
    </PanelState>
  );
}

/** «Выключить провайдера»: та же форма с паролем и блоком «Что произойдёт», что в карточке «Внешние сервисы». */
export function ProviderSwitch({ group, onDone }: { group: ServiceGroup; onDone: () => void }) {
  const list = useListExternalServices();
  const vendorKey =
    group.service_keys.find((key) => key.startsWith("vendor.")) ?? group.service_keys[0];
  return (
    <PanelState query={list}>
      {(data) => {
        const service = data.items.find((item) => item.key === vendorKey);
        return service ? <SwitchForm service={service} onDone={onDone} /> : null;
      }}
    </PanelState>
  );
}
