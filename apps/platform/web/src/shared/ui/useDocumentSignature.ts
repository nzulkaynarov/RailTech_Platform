import type { SignatureRevealInLanguage } from "../api/generated/model";
import { useGetDocumentSignature, useRevealDocumentSignature } from "../api/generated/platform-bff";

/**
 * Подпись письма с документом (окно «Отправка»): набор каждому адресу читается сразу, а телефон и почта другого
 * сотрудника — только когда выбор открыли (сервер пишет показ в журнал).
 */
export function useDocumentSignature({
  to,
  language,
  executorId,
  enabled = true,
}: {
  to: string[];
  language: string;
  executorId: number | null | undefined;
  enabled?: boolean;
}) {
  const asked = {
    to,
    language: language as SignatureRevealInLanguage,
    ...(executorId != null ? { executor_id: executorId } : {}),
  };
  const query = useGetDocumentSignature(asked, {
    query: { enabled: enabled && to.length > 0 },
  });
  const reveal = useRevealDocumentSignature();
  return {
    preview: query.data,
    failed: query.isError,
    revealed: reveal.data?.options,
    revealFailed: reveal.isError,
    onOpen: () => {
      if (query.data?.options.some((option) => option.hidden)) reveal.mutate({ data: asked });
    },
  };
}
