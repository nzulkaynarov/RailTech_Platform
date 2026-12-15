import type {
  CapabilityLevel,
  CapabilityRow,
  EmployeeCapabilities,
} from "../../shared/api/generated/model";
import { ApiError } from "../../shared/api/errors";
import { rank } from "./model";

export type Draft = Readonly<Record<string, CapabilityLevel>>;

/** Все строки страницы одним списком. */
export const allRows = (data: EmployeeCapabilities): CapabilityRow[] =>
  data.groups.flatMap((group) => group.rows);

/** Уровни шкалы строки: «Нет» всегда, остальные — только те, что у строки есть в каталоге. */
export function scaleOf(row: CapabilityRow): CapabilityLevel[] {
  return ["none", ...row.levels.map((l) => l.level)];
}

/** Уровень доступен выбору: строка правится, и уровень не выше `max_level` (текущий уровень остаётся выбираемым всегда). */
export function levelAllowed(row: CapabilityRow, level: CapabilityLevel): boolean {
  if (row.editable === false) return false;
  if (level === row.level) return true;
  return row.max_level === undefined || rank(level) <= rank(row.max_level);
}

/** Правки, которые остались правками: уровень строки отличается от сохранённого, строка правится и уровень выбираем. */
export function changesOf(
  data: EmployeeCapabilities,
  draft: Draft,
): Record<string, CapabilityLevel> {
  const out: Record<string, CapabilityLevel> = {};
  for (const row of allRows(data)) {
    const wanted = draft[row.key];
    if (wanted !== undefined && wanted !== row.level && levelAllowed(row, wanted)) {
      out[row.key] = wanted;
    }
  }
  return out;
}

/** Код причины отказа записи: `details.reason` (или код бэкенда). */
export function reasonOf(error: unknown): string | null {
  if (!(error instanceof ApiError)) return null;
  const reason = error.details["reason"] ?? error.details["backend_code"];
  return typeof reason === "string" ? reason : null;
}
