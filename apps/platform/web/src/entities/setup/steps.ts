import type {
  SetupChecklist,
  SetupStep,
  SetupStepKey,
  SetupWizardStep,
  SetupWizardStepKey,
  StatusFact,
  IntegrationCardKey,
} from "../../shared/api/generated/model";
import { STEP_CARD, type StepVerdict, UNKNOWN_FACT, stepVerdict } from "../status/facts";

export const WIZARD_PATH = "/admin/setup";

/** Порядок шагов в мастере: ERP первой (компания создаётся в ERP), затем остальные подключения и первый сотрудник. */
export const STEP_ORDER: readonly SetupStepKey[] = [
  "erp",
  "bot",
  "mail",
  "models",
  "first_employee",
];

export function isStepKey(value: string | null): value is SetupStepKey {
  return value !== null && (STEP_ORDER as readonly string[]).includes(value);
}

/**
 * Куда ведёт каждый шаг чек-листа (W15-H4, UX-оценка §5 P1-6): форма шага открывается в боковом окне самого мастера
 * (`?step=<шаг>`), без перехода на «Подключения» или «Сотрудников» и обратно.
 */
export const STEP_TARGET: Record<SetupStepKey, string> = Object.fromEntries(
  STEP_ORDER.map((key) => [key, `${WIZARD_PATH}?step=${key}&panel=open`]),
) as Record<SetupStepKey, string>;

/** Где тот же шаг настраивается после первого запуска (ссылка «Открыть в Настройках» в окне шага). */
export const STEP_HOME: Record<SetupStepKey, string> = {
  bot: "/admin/telegram",
  erp: "/admin/integrations?card=erp&panel=open",
  mail: "/admin/mail",
  models: "/admin/integrations?card=models&panel=open",
  first_employee: "/admin/org",
};

/** Может ли этот сотрудник сделать шаг (SETUP-BANNER-1): отвечает сервер по охраннику операции шага. */
export function canDoStep(checklist: SetupChecklist, key: VisibleKey): boolean {
  return checklist.wizard.steps.find((step) => step.key === key)?.can === true;
}

/**
 * Следующий несделанный шаг после `current`, который сотрудник может сделать (по кругу не идём: раньше стоящие
 * несделанные — тоже предлагаются).
 */
export function stepAfter(checklist: SetupChecklist, current: SetupStepKey): SetupStep | undefined {
  const todo = checklist.steps.filter(
    (step) => step.state === "todo" && step.key !== current && canDoStep(checklist, step.key),
  );
  const index = STEP_ORDER.indexOf(current);
  return (
    todo.find((step) => STEP_ORDER.indexOf(step.key) > index) ??
    todo.find((step) => STEP_ORDER.indexOf(step.key) < index)
  );
}

/** Первый шаг, который точно не сделан (`todo`); «нет данных» не считается — подгонять под него нечем. */
export function nextStep(checklist: SetupChecklist): SetupStep | undefined {
  return checklist.steps.find((step) => step.state === "todo");
}

/**
 * Нужен ли баннер: есть несделанный шаг, в ERP ещё нет своей компании или у неё нет реквизитов для счетов. Шаг «нет данных» сам по себе баннер не
 * показывает: бэкенд не ответил, и подталкивать к действию без причины нельзя.
 */
export function needsSetup(checklist: SetupChecklist): boolean {
  return (
    nextStep(checklist) !== undefined ||
    checklist.company?.required === true ||
    bankDetailsMissing(checklist)
  );
}

/**
 * Где администратор вводит р/с и МФО своей компании (D26G-6): «Настройки · Реквизиты и бланк» (SET-IA), сразу секция
 * «Банковские счета» (реквизиты — секциями, platform-frontend.md §4.1a).
 */
export const BANK_DETAILS_PATH = "/admin/company?section=bank";

/**
 * Своя компания есть, а банковских реквизитов для счетов нет (D26G-6, признак ERP — та же проверка, что «Выставить
 * счёт»): шаг мастера не сделан, баннер остаётся — без них первый счёт клиенту не выставить.
 */
export function bankDetailsMissing(checklist: SetupChecklist): boolean {
  return checklist.company?.required === false && !checklist.company.bank_details_ready;
}

/**
 * После шага ERP мастер остаётся на «Ваша компания», пока компании нет (нужна форма) или ERP ещё не выдала доступ
 * (данных о компании нет, `erp_unavailable`: ~12 с после сопряжения) — W15-G-10. Иначе он уходил к шагу «Telegram-бот»,
 * и компания оставалась «Нет данных».
 */
export function staysOnCompany(checklist: SetupChecklist): boolean {
  return (
    checklist.company?.required === true ||
    (checklist.company === null && checklist.company_blocker === "erp_unavailable")
  );
}

/**
 * Шаги, которые мастер показывает (СЦ-3): их список, состояние, «готово» и право сотрудника приносит сервер
 * (`wizard` чек-листа, SETUP-BANNER-1); здесь добавляются только слово проверки службы и адрес шага.
 */
export type VisibleKey = SetupWizardStepKey;

export interface VisibleStep {
  key: VisibleKey;
  state: SetupStep["state"];
  /** Слово шага: сделан, работает (по проверке службы) или слово проверки — один ответ для мастера и «Состояния» */
  verdict: StepVerdict;
  /** Проверка службы, на которой держится `verdict` (шаги бота, почты, ERP и моделей); у остальных шагов — `undefined` */
  fact?: StatusFact;
  /** Куда ведёт «Дальше» и строка шага: сам шаг, а не начало мастера */
  to: string;
  /** Этот сотрудник может сделать шаг; нет — кнопки и ссылки на него нет */
  can: boolean;
  whoCan: SetupWizardStep["who_can"];
  /** `whoCan` пуст, но такой человек есть и не назван (администратор Платформы) */
  unnamedHolders: boolean;
}

export const SIGNING_PATH = "/admin/signing";

/** Адрес шага: шаги служб и первого сотрудника открываются окном мастера, реквизиты и подписи — на своих экранах. */
export function stepPath(key: VisibleKey): string {
  switch (key) {
    case "bank":
      return BANK_DETAILS_PATH;
    case "signing":
      return SIGNING_PATH;
    case "admin":
    case "company":
    case "cabinet":
      return WIZARD_PATH;
    default:
      return STEP_TARGET[key];
  }
}

export function visibleSteps(
  c: SetupChecklist,
  /** Проверки служб из обзора «Сервисов» по карточкам: без них шаг службы не «Работает», а «Не удалось проверить» */
  facts: Partial<Record<IntegrationCardKey, StatusFact>> = {},
): VisibleStep[] {
  return c.wizard.steps.map(({ key, state, can, who_can, unnamed_holders }) => {
    const card = (STEP_CARD as Partial<Record<VisibleKey, IntegrationCardKey>>)[key];
    const fact = card ? (facts[card] ?? UNKNOWN_FACT) : undefined;
    return {
      key,
      state,
      to: stepPath(key),
      can,
      whoCan: who_can,
      unnamedHolders: unnamed_holders === true,
      verdict: stepVerdict(state, fact, card !== undefined),
      ...(fact ? { fact } : {}),
    };
  });
}

/** Первый несделанный шаг, который этот сотрудник может сделать: чужие шаги — не его «Дальше». */
export function nextDoable(checklist: SetupChecklist): VisibleKey | undefined {
  return checklist.wizard.steps.find((step) => step.state === "todo" && step.can)?.key;
}

/** Ключ названия видимого шага в словаре `modules` (одно название в баннере, мастере и чек-листе Настроек). */
export function visibleTitleKey(key: VisibleKey): string {
  switch (key) {
    case "admin":
      return "admin.setup.adminTitle";
    case "company":
      return "admin.setup.companyTitle";
    case "bank":
      return "admin.setup.bankTitle";
    case "cabinet":
      return "admin.setup.cabinetTitle";
    case "signing":
      return "admin.setup.signing.title";
    default:
      return `admin.setup.steps.${key}.title`;
  }
}
