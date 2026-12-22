import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { isDocumentChanged } from "../../../shared/api/documentChanged";
import {
  getEdsProjectContractSendWindow,
  getGetEdsProjectContractSendWindowQueryKey,
  getGetEdsProjectQueryKey,
  useActEdsProjectContract,
} from "../../../shared/api/generated/platform-bff";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { DocumentOutbox } from "../../../shared/ui/DocumentOutbox";
import { fileUrl, projectRef } from "./api";
import { useFailedText } from "./errors";
import { FileLinks } from "./FileLinks";
import { useApplyCard } from "./useProjectMutations";

/**
 * Окно «Отправка» договора («На согласование клиенту», OUTBOX). Живёт выше строки договора: если договор отменили, пока
 * окно открыто, строка исчезает после обновления карточки, а окно остаётся и говорит об этом.
 */
export function ContractSendWindow({
  objectId,
  contract,
  onClose,
}: {
  objectId: string;
  contract: { id: number; number: string; has_pdf: boolean };
  onClose: () => void;
}) {
  const { t } = useTranslation("projects");
  const { t: tui } = useTranslation("ui");
  const notify = useNotify();
  const client = useQueryClient();
  const apply = useApplyCard(objectId);
  const failedText = useFailedText();
  const ref = projectRef(objectId);
  const [error, setError] = useState<string | null>(null);
  const [stale, setStale] = useState(false);
  const refresh = () => {
    void client.invalidateQueries({ queryKey: getGetEdsProjectQueryKey(ref), exact: true });
  };
  const act = useActEdsProjectContract({
    mutation: {
      onSuccess: (next) => {
        apply(next);
        // a send that did not happen is never green (ui-standard §14.4, §17.2)
        if (next.contract?.client_reachable === false) {
          notify.info(t("contract.done.send_to_client_unreached"));
        } else notify.success(t("contract.done.send_to_client"));
        onClose();
      },
      onError: (e) => {
        if (isDocumentChanged(e)) {
          setStale(true);
          refresh();
        } else failedText(e, setError);
      },
    },
  });
  return (
    <DocumentOutbox
      queryKey={getGetEdsProjectContractSendWindowQueryKey(ref)}
      load={() => getEdsProjectContractSendWindow(ref)}
      title={(window) =>
        tui("outbox.title.contract", { number: window?.number ?? contract.number })
      }
      pdf={
        contract.has_pdf ? (
          <FileLinks
            items={[
              {
                url: fileUrl(objectId, "contract", contract.id, "pdf"),
                label: t("card.documents.file"),
                name: `${contract.number}.pdf`,
              },
            ]}
          />
        ) : (
          tui("outbox.pdfOnIssue")
        )
      }
      loading={act.isPending}
      error={error}
      stale={stale}
      onStale={refresh}
      onReopen={() => {
        setStale(false);
        setError(null);
      }}
      onOk={(token) => {
        setError(null);
        act.mutate({ ref, data: { action: "send_to_client", send_token: token } });
      }}
      onCancel={onClose}
    />
  );
}
