export interface RecordPattern {
  field: string;
  re?: RegExp;
  exact?: boolean;
  keys?: string[];
  use: string;
}
export interface RecordHit {
  field: string;
  use: string;
  line: number;
  column: number;
}
export const RECORD_DIRS: string[];
export const LIST_HOOKS: Record<string, string>;
export const ENTITY_PAGES: Set<string>;
export const PATTERNS: RecordPattern[];
export function snake(name: string): string;
export function detectRecords(source: string, fileName?: string): RecordHit[];
export function isRecordsGuarded(path: string): boolean;
export function scanRecords(): Map<string, number>;
export function loadRecordsAllowlist(): { path: string; field: string; reason: string }[];
