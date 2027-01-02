import type { TFunction } from "i18next";

import type { RecordHistoryEntry } from "../../../shared/ui/RecordHistory";
import type {
  ProjectAct,
  ProjectCard,
  ProjectContract,
  ProjectJournalEntry,
  ProjectRow,
} from "../../../shared/api/generated/model";

/** Фраза журнала: перевод по коду события ERP, иначе запасной русский текст ERP. */
export function journalText(t: TFunction<"projects">, entry: ProjectJournalEntry): string {
  // решение по строке без записавшего сотрудника — сделано самим клиентом в Кабинете
  const cabinet = entry.code.startsWith("delivery.") && !entry.on_behalf ? "_cabinet" : "";
  const found = [`journal.${entry.code}${cabinet}`, `journal.${entry.code}`].find(
    (key) => entry.code && t(key, { defaultValue: "" }) !== "",
  );
  const text = found ? t(found) : entry.text;
  return entry.subject ? `${text}: ${entry.subject}` : text;
}

/**
 * ДОГОВОР-ПОДПИСЬ: шаг пути «черновик → визы → на подписи → подписан» не отправленного клиенту проекта. Единственный источник —
 * `signing_state` ERP (из запроса подписи и его виз, тот же факт, по которому сервер отказывает повторному «На подпись»);
 * подпись строки, шапка и слово в карточке берут шаг отсюда, а не из отсутствия `send_blocker`.
 */
export function signingStep(state: ProjectContract["signing_state"]): SigningStep | null {
  return state === "visas" || state === "on_signature" || state === "signed" ? state : null;
}

export type SigningStep = "visas" | "on_signature" | "signed";

const SIGNING_STATE_KEY: Record<SigningStep, string> = {
  visas: "projectVisas",
  on_signature: "projectOnSignature",
  signed: "projectSigned",
};

/** CONTRACT-TURN-1: when ERP says the move is ours (`our_turn`), the block says it too, whatever the status is. */
const OUR_TURN_STATE_KEY = {
  answer_remarks: "remarksOurs",
  new_edition: "agreedOutside",
} as const;

/** Состояние договора для подписи под статусом: «Проект» делится на не отправленный и уже у клиента. */
export function contractStateKey(
  contract: Pick<
    ProjectContract,
    "status" | "sent_to_client" | "client_reachable" | "signing_state" | "signed_by_us" | "our_turn"
  > & { returned?: boolean },
): string {
  if (contract.our_turn) return OUR_TURN_STATE_KEY[contract.our_turn];
  if (contract.status === "project") {
    if (!contract.sent_to_client) {
      const step = signingStep(contract.signing_state);
      if (step !== null) return SIGNING_STATE_KEY[step];
      return contract.returned === true ? "projectReturned" : "project";
    }
    // БЕЗ-КАНАЛА-1: у клиента нет адреса — договор до него не дошёл, это не «у контрагента»
    if (contract.client_reachable === false) return "atClientUnreached";
    return signingStep(contract.signing_state) === "signed" ? "atClientSigned" : "atClient";
  }
  // Порядок подписи и согласования клиента любой: клиент согласовал первым, а мы подписали после (или наоборот) — слово одно, по
  // факту `signed_by_us`: по нему же шапка проекта ждёт подпись клиента (`mark_signed`)
  if (
    (contract.status === "client_agreed" || contract.status === "issued_at_operator") &&
    contract.signed_by_us
  ) {
    return "agreedSignedOurs";
  }
  return contract.status;
}

/** Ключ слова статуса клиента: когда ход за нами, «ждём клиента» — неправда. Одно правило для списка и карточки. */
export function clientStatusKey(
  status: ProjectRow["client_status"],
  contract: Pick<ProjectContract, "our_turn"> | null | undefined,
): string {
  return contract?.our_turn ?? status;
}

/**
 * Слово акта. «Подписан (скан)» — только при файле скана (факт `has_scan`); `signed` без файла — клиент принял акт
 * в кабинете, это «Принят клиентом».
 */
export function actStateKey(act: Pick<ProjectAct, "status" | "has_scan">): string {
  return act.status === "signed" && !act.has_scan ? "accepted" : act.status;
}

/** Акт выпущен, а клиенту из окна «Отправка» не уходил: приёмки от клиента не ждут. */
export function actNotSent(
  act: { status: string; sent_to_client?: boolean } | null | undefined,
): boolean {
  return act?.status === "issued" && act.sent_to_client === false;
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

/**
 * Как пришло согласование редакции договора: `onBehalf` — его записал сотрудник (запись журнала `contract.client_agreed` с
 * источником), `cabinet` — клиент в Кабинете (запись без источника), `null` — записи нет (прежний договор), способ не называем.
 */
export function contractAgreedVia(
  history: readonly ProjectJournalEntry[],
):
  | { kind: "onBehalf"; onBehalf: NonNullable<ProjectJournalEntry["on_behalf"]> }
  | { kind: "cabinet" }
  | null {
  const entry = history.find((e) => e.code === "contract.client_agreed");
  if (!entry) return null;
  return entry.on_behalf ? { kind: "onBehalf", onBehalf: entry.on_behalf } : { kind: "cabinet" };
}

/**
 * Заметка, которую сотрудник написал, отмечая подпись клиента («Или заметка», КОНТРАКТ-РОЛИ): запись журнала
 * `contract.marked_signed` несёт её в `reason`. Нет записи или заметка пуста — `null`.
 */
export function contractSignedNote(history: readonly ProjectJournalEntry[]): string | null {
  const note = history.find((e) => e.code === "contract.marked_signed")?.reason.trim();
  return note ? note : null;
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

/** Часть товара уже ушла со склада, а исполнение всего проекта ещё «ожидает отгрузки». */
export function partlyShipped(card: ProjectCard): boolean {
  return (
    card.fulfillment?.status === "PENDING" &&
    card.delivery_lines.some((line) => (line.shipped_quantity ?? 0) > 0)
  );
}
