import { useIsMutating } from "@tanstack/react-query";

import type { SignaturePreview, SignatureSet } from "../api/generated/model";
import { getChooseMailSignatureMutationKey } from "../api/generated/platform-bff";

/** Набор запоминается: пока идёт запись, «Отправить» ждёт — письмо уйдёт с той подписью, что названа в строке. */
export function useSignatureSaving(): boolean {
  return useIsMutating({ mutationKey: getChooseMailSignatureMutationKey() }) > 0;
}

/**
 * Набор, который ответ называет серверу: только прочитанный и свежий. Не прочиталось или перечитывается (после
 * переключения) — не называем ничего, и сервер берёт запомненный выбор или правило, а не то, что было на экране раньше.
 */
export function signatureToSend(query: {
  data?: SignaturePreview | undefined;
  isError: boolean;
  isFetching: boolean;
}): { signature_set?: SignatureSet } {
  const set = query.isError || query.isFetching ? null : query.data?.selected;
  return set ? { signature_set: set } : {};
}
