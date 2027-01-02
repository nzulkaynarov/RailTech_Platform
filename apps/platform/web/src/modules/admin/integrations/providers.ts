import type { AiModel } from "../../../shared/api/generated/model";

export const PROVIDERS = ["anthropic", "gemini", "openai"] as const;
export type Provider = (typeof PROVIDERS)[number];

export function isProvider(value: unknown): value is Provider {
  return (PROVIDERS as readonly unknown[]).includes(value);
}

/** Провайдеры, у которых есть роли, — в порядке первой роли. Ключ принадлежит провайдеру, роль лишь выбирает его. */
export function providerGroups(models: readonly AiModel[]): [Provider, AiModel[]][] {
  const groups = new Map<Provider, AiModel[]>();
  for (const model of models) {
    if (!isProvider(model.provider)) continue;
    const roles = groups.get(model.provider);
    if (roles) roles.push(model);
    else groups.set(model.provider, [model]);
  }
  return [...groups];
}

export type ProviderState = "key_rejected" | "problem" | "ok" | "unknown";

/** Всё решает CRM (`provider_problem`, `health`); здесь роли провайдера только сводятся в одну строку. */
export function providerState(roles: readonly AiModel[]): ProviderState {
  if (roles.some((role) => role.provider_problem === "key_rejected")) return "key_rejected";
  if (roles.some((role) => role.health === "problem")) return "problem";
  return roles.some((role) => role.health === "ok") ? "ok" : "unknown";
}
