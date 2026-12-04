import { Button } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { ProjectInvoice } from "../../../shared/api/generated/model";
import { useCancelEdsProjectInvoice } from "../../../shared/api/generated/platform-bff";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { useConfirmAction } from "../../../shared/ui/useConfirmAction";
import { projectRef } from "./api";
import { useFailedText } from "./errors";
import { useApplyCard } from "./useProjectMutations";

/**
 * «Отменить счёт» в строке документа (DOC-CANCEL): кнопка есть, только когда ERP отдала действие `cancel`
 * (нет оплат, есть право). Отмена необратима — один вопрос (`useConfirmAction`); причина не нужна, счёт уходит из карточки.
 */
export function InvoiceCancelButton({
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
  const confirmAction = useConfirmAction();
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
    <>
      <Button
        size="small"
        danger
        loading={cancel.isPending}
        disabled={cancel.isPending}
        aria-label={t("invoice.cancel.label", { number: invoice.number })}
        onClick={() => {
          confirmAction({
            action: t("invoice.cancel.ok"),
            object: invoice.number,
            danger: true,
            irreversible: "отмена счёта",
            onConfirm: () => {
              setError(null);
              cancel.mutate(
                { ref: projectRef(objectId), invoiceId: invoice.id },
                {
                  onSuccess: (next) => {
                    apply(next);
                    notify.success(t("invoice.cancel.done"));
                  },
                },
              );
            },
          });
        }}
      >
        {t("invoice.cancel.button")}
      </Button>
      {error ? (
        <p className="pf-field-error" role="alert">
          {error}
        </p>
      ) : null}
    </>
  );
}
