import type { TFunction } from "i18next";

import type { RecordHistoryEntry } from "../../../shared/ui/RecordHistory";
import type {
  ProjectAct,
  ProjectCard,
  ProjectContract,
  ProjectJournalEntry,
} from "../../../shared/api/generated/model";

/** Фраза журнала: перевод по коду события ERP, иначе запасной русский текст ERP. */
export function journalText(t: TFunction<"projects">, entry: ProjectJournalEntry): string {
  const key = `journal.${entry.code}`;
  return entry.code && t(key, { defaultValue: "" }) !== "" ? t(key) : entry.text;
}

/** Состояние договора для подписи под статусом: «Проект» делится на не отправленный и уже у клиента. */
export function contractStateKey(
  contract: Pick<
    ProjectContract,
    "status" | "sent_to_client" | "client_reachable" | "signing_state" | "send_blocker"
  >,
): string {
  if (contract.status === "project") {
    if (!contract.sent_to_client) {
      // ДОГОВОР-ПОДПИСЬ: слово — настоящий шаг пути подписи, а не «ничего не происходит»
      if (contract.signing_state === "signed") return "projectSigned";
      if (contract.signing_state === "requested" && !contract.send_blocker)
        return "projectVisasDone";
      return "project";
    }
    // БЕЗ-КАНАЛА-1: у клиента нет адреса — договор до него не дошёл, это не «у контрагента»
    return contract.client_reachable === false ? "atClientUnreached" : "atClient";
  }
  return contract.status;
}

/**
 * Слово акта. «Подписан (скан)» — только при файле скана (факт `has_scan`); `signed` без файла — клиент принял акт
 * в кабинете, это «Принят клиентом».
 */
export function actStateKey(act: Pick<ProjectAct, "status" | "has_scan">): string {
  return act.status === "signed" && !act.has_scan ? "accepted" : act.status;
}

/**
 * Приёмку акта записал сотрудник (заметка, КЛИЕНТ-ЗА-2): запись журнала `act.marked_accepted` с источником. Клиент в кабинет
 * при этом не входил, поэтому «принял в кабинете» писать нельзя.
 */
export function actAcceptedOnBehalf(
  journal: readonly ProjectJournalEntry[],
): ProjectJournalEntry["on_behalf"] {
  return journal.find((e) => e.code === "act.marked_accepted" && e.on_behalf)?.on_behalf ?? null;
}

/** Последняя запись истории документа (в ответе новые первыми). */
export function lastEntry(
  history: readonly ProjectJournalEntry[],
): ProjectJournalEntry | undefined {
  return history[0];
}

/** Файл скана подходит: PDF или изображение (JPG, PNG, WEBP) до 20 МБ — те же правила, что проверит ERP. */
export const MAX_SCAN_BYTES = 20 * 1024 * 1024;
const SCAN_TYPES = new Set(["application/pdf", "image/jpeg", "image/png", "image/webp"]);
const SCAN_EXTENSIONS = [".pdf", ".jpg", ".jpeg", ".png", ".webp"];

export type ScanProblem = "tooLarge" | "wrongType" | "empty";

export function scanProblem(file: Pick<File, "name" | "size" | "type">): ScanProblem | null {
  if (file.size === 0) return "empty";
  if (file.size > MAX_SCAN_BYTES) return "tooLarge";
  const name = file.name.toLowerCase();
  const okName = SCAN_EXTENSIONS.some((ext) => name.endsWith(ext));
  const okType = file.type === "" || SCAN_TYPES.has(file.type);
  return okName && okType ? null : "wrongType";
}

/** Запись журнала проекта в общем виде «Истории» (`RecordHistory`); документ записи — ключ чипа-фильтра. */
export function projectHistoryEntries(
  t: TFunction<"projects">,
  card: ProjectCard,
): RecordHistoryEntry[] {
  return card.journal.map((entry) => ({
    at: entry.at,
    by: entry.actor_name,
    action: journalText(t, entry),
    comment: entry.reason ? t("journal.reason", { reason: entry.reason }) : null,
    onBehalf: entry.on_behalf
      ? { channel: entry.on_behalf.channel, person: entry.on_behalf.counterparty_person }
      : null,
    filter: entry.document && entry.document !== "project" ? entry.document : null,
    number: entry.number,
  }));
}
