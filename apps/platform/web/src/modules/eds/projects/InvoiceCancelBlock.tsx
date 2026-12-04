import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { ProjectInvoice } from "../../../shared/api/generated/model";
import { useCancelEdsProjectInvoice } from "../../../shared/api/generated/platform-bff";
import { ActionToggle } from "../../../shared/ui/FormParts";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { projectRef } from "./api";
import { useFailedText } from "./errors";
import { ReasonForm } from "./forms";
import { useApplyCard } from "./useProjectMutations";

/**
 * «Отменить счёт» под строкой документа (DOC-CANCEL): блок есть, только когда ERP отдала действие `cancel` (нет оплат,
 * есть право `finance.invoice`). Причина обязательна — она и есть осознанный шаг, отдельного вопроса «вы уверены» нет;
 * отменённый счёт остаётся в проекте строкой «Отменён» с этой причиной.
 */
export function InvoiceCancelBlock({
  objectId,
  invoice,
}: {
  objectId: string;
  invoice: ProjectInvoice;
}) {
  const { t } = useTranslation("projects");
  const failedText = useFailedText();
  const notify = useNotify();
  const apply = useApplyCard(objectId);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const cancel = useCancelEdsProjectInvoice({
    mutation: {
      onError: (e) => {
        failedText(e, setError);
      },
    },
  });
  if (!invoice.actions?.includes("cancel")) return null;
  return (
    <li className="pf-doc pf-doc--detail">
      <ActionToggle
        label={t("invoice.cancel.button")}
        ariaLabel={t("invoice.cancel.label", { number: invoice.number })}
        open={open}
        hideWhenOpen
        danger
        disabled={cancel.isPending}
        onToggle={(next) => {
          setOpen(next);
          setError(null);
        }}
      >
        <ReasonForm
          labels={{
            title: t("invoice.cancel.title"),
            label: t("invoice.cancel.reason.label"),
            hint: t("invoice.cancel.reason.hint"),
            submit: t("invoice.cancel.submit"),
            cancel: t("invoice.cancel.cancel"),
            disabled: t("invoice.cancel.disabled"),
          }}
          busy={cancel.isPending}
          error={open ? error : null}
          onSubmit={(reason) => {
            setError(null);
            cancel.mutate(
              { ref: projectRef(objectId), invoiceId: invoice.id, data: { reason } },
              {
                onSuccess: (next) => {
                  setOpen(false);
                  apply(next);
                  notify.success(t("invoice.cancel.done"));
                },
              },
            );
          }}
          onCancel={() => {
            setOpen(false);
            setError(null);
          }}
        />
      </ActionToggle>
    </li>
  );
}
