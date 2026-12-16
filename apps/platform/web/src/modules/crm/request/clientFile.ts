import type { ConversationThread } from "../../../shared/api/generated/model";
import type { LetterSource } from "./RequestForm";

/** Сколько последних сообщений лида смотрим в поисках файла клиента */
export const THREAD_LOOKUP = 200;

/**
 * Первый сохранённый файл клиента в переписке лида (письмо, Telegram, «Создать · Лид» с файлом): он становится
 * основанием заявки сам, без «В заявку» и без второй загрузки (ЛИД-ФАЙЛ-1). Сообщения идут от старых к новым.
 */
export function firstClientFile(thread: ConversationThread | undefined): LetterSource | null {
  for (const message of thread?.items ?? []) {
    if (message.author !== "lead") continue;
    const file = message.attachments.find((a) => a.url !== null);
    if (file) return { message: message.id, index: file.index };
  }
  return null;
}
