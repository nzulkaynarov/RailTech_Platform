import { useIsMutating } from "@tanstack/react-query";

import { getChooseMailSignatureMutationKey } from "../api/generated/platform-bff";

/** Набор запоминается: пока идёт запись, «Отправить» ждёт — письмо уйдёт с той подписью, что названа в строке. */
export function useSignatureSaving(): boolean {
  return useIsMutating({ mutationKey: getChooseMailSignatureMutationKey() }) > 0;
}
