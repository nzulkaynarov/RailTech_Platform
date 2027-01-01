import type {
  SetupChecklist,
  SetupStepState,
  SetupWizard,
  SetupWizardStepKey,
} from "../shared/api/generated/model";
import { overview } from "./adminIntegrations";
import { readIntegrations } from "./fixtures/integrations";
import { isPlatformOwner, readEmployees } from "./fixtures/employees";
import { computeAccess, readRoles, rolesOf } from "./fixtures/roles";
import { buildMe, readSession } from "./mockSession";
import { hasAuthorities } from "./signing";

/** Разделы, без полного уровня в которых шаг не сделать: те же охранники, что в BFF (`api/setup_wizard.py`). */
const NEEDS: Record<Exclude<SetupWizardStepKey, "admin">, readonly string[]> = {
  erp: ["admin", "admin.system"],
  company: ["admin"],
  bank: ["company.settings"],
  cabinet: ["admin"],
  bot: ["admin", "admin.system"],
  mail: ["admin", "admin.system"],
  models: ["admin", "admin.system"],
  first_employee: ["admin"],
  signing: ["eds.signing.manage"],
};

const CARD: Partial<Record<SetupWizardStepKey, string>> = {
  erp: "erp",
  bot: "telegram",
  mail: "mail",
  models: "models",
};

const NEEDS_OF: Partial<Record<SetupWizardStepKey, readonly string[]>> = NEEDS;

/**
 * Кто может (как CRM `/team/holders`): действующие с этим разделом на изменение, кроме самого спрашивающего и
 * администратора Платформы; назвать некого, а он есть — `unnamed_holders` (WHO-CAN-TRUE-1).
 */
function holdersOf(resource: string, asker: string | undefined) {
  const roles = readRoles();
  const others = readEmployees().filter(
    (e) => e.id !== asker && e.status === "active" && !e.is_service,
  );
  const holding = others.filter(
    (e) => computeAccess(rolesOf(e.role_ids, roles)).resources[resource] === "full",
  );
  const named = holding.filter((e) => !isPlatformOwner(e)).map((e) => ({ name: e.name }));
  return { who_can: named, unnamed_holders: named.length === 0 && holding.some(isPlatformOwner) };
}

/** Мастер глазами вошедшего: как `wizard` BFF. */
export function wizardOf(
  checklist: Omit<SetupChecklist, "wizard">,
  cabinetUrl: string | null,
): SetupWizard {
  const session = readSession();
  const held = (session ? buildMe(session)?.resources : undefined) ?? {};
  const full = (resource: string) => held[resource] === "full";
  const cards = overview(readIntegrations()).cards;
  const company = checklist.company;
  const state = (done: boolean | null): SetupStepState =>
    done === null ? "unknown" : done ? "done" : "todo";
  const states: Partial<Record<SetupWizardStepKey, SetupStepState>> = {
    admin: "done",
    ...Object.fromEntries(checklist.steps.map((step) => [step.key, step.state])),
    company: state(company === null ? null : !company.required),
    bank: state(company === null ? null : !company.required && company.bank_details_ready),
    cabinet: state(Boolean(cabinetUrl)),
    ...(full("eds.signing.manage") ? { signing: state(hasAuthorities()) } : {}),
  };
  const order: readonly SetupWizardStepKey[] = [
    "admin",
    "erp",
    "company",
    "bank",
    "cabinet",
    "bot",
    "mail",
    "models",
    "first_employee",
    "signing",
  ];
  const steps = order.flatMap((key) => {
    const value = states[key];
    if (value === undefined) return [];
    const allowed = key === "admin" || NEEDS[key].every(full);
    const waits =
      (key === "company" && company?.required === true && !company.can_setup) ||
      (key === "bank" && company?.required !== false);
    const card = CARD[key];
    return [
      {
        key,
        state: value,
        ready:
          value === "done" &&
          (card === undefined || cards.find((c) => c.key === card)?.fact.state === "works"),
        can: allowed && !waits,
        ...(allowed
          ? { who_can: null }
          : holdersOf(NEEDS_OF[key]?.find((r) => !full(r)) ?? "", session?.userId)),
      },
    ];
  });
  return {
    steps,
    done: steps.filter((step) => step.ready).length,
    total: steps.length,
    complete: checklist.company_blocker !== "erp_unavailable",
  };
}

/** Ответ чек-листа теста: пять шагов и компания — его, мастер посчитан по ним же. */
export function withWizard(
  checklist: Omit<SetupChecklist, "wizard">,
  cabinetUrl: string | null = null,
): SetupChecklist {
  return { ...checklist, wizard: wizardOf(checklist, cabinetUrl) };
}
