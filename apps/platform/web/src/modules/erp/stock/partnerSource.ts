import type { PriceRequestAnswerChannel } from "../../../shared/api/generated/model";
import { companyToday } from "../../../shared/lib/dates";

/** Откуда пришло то, что сотрудник вносит за партнёра (ПАРТНЁР-ЗА-1): письмо, звонок, мессенджер, бумага. */
export const SOURCE_CHANNELS: readonly PriceRequestAnswerChannel[] = [
  "email",
  "phone",
  "messenger",
  "paper",
];

export interface SourceValue {
  channel: PriceRequestAnswerChannel | null;
  from: string;
  date: string;
}

export function emptySource(): SourceValue {
  return { channel: null, from: "", date: companyToday() };
}

/** Что не заполнено: канал, от кого, дата (не в будущем). */
export function sourceProblems(value: SourceValue): {
  channel: boolean;
  from: boolean;
  date: boolean;
} {
  return {
    channel: value.channel === null,
    from: value.from.trim() === "",
    date: value.date === "" || value.date > companyToday(),
  };
}

export function sourceReady(value: SourceValue): boolean {
  const bad = sourceProblems(value);
  return !bad.channel && !bad.from && !bad.date;
}
