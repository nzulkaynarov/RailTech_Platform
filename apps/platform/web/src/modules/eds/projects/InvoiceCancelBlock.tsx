import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import type { ProjectInvoice } from "../../../shared/api/generated/model";
import { useCancelEdsProjectInvoice } from "../../../shared/api/generated/platform-bff";
import { ToggleRow } from "../../../shared/ui/FormParts";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { projectRef } from "./api";
import { useFailedText } from "./errors";
import { ReasonForm } from "./forms";
import { useApplyCard } from "./useProjectMutations";

/**
 * «Отменить счёт» в ряду действий строки счёта (DOC-CANCEL): кнопка есть, только когда ERP отдала действие `cancel` (нет оплат,
 * есть право `finance.invoice`). Причина обязательна — она и есть осознанный шаг, отдельного вопроса «вы уверены» нет;
 * отменённый счёт остаётся в проекте строкой «Отменён» с этой причиной.
 */
export function InvoiceCancelBlock({
  objectId,
  invoice,
  children,
}: {
  objectId: string;
  invoice: ProjectInvoice;
  /** Остальные кнопки строки счёта: «Отменить…» стоит последней в их ряду */
  children: ReactNode;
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
  const allowed = invoice.actions?.includes("cancel") === true;
  return (
    <ToggleRow
      long={false}
      size="small"
      before={children}
      items={
        allowed
          ? [
              {
                key: "cancel",
                label: t("invoice.cancel.button"),
                ariaLabel: t("invoice.cancel.label", { number: invoice.number }),
                open,
                danger: true,
                disabled: cancel.isPending,
                onToggle: (next) => {
                  setOpen(next);
                  setError(null);
                },
                content: (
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
                ),
              },
            ]
          : []
      }
    />
  );
}
