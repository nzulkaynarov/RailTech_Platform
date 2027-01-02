import { Button } from "antd";
import { useTranslation } from "react-i18next";

import type { AiModel } from "../../../shared/api/generated/model";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { KeyForm } from "./HealthParts";
import { Masked } from "./parts";
import { type Provider, providerGroups, providerState } from "./providers";

/** Откуда ключ: маска, «из настроек сервера», «не менялся»; у ролей по-разному — так и сказано. */
function KeySource({ roles }: { roles: readonly AiModel[] }) {
  const { t } = useTranslation("integrations");
  const [first] = roles;
  if (!first) return null;
  // «Не менялся из Платформы» и «из настроек сервера» — один и тот же ключ сервера, а не разные.
  const typed = roles.filter((role) => role.key_source === "crm");
  if (typed.length === 0) {
    const known = roles.some((role) => role.key_source === "env");
    return <>{t(known ? "models.key.env" : "models.key.unknown")}</>;
  }
  if (typed.length < roles.length || typed.some((role) => role.key_last4 !== first.key_last4)) {
    return <>{t("models.providers.mixed")}</>;
  }
  return (
    <>
      <Masked configured last4={first.key_last4} /> {t("models.key.crm")}
    </>
  );
}

const TAG_STATUS = { key_rejected: "problem", problem: "problem", ok: "ok", unknown: "unknown" };

/**
 * «Ключи провайдеров»: один провайдер — одна строка и одна кнопка. Ключ вводится один раз и ложится на все роли
 * провайдера (или ни на одну); доступно в любом состоянии, не только когда ключ уже отклонён.
 */
export function ProviderKeys({
  models,
  editable,
  open,
  onToggle,
}: {
  models: readonly AiModel[];
  editable: boolean;
  open: Provider | null;
  onToggle: (provider: Provider | null) => void;
}) {
  const { t } = useTranslation("integrations");
  const groups = providerGroups(models);
  if (groups.length === 0) return null;
  return (
    <section className="pf-int-form" aria-labelledby="pf-int-providers">
      <h4 className="pf-int-panel-title" id="pf-int-providers">
        {t("models.providers.title")}
      </h4>
      <p className="pf-int-sub">{t("models.providers.hint")}</p>
      <ul className="pf-int-list" aria-labelledby="pf-int-providers">
        {groups.map(([provider, roles]) => {
          const name = t(`models.provider.${provider}`);
          const state = providerState(roles);
          return (
            <li key={provider} data-provider={provider}>
              <div className="pf-int-item-head">
                <span className="pf-int-item-title">{name}</span>
                <StatusTag kind="modelHealth" status={TAG_STATUS[state]}>
                  {t(`models.providers.state.${state}`)}
                </StatusTag>
              </div>
              <p className="pf-int-sub">
                {t("models.key.label")} <KeySource roles={roles} />
              </p>
              <p className="pf-int-sub">
                {t("models.providers.roles", {
                  roles: roles
                    .map((role) => t(`models.alias.${role.alias}`, { defaultValue: role.alias }))
                    .join(", "),
                })}
              </p>
              {editable ? (
                <div className="pf-int-row">
                  <Button
                    type={state === "key_rejected" ? "primary" : "default"}
                    aria-expanded={open === provider}
                    aria-label={t("models.providers.changeAria", { provider: name })}
                    onClick={() => {
                      onToggle(open === provider ? null : provider);
                    }}
                  >
                    {t("models.providers.change")}
                  </Button>
                </div>
              ) : null}
              {editable && open === provider && roles.some((role) => role.api_base) ? (
                <p className="pf-int-sub">
                  {t("models.providers.dropsAddress", {
                    roles: roles
                      .filter((role) => role.api_base)
                      .map((role) => t(`models.alias.${role.alias}`, { defaultValue: role.alias }))
                      .join(", "),
                  })}
                </p>
              ) : null}
              {editable && open === provider ? (
                <KeyForm
                  provider={provider}
                  onDone={() => {
                    onToggle(null);
                  }}
                />
              ) : null}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
