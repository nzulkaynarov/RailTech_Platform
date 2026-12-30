import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { statusReason } from "../../../shared/api/actionError";
import { isDocumentChanged } from "../../../shared/api/documentChanged";
import type { ProjectContract } from "../../../shared/api/generated/model";
import {
  getEdsProjectContractSendWindow,
  getGetEdsProjectContractSendWindowQueryKey,
  getGetEdsProjectQueryKey,
  useActEdsProjectContract,
} from "../../../shared/api/generated/platform-bff";
import { useFormat } from "../../../shared/lib/useFormat";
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
  opened,
  current,
  onClose,
}: {
  objectId: string;
  /** Договор, у которого нажали кнопку */
  opened: ProjectContract;
  /** Договор нынешней карточки: мог быть перерисован; `null` — отменён */
  current: ProjectContract | null;
  onClose: () => void;
}) {
  const { t } = useTranslation("projects");
  const { t: tui } = useTranslation("ui");
  const notify = useNotify();
  const client = useQueryClient();
  const apply = useApplyCard(objectId);
  const failedText = useFailedText();
  const ref = projectRef(objectId);
  const { date } = useFormat();
  // Номер и PDF — того договора, что есть сейчас
  const contract = current ?? opened;
  // Повтор отправки: договор уже у клиента на согласовании (OUT-D)
  const resend = opened.sent_to_client;
  const open = resend
    ? current?.can_resend === true
    : current?.status === "project" && !current.sent_to_client;
  let fact: string | undefined;
  if (current === null) fact = t("contract.sendFact.cancelled");
  else if (current.sent_to_client && !(resend && open)) {
    const sent = [...current.history]
      .reverse()
      .find((entry) => entry.code === "contract.sent_to_client");
    fact = sent
      ? t("contract.sendFact.sentOn", { date: date(sent.at) })
      : t("contract.sendFact.sent");
  }
  const [error, setError] = useState<string | null>(null);
  const [stale, setStale] = useState(false);
  const refresh = () =>
    client.invalidateQueries({ queryKey: getGetEdsProjectQueryKey(ref), exact: true });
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
      onError: async (e) => {
        if (isDocumentChanged(e)) {
          await refresh();
          setStale(true);
          return;
        }
        // ответ мог потеряться после отправки: карточка за окном должна это показать
        void refresh();
        if (statusReason(e) === "unavailable") setError(t("contract.sendFact.answerLost"));
        else failedText(e, setError);
      },
    },
  });
  return (
    <DocumentOutbox
      reference={`contract:${String(contract.id)}`}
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
      fact={fact}
      onStale={() => {
        void refresh();
      }}
      onReopen={
        open
          ? () => {
              setStale(false);
              setError(null);
            }
          : undefined
      }
      onOk={(token) => {
        setError(null);
        act.mutate({ ref, data: { action: "send_to_client", send_token: token } });
      }}
      onCancel={onClose}
    />
  );
}
