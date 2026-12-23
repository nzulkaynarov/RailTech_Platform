import { type BodyLang, type BodyNode, emptyDoc } from "../../../shared/ui/BodyEditor/bodyModel";
import type { SendFailure } from "./labels";
import { newMessageKey } from "./sla";

export type ComposerMode = "self" | "note";

/**
 * Набранный, но не отправленный ответ. Живёт у того, кто переживает смену вкладки (панель лида): поле ответа
 * размонтируется вместе с вкладкой «Переписка», а текст клиенту пропадать не должен. Ключ повтора — часть черновика:
 * иначе «Повторить» после возврата отправил бы то же сообщение вторым.
 */
export interface ComposerDraft {
  mode: ComposerMode;
  text: string;
  doc: BodyNode;
  lang: BodyLang | null;
  key: string;
  failed: SendFailure | null;
  notice: string | null;
  /** Адреса копии, убранные сотрудником */
  dropped: readonly string[];
}

export function emptyDraft(): ComposerDraft {
  return {
    mode: "self",
    text: "",
    doc: emptyDoc(),
    lang: null,
    key: newMessageKey(),
    failed: null,
    notice: null,
    dropped: [],
  };
}

export type DraftState = readonly [
  ComposerDraft | undefined,
  (change: (draft: ComposerDraft) => ComposerDraft) => void,
];
