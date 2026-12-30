import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { statusReason } from "../../../shared/api/actionError";
import { isDocumentChanged } from "../../../shared/api/documentChanged";
import type { ProjectAct } from "../../../shared/api/generated/model";
import {
  getEdsProjectActSendWindow,
  getGetEdsProjectActSendWindowQueryKey,
  getGetEdsProjectQueryKey,
  useActEdsProjectAct,
} from "../../../shared/api/generated/platform-bff";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { DocumentOutbox } from "../../../shared/ui/DocumentOutbox";
import { fileUrl, projectRef } from "./api";
import { useFailedText } from "./errors";
import { FileLinks } from "./FileLinks";
import { useApplyCard } from "./useProjectMutations";

/** С чем открыто окно: «Выпустить акт», «Выпустить заново» или «Отправить» выпущенный. */
export type ActSendMode = "issue" | "reissue" | "send";

/**
 * Окно «Отправка» акта (OUTBOX): без него клиенту акт не уходит. Живёт выше строки акта: если акт аннулировали или
 * выпустили из другого места, строка меняется, а окно остаётся и говорит об этом.
 */
export function ActSendWindow({
  objectId,
  mode,
  act,
  onClose,
}: {
  objectId: string;
  mode: ActSendMode;
  /** Акт нынешней карточки; `null` — его нет */
  act: ProjectAct | null;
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
  const refresh = () =>
    client.invalidateQueries({ queryKey: getGetEdsProjectQueryKey(ref), exact: true });
  // Можно ли всё ещё сделать то, за чем открывали окно
  const open =
    mode === "issue"
      ? act === null
      : mode === "reissue"
        ? act?.status === "returned"
        : act?.status === "issued";
  let fact: string | undefined;
  if (!open) fact = mode === "issue" ? t("act.send.issuedFact") : t("act.send.cancelledFact");
  const run = useActEdsProjectAct({
    mutation: {
      onSuccess: (next, { data }) => {
        apply(next);
        const sent = next.act?.sent_to_client === true;
        if (mode === "send") notify.success(t("act.send.done"));
        else if (sent) notify.success(t(`act.done.${mode}`));
        // не отправлено — не зелёное (ui-standard §14.4)
        else if (data.send_token === undefined) notify.info(t("act.done.issueOnly"));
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
        if (statusReason(e) === "unavailable") setError(t("act.send.answerLost"));
        else failedText(e, setError);
      },
    },
  });
  const current = mode === "issue" ? null : act;
  const submit = (token?: string) => {
    setError(null);
    run.mutate({ ref, data: { action: mode, ...(token ? { send_token: token } : {}) } });
  };
  return (
    <DocumentOutbox
      reference={current ? `act:${String(current.id)}` : `project:${String(ref)}`}
      queryKey={getGetEdsProjectActSendWindowQueryKey(ref)}
      load={() => getEdsProjectActSendWindow(ref)}
      title={(data) => {
        const number = data?.number || current?.number || "";
        if (data?.reaches_nobody && mode !== "send") return tui("outbox.title.actIssueOnly");
        if (mode === "issue") return tui("outbox.title.actDraft");
        return tui(mode === "reissue" ? "outbox.title.actReissue" : "outbox.title.act", {
          number,
        });
      }}
      pdf={
        mode === "send" && current?.has_pdf ? (
          <FileLinks
            items={[
              {
                url: fileUrl(objectId, "act", current.id, "pdf"),
                label: t("act.files.pdf"),
                name: `${current.number}.pdf`,
              },
            ]}
          />
        ) : (
          tui("outbox.pdfOnRelease")
        )
      }
      loading={run.isPending}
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
        submit(token);
      }}
      {...(mode === "send"
        ? {}
        : {
            onIssueOnly: () => {
              submit();
            },
            issueOnlyLabel: tui("outbox.releaseOnly"),
          })}
      onCancel={onClose}
    />
  );
}
