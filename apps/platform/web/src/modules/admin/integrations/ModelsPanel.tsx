import { Alert, Button, Input, Select } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router";

import type { AiModel, AiModelChange } from "../../../shared/api/generated/model";
import {
  useChangeAiModel,
  useListAiModels,
  useResetAiModel,
  useTestAiModel,
} from "../../../shared/api/generated/platform-bff";
import { useFormat } from "../../../shared/lib/useFormat";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { hasFailedField } from "./errors";
import { TechnicalDetails } from "./HealthParts";
import { bareModelName } from "./modelName";
import { ActionForm, ErrorNote, Field, Masked, PanelState, PanelTitle } from "./parts";
import { useRefreshIntegrations } from "./refresh";
import { ExternalLinks } from "./OpenLinks";
import { ProviderKeys } from "./ProviderKeys";
import { isProvider, type Provider, PROVIDERS } from "./providers";
import { modelProviderLinks } from "./serviceLinks";

function ChangeResult({ result }: { result: AiModelChange }) {
  const { t } = useTranslation("integrations");
  return (
    <div className="pf-int-form">
      <Alert
        type="success"
        showIcon
        role="status"
        message={t("models.change.done", { model: `${result.provider} · ${result.model}` })}
        description={t(`models.keySource.${result.key_source}`)}
      />
      {result.reindex_required ? (
        <Alert type="info" showIcon role="status" message={t("models.change.reindex")} />
      ) : null}
      {result.quality_check_recommended ? (
        <Alert type="info" showIcon role="status" message={t("models.change.quality")} />
      ) : null}
    </div>
  );
}

function ChangeForm({
  model,
  onDone,
  onProviderKey,
}: {
  model: AiModel;
  onDone: () => void;
  onProviderKey: (provider: Provider) => void;
}) {
  const { t } = useTranslation("integrations");
  const refresh = useRefreshIntegrations();
  const [provider, setProvider] = useState<Provider>(
    isProvider(model.provider) ? model.provider : "anthropic",
  );
  // Провайдер роли на момент открытия формы: после смены строка уже покажет новый.
  const [before] = useState(model.provider);
  const [ownKey, setOwnKey] = useState(false);
  const moved = provider !== before;
  // Имя у провайдера без префикса «провайдер/»: в поле не показываем то, что CRM пришлось бы нормализовать.
  const [name, setName] = useState(bareModelName(model.provider, model.model));
  const [apiKey, setApiKey] = useState("");
  const [apiBase, setApiBase] = useState("");
  const change = useChangeAiModel({
    mutation: {
      onSuccess: () => {
        refresh();
      },
    },
  });
  const id = `model-${model.alias}`;
  // Другому провайдеру без ключа на сервере нужен свой — поле раскрывается само.
  const keyOpen = ownKey || hasFailedField(change.error, "api_key");
  // Поля, названные в 422: подсвечиваем и связываем с текстом ошибки (`${id}-error`), чтобы скринридер его прочёл.
  const failed = (field: string, hint: string) =>
    hasFailedField(change.error, field)
      ? {
          status: "error" as const,
          "aria-invalid": true,
          "aria-describedby": `${id}-${hint}-hint ${id}-error`,
        }
      : {};
  return (
    <div className="pf-int-form">
      <ActionForm
        id={id}
        title={t("models.change.title", {
          alias: t(`models.alias.${model.alias}`, { defaultValue: model.alias }),
        })}
        submitLabel={t("models.change.submit")}
        pending={change.isPending}
        error={change.error}
        invalid={name.trim() === "" || (apiKey !== "" && apiKey.length < 8)}
        consequence={[
          t("models.change.step1"),
          apiKey
            ? t("models.change.step2Key")
            : moved
              ? t("models.change.step2Moved", { vendor: t(`models.provider.${provider}`) })
              : t("models.change.step2Keep"),
          t("models.change.step3"),
        ]}
        onCancel={onDone}
        onSubmit={(password) => {
          change.mutate({
            alias: model.alias,
            data: {
              provider,
              model: name.trim(),
              ...(apiKey ? { api_key: apiKey } : {}),
              ...(apiBase.trim() ? { api_base: apiBase.trim() } : {}),
              password,
            },
          });
        }}
      >
        <Field id={`${id}-provider`} label={t("models.change.provider")}>
          <Select
            id={`${id}-provider`}
            value={provider}
            options={PROVIDERS.map((value) => ({ value, label: t(`models.provider.${value}`) }))}
            onChange={setProvider}
          />
        </Field>
        <Field
          id={`${id}-name`}
          label={t("models.change.model")}
          hint={t("models.change.modelHint", {
            provider,
            example: t(`models.change.example.${provider}`),
          })}
        >
          <Input
            id={`${id}-name`}
            value={name}
            autoComplete="off"
            {...failed("model", "name")}
            onChange={(event) => {
              setName(event.target.value);
            }}
          />
        </Field>
        <div className="pf-int-field">
          <p className="pf-int-sub">{t("models.change.keyAbove")}</p>
          <div>
            <Button
              type="link"
              size="small"
              className="pf-health-tech-toggle"
              aria-expanded={keyOpen}
              onClick={() => {
                setOwnKey(!keyOpen);
                if (keyOpen) setApiKey("");
              }}
            >
              {t("models.change.ownKey")}
            </Button>
          </div>
        </div>
        {keyOpen ? (
          <Field
            id={`${id}-key`}
            label={t("models.change.key")}
            hint={t(moved ? "models.change.keyHintMoved" : "models.change.keyHint")}
          >
            <Input
              id={`${id}-key`}
              type="password"
              autoComplete="off"
              value={apiKey}
              {...failed("api_key", "key")}
              onChange={(event) => {
                setApiKey(event.target.value);
              }}
            />
          </Field>
        ) : null}
        <Field id={`${id}-base`} label={t("models.change.base")} hint={t("models.change.baseHint")}>
          <Input
            id={`${id}-base`}
            value={apiBase}
            autoComplete="off"
            {...failed("api_base", "base")}
            onChange={(event) => {
              setApiBase(event.target.value);
            }}
          />
        </Field>
      </ActionForm>
      {change.data ? <ChangeResult result={change.data} /> : null}
      {change.data?.key_source === "env" &&
      change.data.provider !== before &&
      isProvider(change.data.provider) ? (
        <div className="pf-int-row">
          <Button
            onClick={() => {
              onProviderKey(provider);
            }}
          >
            {t("models.providers.changeAria", { provider: t(`models.provider.${provider}`) })}
          </Button>
        </div>
      ) : null}
    </div>
  );
}

function ResetForm({ model, onDone }: { model: AiModel; onDone: () => void }) {
  const { t } = useTranslation("integrations");
  const refresh = useRefreshIntegrations();
  const reset = useResetAiModel({
    mutation: {
      onSuccess: () => {
        refresh();
      },
    },
  });
  return (
    <div className="pf-int-form">
      <ActionForm
        id={`model-reset-${model.alias}`}
        title={t("models.reset.title", {
          alias: t(`models.alias.${model.alias}`, { defaultValue: model.alias }),
        })}
        submitLabel={t("models.reset.submit")}
        danger
        pending={reset.isPending}
        error={reset.error}
        consequence={[t("models.reset.step1"), t("models.reset.step2"), t("models.reset.step3")]}
        onCancel={onDone}
        onSubmit={(password) => {
          reset.mutate({ alias: model.alias, data: { password } });
        }}
      />
      {reset.data ? <ChangeResult result={reset.data} /> : null}
    </div>
  );
}

function ModelRow({
  model,
  editable,
  onProviderKey,
}: {
  model: AiModel;
  editable: boolean;
  onProviderKey: (provider: Provider) => void;
}) {
  const { t } = useTranslation("integrations");
  const { date, money, dash } = useFormat();
  const refresh = useRefreshIntegrations();
  const [form, setForm] = useState<"test" | "change" | "reset" | null>(null);
  const test = useTestAiModel({
    mutation: {
      onSuccess: () => {
        refresh();
      },
    },
  });
  const title = t(`models.alias.${model.alias}`, { defaultValue: model.alias });
  return (
    <li>
      <div className="pf-int-item-head">
        <span className="pf-int-item-title">{title}</span>
        <StatusTag kind="modelHealth" status={model.health}>
          {t(
            model.check_stale && model.health === "unknown"
              ? "models.health.stale"
              : `models.health.${model.health}`,
          )}
        </StatusTag>
      </div>
      <p className="pf-int-sub">
        {model.provider
          ? `${model.provider} · ${bareModelName(model.provider, model.model) || "—"}`
          : dash}
        {" · "}
        {t("models.today", {
          amount: money(model.today_usd, { currency: "USD", fractionDigits: 2 }),
        })}
      </p>
      {model.health === "problem" ? (
        <p className="pf-int-sub">
          {model.provider_problem
            ? t(`models.problem.${model.provider_problem}`)
            : t("health.model.problem", { alias: title })}
        </p>
      ) : null}
      {model.health_detail ? (
        <TechnicalDetails
          lines={[model.health_detail]}
          context={{ services: title, state: t("models.health.problem"), since: "" }}
        />
      ) : null}
      <p className="pf-int-sub">
        {t("models.key.label")}{" "}
        {model.key_source === "crm" ? (
          <>
            <Masked configured last4={model.key_last4} /> {t("models.key.crm")}
          </>
        ) : (
          t(model.key_source === "env" ? "models.key.env" : "models.key.unknown")
        )}
      </p>
      <p className="pf-int-sub">
        {model.checked_at
          ? t("models.checkedAt", { date: date(model.checked_at, "datetime") })
          : t("models.neverChecked")}
      </p>
      {editable ? (
        <div className="pf-int-row">
          <Button
            size="small"
            aria-label={t("models.test.aria", { alias: title })}
            aria-expanded={form === "test"}
            onClick={() => {
              setForm(form === "test" ? null : "test");
            }}
          >
            {t("common.check")}
          </Button>
          <Button
            size="small"
            aria-expanded={form === "change"}
            aria-label={t("models.change.aria", { alias: title })}
            onClick={() => {
              setForm(form === "change" ? null : "change");
            }}
          >
            {t("models.change.button")}
          </Button>
          <Button
            size="small"
            danger
            aria-expanded={form === "reset"}
            aria-label={t("models.reset.aria", { alias: title })}
            onClick={() => {
              setForm(form === "reset" ? null : "reset");
            }}
          >
            {t("models.reset.button")}
          </Button>
        </div>
      ) : null}
      {test.data ? (
        <Alert
          type={test.data.ok ? "success" : "error"}
          showIcon
          role="status"
          message={t(test.data.ok ? "models.test.ok" : "models.test.fail", { alias: title })}
          description={[
            t("models.test.latency", { ms: test.data.latency_ms }),
            test.data.cost_usd !== null
              ? t("models.test.cost", {
                  amount: money(test.data.cost_usd, { currency: "USD", fractionDigits: 4 }),
                })
              : null,
          ]
            .filter(Boolean)
            .join(" · ")}
        />
      ) : null}
      {test.data?.detail ? (
        <TechnicalDetails
          lines={[test.data.detail]}
          context={{ services: title, state: t("models.test.fail", { alias: title }), since: "" }}
        />
      ) : null}
      <ErrorNote error={test.error} />
      {form === "test" ? (
        <ActionForm
          id={`model-test-${model.alias}`}
          title={t("models.test.confirm.title", { alias: title })}
          submitLabel={t("models.test.confirm.submit")}
          needsPassword={false}
          pending={test.isPending}
          error={null}
          consequence={[t("models.test.confirm.step1"), t("models.test.confirm.step2")]}
          onCancel={() => {
            setForm(null);
          }}
          onSubmit={() => {
            test.mutate(
              { alias: model.alias },
              {
                onSettled: () => {
                  setForm(null);
                },
              },
            );
          }}
        />
      ) : null}
      {form === "change" ? (
        <ChangeForm
          model={model}
          onDone={() => {
            setForm(null);
          }}
          onProviderKey={onProviderKey}
        />
      ) : null}
      {form === "reset" ? (
        <ResetForm
          model={model}
          onDone={() => {
            setForm(null);
          }}
        />
      ) : null}
    </li>
  );
}

/**
 * Карточка «Модели ИИ»: сначала ключи провайдеров (один провайдер — один ключ), затем роли — провайдер и модель,
 * «Проверить», «Сменить», «Сбросить». `?key=<провайдер>` открывает форму ключа сразу.
 */
export function ModelsPanel({ editable }: { editable: boolean }) {
  const { t } = useTranslation("integrations");
  const query = useListAiModels();
  const [params] = useSearchParams();
  const asked = params.get("key");
  const [keyFor, setKeyFor] = useState<Provider | null>(isProvider(asked) ? asked : null);
  const openProviderKey = (provider: Provider) => {
    setKeyFor(provider);
    document.getElementById("pf-int-providers")?.scrollIntoView({ block: "start" });
  };
  return (
    <div className="pf-panel-stack">
      <PanelTitle>{t("cards.models.title")}</PanelTitle>
      {editable ? null : (
        <p className="pf-hint" style={{ margin: 0 }}>
          {t("common.readOnly")}
        </p>
      )}
      <PanelState query={query}>
        {(list) =>
          list.items.length === 0 ? (
            <p className="pf-hint" style={{ margin: 0 }}>
              {t("models.empty")}
            </p>
          ) : (
            <>
              <ExternalLinks links={modelProviderLinks(list.items.map((m) => m.provider))} />
              <ProviderKeys
                models={list.items}
                editable={editable}
                open={keyFor}
                onToggle={setKeyFor}
              />
              <h4 className="pf-int-panel-title">{t("models.rolesTitle")}</h4>
              <ul className="pf-int-list" aria-label={t("cards.models.title")}>
                {list.items.map((model) => (
                  <ModelRow
                    key={model.alias}
                    model={model}
                    editable={editable}
                    onProviderKey={openProviderKey}
                  />
                ))}
              </ul>
            </>
          )
        }
      </PanelState>
    </div>
  );
}
