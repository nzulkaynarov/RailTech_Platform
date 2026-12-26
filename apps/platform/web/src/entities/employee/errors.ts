import type { TFunction } from "i18next";

import { codeText } from "../../shared/api/actionError";
import { ApiError } from "../../shared/api/errors";
import i18n from "../../shared/i18n";
import { RESOURCES, type ResourceKey } from "../../app/rbac.generated";
import { fieldLabel, lang, sectionLabel } from "../role/roles";

/**
 * Текст ошибки операций над сотрудником для сотрудника-админа. Коды — контракт BFF (`LAST_ADMIN`, `LAST_DIRECTOR`,
 * `EMAIL_EXISTS`, `ROLES_REQUIRED` — пустой набор ролей, 0.6.0); `CONFLICT` с `details.reason = user_has_active_leads` — лиды
 * в работе (CRM требует передать их коллеге).
 */
export function employeeErrorText(t: TFunction, error: unknown): string {
  const base = "modules:admin.org.errors.";
  if (!(error instanceof ApiError)) return t(`${base}DEFAULT`);
  const reason = error.details["reason"] ?? error.details["backend_code"];
  if (error.code === "CONFLICT" && reason === "user_has_active_leads") {
    return t(`${base}ACTIVE_LEADS`);
  }
  const denied = grantDeniedText(t, error);
  if (denied) return denied;
  if (error.code === "CONFLICT" && reason === "own_account") return t(`${base}OWN_ACCOUNT`);
  // DM-POSITIONS-1: код должности не из справочника (справочник правили, пока форма была открыта)
  if (reason === "position_unknown") return t(`${base}position_unknown`);
  // Замещение за сотрудника (СОТР-1): причина от CRM — «себя нельзя», «период в прошлом»…
  if (typeof reason === "string" && reason.startsWith("deputy_")) {
    const path = `${base}${reason}`;
    if (i18n.exists(path, { ns: "modules" })) return t(path);
  }
  const known = codeText(t, error);
  if (known) return known;
  if (
    [
      "LAST_ADMIN",
      "LAST_DIRECTOR",
      "ROLES_REQUIRED",
      "EMAIL_EXISTS",
      "FORBIDDEN",
      "BACKEND_UNAVAILABLE",
      "VALIDATION_FAILED",
    ].includes(error.code)
  ) {
    return t(`${base}${error.code}`);
  }
  return t(`${base}DEFAULT`);
}

/** Сколько разделов отказ называет поимённо; остальные — «и ещё N». */
const GRANT_LIST_LIMIT = 3;
const GRANT_BASE = "modules:admin.org.errors.";

const strings = (value: unknown) => (Array.isArray(value) ? value.map(String) : []);

/** «Контакты · Лиды — полный доступ»: группа — название модуля, подпись раздела — та же, что в матрице ролей. */
function sectionWithLevel(t: TFunction, key: string, level: string | undefined): string {
  if (!(key in RESOURCES)) return key;
  const resource = key as ResourceKey;
  const name = `${t(`modules:${RESOURCES[resource].module}.title`)} · ${sectionLabel(resource, lang(i18n.language))}`;
  return level === "full" || level === "read"
    ? `${name} — ${t(`${GRANT_BASE}GRANT_LEVEL_${level}`)}`
    : name;
}

/**
 * Отказ правила «выдавать не выше своего уровня» (ADR-0033 п. 6, 403 `grant_exceeds_own`) словами сервера: что именно нельзя
 * и по какому разделу не хватает уровня. Права владельца названы отдельно, поимённо — не больше трёх разделов, дальше
 * «и ещё N». Не этот отказ — `null`: вызывающий берёт свой текст. Единый разбор для всех действий над сотрудником и
 * наборами: свой общий текст («Не получилось») на этот отказ не показывается нигде.
 */
export function grantDeniedText(t: TFunction, error: unknown): string | null {
  if (!(error instanceof ApiError) || error.code !== "FORBIDDEN") return null;
  const reason = error.details["reason"] ?? error.details["backend_code"];
  if (reason !== "grant_exceeds_own") return null;
  const kind = error.details["kind"];
  if (kind === "target") return t(`${GRANT_BASE}GRANT_TARGET`);
  if (kind === "holder") return t(`${GRANT_BASE}GRANT_HOLDER`);
  const rawLevels = error.details["levels"];
  const levels =
    typeof rawLevels === "object" && rawLevels !== null
      ? (rawLevels as Record<string, string>)
      : {};
  return grantExceedsText(
    t,
    strings(error.details["sections"]),
    strings(error.details["fields"]),
    levels,
  );
}

/** Текст «нельзя выдать больше, чем имеете»: разделы с нужным уровнем и поля — как в ответе сервера. */
export function grantExceedsText(
  t: TFunction,
  sections: readonly string[],
  fields: readonly string[],
  levels: Readonly<Record<string, string>>,
): string {
  const named = [
    ...sections
      .filter((key) => key !== "owner")
      .map((key) => sectionWithLevel(t, key, levels[key])),
    ...fields.map((name) => fieldLabel(name, i18n.language)),
  ];
  const shown = named.slice(0, GRANT_LIST_LIMIT);
  const list = [
    ...(sections.includes("owner") ? [t(`${GRANT_BASE}GRANT_OWNER`)] : []),
    ...shown,
    ...(named.length > shown.length
      ? [t(`${GRANT_BASE}GRANT_MORE`, { count: named.length - shown.length })]
      : []),
  ].join("; ");
  return t(`${GRANT_BASE}GRANT_EXCEEDS`, { list });
}
