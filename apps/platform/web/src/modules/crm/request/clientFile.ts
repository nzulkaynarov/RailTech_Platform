import type { ConversationThread } from "../../../shared/api/generated/model";
import { LETTER_MIMES } from "./letterTypes";
import type { LetterSource } from "./RequestForm";

/** Сколько последних сообщений лида смотрим в поисках файла клиента */
export const THREAD_LOOKUP = 200;

/**
 * Самый свежий сохранённый файл клиента, который EDS примет как письмо (PDF, картинка, Word, Excel, PowerPoint), в переписке лида
 * (письмо, Telegram, «Создать · Лид» с файлом): он становится основанием заявки сам, без «В заявку» и без второй загрузки
 * (ЛИД-ФАЙЛ-1). Голосовое, кружок, стикер и архив не подходят — тогда ничего не подставляется и остаётся записка о запросе.
 * Свежий, а не первый: у повторного клиента старые файлы относятся к прошлой заявке. Сообщения идут от старых к новым.
 */
export function firstClientFile(thread: ConversationThread | undefined): LetterSource | null {
  const items = thread?.items ?? [];
  for (let m = items.length - 1; m >= 0; m -= 1) {
    const message = items[m];
    if (message?.author !== "lead") continue;
    const file = [...message.attachments]
      .reverse()
      .find((a) => a.url !== null && LETTER_MIMES.has(a.mime.toLowerCase()));
    if (file) return { message: message.id, index: file.index };
  }
  return null;
}

/**
 * Тексты писем клиента из переписки лида по номеру письма (`letter.mail_id`): запрос в форме «Создать заявку» берётся
 * из письма, а не из его темы. Пустой текст (письмо одним вложением) не попадает — останется суть лида.
 */
export function letterBodies(thread: ConversationThread | undefined): Record<number, string> {
  const bodies: Record<number, string> = {};
  for (const message of thread?.items ?? []) {
    const text = message.text.trim();
    if (message.letter && text) bodies[message.letter.mail_id] = text;
  }
  return bodies;
}
