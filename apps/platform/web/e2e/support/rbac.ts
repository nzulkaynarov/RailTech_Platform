import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { parse } from "yaml";

import { visibleItems } from "../../src/modules/navigation";
import { MODULES } from "../../src/modules/registry";
import type { SectionConfig } from "../../src/modules/types";

/**
 * Ожидания e2e строятся прямо из `packages/contracts/platform-rbac.yaml` (каталог версии 2: системные роли и шаблоны),
 * а не из фикстур MSW: если каталог и моки разойдутся, сценарии смены роли упадут.
 */
export type Role =
  | "MANAGER"
  | "DIRECTOR"
  | "SUPPLY"
  | "ENGINEER"
  | "ACCOUNTANT"
  | "ADMIN"
  | "REGISTRAR"
  | "MANAGER_ALL";
export const ROLES: readonly Role[] = [
  "MANAGER",
  "DIRECTOR",
  "SUPPLY",
  "ENGINEER",
  "ACCOUNTANT",
  "ADMIN",
];
/** Роли пилота (P8, DECISIONS 2026-10-29 W-2): две системные и два шаблона пилота. */
export const PILOT_ROLES: readonly Role[] = ["ADMIN", "DIRECTOR", "REGISTRAR", "MANAGER_ALL"];
export const ROLE_NAMES: Record<Role, string> = {
  MANAGER: "Менеджер",
  DIRECTOR: "Директор",
  SUPPLY: "Снабженец",
  ENGINEER: "Гл. инженер",
  ACCOUNTANT: "Бухгалтер",
  ADMIN: "Администратор",
  REGISTRAR: "Делопроизводитель",
  MANAGER_ALL: "Менеджер-универсал",
};

/** Подпись роли под аватаром — название роли из данных (ADR-0012), без сокращений по коду. */
export const ROLE_CAPTIONS: Record<Role, string> = ROLE_NAMES;

type Level = "full" | "read";
interface CatalogRole {
  access: Partial<Record<string, Level>>;
}
interface Catalog {
  resources: { key: string; module: string }[];
  menu: Record<string, Record<string, string[]>>;
  system_roles: Partial<Record<string, CatalogRole>>;
  templates: Partial<Record<string, CatalogRole>>;
}

const yamlPath = resolve(
  import.meta.dirname,
  "../../../../../packages/contracts/platform-rbac.yaml",
);
const catalog = parse(readFileSync(yamlPath, "utf8")) as Catalog;

/** Матрица предустановки (системной роли или шаблона) — роли из MSW создаются по ней (id 1–6). */
export function accessOf(role: Role): Partial<Record<string, Level>> {
  return (catalog.system_roles[role] ?? catalog.templates[role])?.access ?? {};
}

/** Имена модулей в рейле (ru, `modules:<code>.name`, UX-оценка 2026-10-27 §6.1). */
export const MODULE_TITLES: Record<string, string> = {
  dashboard: "Главная",
  crm: "Контакты",
  eds: "Документы",
  erp: "Операции",
  chats: "Органайзер",
  admin: "Настройки",
};

/** Модули рейла роли: виден хотя бы один пункт меню (`modules/navigation.ts`). */
export function visibleModules(role: Role): string[] {
  const access = accessOf(role);
  const can = (section: SectionConfig) => {
    const keys = "resource" in section.access ? [section.access.resource] : section.access.anyOf;
    const levels = keys.flatMap((key) => access[key] ?? []);
    if (section.access.level === "full") return levels.includes("full");
    return levels.length > 0;
  };
  return MODULES.filter((m) => visibleItems(m.code, can).length > 0).map(
    (m) => MODULE_TITLES[m.code] ?? m.code,
  );
}

/** Адрес раздела, который открывает ресурс матрицы; у ресурсов без отдельного экрана адреса нет. */
const ROUTE_OF: Record<string, string> = {
  "dashboard.summary": "/dashboard/summary",
  "crm.leads": "/crm/leads",
  "crm.clients": "/crm/clients",
  "eds.inbox": "/eds/inbox",
  "eds.inbox.register": "/eds/register",
  // список КП переехал в «Исходящие»; права раздела проверяет карточка КП
  "eds.drafts": `/eds/drafts/${encodeURIComponent("КП-2026/115")}`,
  "eds.projects": "/eds/projects",
  "eds.payments": "/eds/payments",
  "erp.calc": "/erp/calc",
  "erp.stock": "/erp/stock",
  // «Внешние чаты» — фильтр «Ждут ответа» в «Лидах», своего экрана нет: старый адрес `/chats?scope=external` только
  // перенаправляет, и ленивый модуль делал это уже после следующего перехода теста (флейк app-shell «Администратор»).
  admin: "/admin/roles",
};

export function routesFor(role: Role): { hidden: string[]; visible: string[] } {
  const hidden: string[] = [];
  const visible: string[] = [];
  const access = accessOf(role);
  for (const resource of catalog.resources) {
    const route = ROUTE_OF[resource.key];
    if (!route) continue;
    // `/crm/clients` — «Контрагенты»: клиентов открывает `crm.clients`, партнёров на том же экране — `erp.stock`
    // (доступ раздела в `modules/crm/module`), поэтому снабженцу адрес открыт.
    const open =
      access[resource.key] !== undefined ||
      (resource.key === "crm.clients" && access["erp.stock"] !== undefined);
    (open ? visible : hidden).push(route);
  }
  return { hidden, visible };
}
