import type { CapabilityLevel } from "../../shared/api/generated/model";

/** Правки уровней по id человека: только версия и уровни по коду возможности, в памяти модуля (в хранилище браузера не пишутся). */
export interface PersonEdits {
  version: number;
  levels: Record<string, CapabilityLevel>;
}

let edits: Record<string, PersonEdits> = {};

export const readCapEdits = (): Record<string, PersonEdits> => edits;
export function writeCapEdits(id: string, value: PersonEdits): void {
  edits = { ...edits, [id]: value };
}
export function resetCapEdits(): void {
  edits = {};
}
