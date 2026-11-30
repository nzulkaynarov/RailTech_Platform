import { App } from "antd";
import { useState } from "react";
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../../shared/api/errors";
import type { LetterCard } from "../../../shared/api/generated/model";
import { markLetterDuplicate } from "../../../shared/api/generated/platform-bff";
import { useRefreshLetters } from "./api";

const OPEN = new Set(["awaiting_resolution", "returned"]);

/** Текст отказа EDS: словарь по `details.reason`, иначе сообщение сервера. */
function failureText(failure: unknown, t: TFunction<"letters">): string {
  if (!(failure instanceof ApiError)) return String(failure);
  const reason = failure.details["reason"];
  return typeof reason === "string"
    ? t(`card.dup.errors.${reason}`, { defaultValue: failure.message })
    : failure.message;
}

/**
 * «Это дубль ВХ-…» (EDS-DUP, ГОСТ Р 7.0.97: документ регистрируется один раз): письмо закрывается со ссылкой на
 * оригинал, поручения и ознакомления отменяются, номер не освобождается. Резолюция уже есть — подтверждение отмены.
 * Один вызов на блок «Похоже на» (дубль в один клик) и окно поиска.
 */
export function useMarkDuplicate(letter: LetterCard) {
  const { t } = useTranslation("letters");
  const { message } = App.useApp();
  const refresh = useRefreshLetters();
  const [pending, setPending] = useState(false);
  const run = async (number: string, comment: string, confirm: boolean) => {
    setPending(true);
    try {
      await markLetterDuplicate(letter.id, {
        original_number: number,
        comment: comment.trim() || null,
        confirm,
      });
      void message.success(t("card.dup.done", { number }));
      await refresh();
      return { ok: true as const };
    } catch (failure) {
      const reason = failure instanceof ApiError ? failure.details["reason"] : undefined;
      return { ok: false as const, reason, text: failureText(failure, t) };
    } finally {
      setPending(false);
    }
  };
  return { run, pending, needsConfirm: !OPEN.has(letter.status) };
}
