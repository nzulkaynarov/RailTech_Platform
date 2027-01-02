import type { AccessLevel, Me, ModuleCode } from "../shared/api/generated/model";
import { SETTINGS, settingsInMenuOrder } from "../modules/admin/settingsRegistry";
import { visibleItems } from "../modules/navigation";
import { MODULES, matchSection } from "../modules/registry";
import type { AccessRule, ModuleConfig, PlainRule } from "../modules/types";
import { DEFAULT_HOME, safeNext } from "./auth/redirect";
import { clausesOf } from "./gateRules";
import { passesGate } from "./gates";

const RANK: Record<AccessLevel, number> = { read: 1, full: 2 };

/** Уровень доступа к ресурсу матрицы; undefined — раздел скрыт (скрытые в `Me.resources` не перечисляются). */
export function levelOf(me: Me, resource: string): AccessLevel | undefined {
  return me.resources[resource];
}

/** Для правила «любой из» берётся максимум: full > read > скрыто (как объединение ролей в контракте). */
export function levelForRule(me: Me, rule: PlainRule): AccessLevel | undefined {
  const keys = "resource" in rule ? [rule.resource] : rule.anyOf;
  let best: AccessLevel | undefined;
  for (const key of keys) {
    const level = levelOf(me, key);
    if (level && (best === undefined || RANK[level] > RANK[best])) best = level;
  }
  return best;
}

export function canSee(me: Me, rule: AccessRule): boolean {
  return passesGate(me, clausesOf(rule));
}

/**
 * Чего не хватает до раздела: первое невыполненное условие правила (без сотрудника — первое). У «любого из» называются
 * разделы с самым низким нужным уровнем: это самый короткий путь внутрь.
 */
export function unmetOf(
  me: Me | undefined,
  rule: AccessRule,
): { resources: string[]; level: AccessLevel } | null {
  const clauses = clausesOf(rule);
  const clause = clauses.find((one) => !me || !passesGate(me, [one])) ?? clauses[0];
  if (!clause) return null;
  const [mode, rules] = clause;
  const level = rules.some(([, need]) => need !== "full") ? "read" : "full";
  const named = rules.filter(([, need]) => (need === "full") === (level === "full"));
  if (mode !== "all") {
    return named.length > 0 ? { resources: named.map(([resource]) => resource), level } : null;
  }
  // «Нужны все»: называется одно невыполненное условие
  const failed = rules.find((one) => !me || !passesGate(me, [["all", [one]]])) ?? rules[0];
  return failed ? { resources: [failed[0]], level: failed[1] === "full" ? "full" : "read" } : null;
}

/**
 * Показывать ли пункт в меню и поиске. У страницы Настроек (есть `group`) меню может быть уже адреса (`menuAccess`,
 * секция `menu` каталога): по ссылке читатель не упирается в «Нет доступа», а модуль Настроек не появляется у каждого
 * (TEMPLATE-DOOR-1).
 */
export function canList(
  me: Me,
  item: { access: AccessRule; menuAccess?: AccessRule; group?: string },
): boolean {
  return canSee(me, item.group && item.menuAccess ? item.menuAccess : item.access);
}

export function canEdit(me: Me, resource: string): boolean {
  return levelOf(me, resource) === "full";
}

/**
 * Менять страницы раздела `admin.system` (каналы, почта, интеграции, расходы, выгрузки): сервер требует `admin` и
 * `admin.system` уровня `full` вместе (BFF `require_all`), экран считает так же — иначе кнопка получает 403.
 */
export function canEditSystem(me: Me): boolean {
  return canEdit(me, "admin") && canEdit(me, "admin.system");
}

/**
 * Модули рейла, доступные сотруднику, в порядке меню: тот же список строит каркас (рейл, нижняя панель, крошки) и по нему
 * же выбирается «домой» — второго списка «куда вести» нет.
 */
export function railModulesOf(me: Me): readonly ModuleConfig[] {
  return MODULES.filter((m) => visibleItems(m.code, (s) => canList(me, s)).length > 0);
}

/** Куда ведёт значок модуля в рейле: первый пункт его меню (у Настроек — «Состояние», затем страницы по группам). */
export function moduleEntryPath(me: Me, code: ModuleCode): string | undefined {
  const items = visibleItems(code, (s) => canList(me, s));
  if (code !== "admin") return items[0]?.to;
  const state = items.find(({ item }) => item.key === "state");
  return state?.to ?? settingsInMenuOrder(SETTINGS.filter((e) => canList(me, e)))[0]?.path;
}

/**
 * Куда вести сотрудника «на главную» (после входа, логотип, «/», крошка, 404): первый пункт первого доступного модуля меню.
 * Есть «Главная» — это её «Моя очередь», как и раньше; нет ни одного раздела — `DEFAULT_HOME`, где честно показано «Нет доступа»
 * (ADR-0012: роль без Dashboard не должна упираться в него, пока у неё есть рабочие разделы).
 */
export function homePath(me: Me): string {
  for (const module of railModulesOf(me)) {
    const path = moduleEntryPath(me, module.code);
    if (path) return path;
  }
  return DEFAULT_HOME;
}

/**
 * Адрес после входа: сохранённый адрес возврата, если раздел ему доступен (адрес вне разделов — профиль, 404 — пускаем:
 * страница решает сама), иначе «домой» по `homePath`.
 */
export function landingPath(me: Me, asked: string | null | undefined): string {
  if (!asked) return homePath(me);
  const next = safeNext(asked);
  const [pathname = "", search = ""] = (next.split("#")[0] ?? next).split("?");
  const hit = matchSection(pathname, search ? `?${search}` : "");
  if (hit && !canSee(me, hit.section.access)) return homePath(me);
  return next;
}
