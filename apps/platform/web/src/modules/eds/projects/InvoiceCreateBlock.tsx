import { Button, Input } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import type { ProjectCard } from "../../../shared/api/generated/model";
import { useCreateEdsProjectInvoice } from "../../../shared/api/generated/platform-bff";
import { ActionToggle, ErrorNote, FormField } from "../../../shared/ui/FormParts";
import { FormColumns } from "../../../shared/ui/PageFrame";
import { MissingRequisites } from "../payments/MissingRequisites";
import { type Requisite, isRequisitesRefusal, missingRequisites } from "../payments/requisites";
import { projectRef } from "./api";
import { useFailedText } from "./errors";
import { useApplyCard } from "./useProjectMutations";

const AMOUNT = /^\d{1,12}([.,]\d{1,2})?$/;

/** Сумма как её пишет человек («1 500,50») → строка для BFF (`1500.50`); не число больше нуля — `null`. */
function parseAmount(raw: string): string | null {
  const text = raw.replace(/\s/g, "");
  if (!AMOUNT.test(text)) return null;
  const value = text.replace(",", ".");
  return Number(value) > 0 ? value : null;
}

/**
 * «Выставить счёт» вручную (DOC-CANCEL): сумма без НДС, назначение и необязательный срок. НДС по настройке компании и
 * номер по правилу нумерации ставит ERP. Нужен, когда живого счёта нет — например, единственный счёт отменили: без него
 * проект встаёт. Блок есть, только когда ERP отдала `can_create_invoice` (право `finance.invoice`, проект не выполнен).
 * Сумма предзаполнена суммой принятого КП без НДС (`suggestedAmount`); пустого поля, которое человек переписывает с экрана
 * КП, нет.
 */
export function InvoiceCreateBlock({
  objectId,
  suggestedAmount,
  hasDraft = false,
  onCreated,
}: {
  objectId: string;
  /** Сумма принятого КП без НДС («1500.00»): форма открывается с ней, человек правит как нужно (QUOTE-V2-CLIENT) */
  suggestedAmount?: string | null;
  /** По проекту уже есть черновик счёта: его выставляют, а не заводят второй */
  hasDraft?: boolean;
  /** Счёт выставлен: сказать, что клиент его не видит, и дать отправить */
  onCreated: (card: ProjectCard) => void;
}) {
  const { t } = useTranslation("projects");
  const failedText = useFailedText();
  const apply = useApplyCard(objectId);
  const id = useId();
  const [open, setOpen] = useState(false);
  const prefill = suggestedAmount && parseAmount(suggestedAmount) !== null ? suggestedAmount : "";
  const [amount, setAmount] = useState(prefill);
  const [purpose, setPurpose] = useState("");
  const [due, setDue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [missing, setMissing] = useState<Requisite[]>([]);
  const create = useCreateEdsProjectInvoice({
    mutation: {
      onError: (e) => {
        // Нет реквизитов компании: список недостающего и куда идти — вместо общей фразы (LIST 8)
        const list = isRequisitesRefusal(e) ? missingRequisites(e) : [];
        setMissing(list);
        if (list.length > 0) setError(null);
        else failedText(e, setError);
      },
    },
  });
  const sum = parseAmount(amount);
  const days = due.trim() === "" ? null : Number(due);
  const dueOk = days === null || (Number.isInteger(days) && days >= 1 && days <= 365);
  const ready = sum !== null && purpose.trim() !== "" && dueOk;
  const reset = () => {
    setOpen(false);
    setAmount(prefill);
    setPurpose("");
    setDue("");
    setError(null);
    setMissing([]);
  };
  return (
    <li className="pf-doc pf-doc--detail">
      <ActionToggle
        label={t(hasDraft ? "invoice.create.another" : "invoice.create.toggle")}
        quiet={hasDraft}
        open={open}
        hideWhenOpen
        disabled={create.isPending}
        onToggle={(next) => {
          setOpen(next);
          setError(null);
        }}
      >
        <form
          className="pf-fp-form"
          aria-label={t("invoice.create.title")}
          noValidate
          onSubmit={(event) => {
            event.preventDefault();
            if (!ready || create.isPending) return;
            setError(null);
            setMissing([]);
            create.mutate(
              {
                ref: projectRef(objectId),
                data: {
                  amount: sum,
                  purpose: purpose.trim(),
                  ...(days === null ? {} : { due_days: days }),
                },
              },
              {
                onSuccess: (next) => {
                  reset();
                  apply(next);
                  onCreated(next);
                },
              },
            );
          }}
        >
          <FormColumns>
            <FormField
              id={`${id}-amount`}
              label={t("invoice.create.amount.label")}
              hint={t("invoice.create.amount.hint")}
            >
              <Input
                id={`${id}-amount`}
                inputMode="decimal"
                value={amount}
                maxLength={16}
                aria-describedby={`${id}-amount-hint`}
                onChange={(event) => {
                  setAmount(event.target.value);
                }}
              />
            </FormField>
            <FormField
              id={`${id}-purpose`}
              label={t("invoice.create.purpose.label")}
              hint={t("invoice.create.purpose.hint")}
            >
              <Input
                className="pf-w-long"
                id={`${id}-purpose`}
                value={purpose}
                maxLength={500}
                aria-describedby={`${id}-purpose-hint`}
                onChange={(event) => {
                  setPurpose(event.target.value);
                }}
              />
            </FormField>
            <FormField
              id={`${id}-due`}
              label={t("invoice.create.due.label")}
              hint={t("invoice.create.due.hint")}
            >
              <Input
                id={`${id}-due`}
                inputMode="numeric"
                value={due}
                maxLength={3}
                aria-describedby={`${id}-due-hint`}
                onChange={(event) => {
                  setDue(event.target.value);
                }}
              />
            </FormField>
          </FormColumns>
          {missing.length > 0 ? <MissingRequisites missing={missing} /> : null}
          <ErrorNote message={error} />
          <div className="pf-fp-row">
            <Button
              type="primary"
              htmlType="submit"
              loading={create.isPending}
              disabled={!ready || create.isPending}
              aria-describedby={ready ? undefined : `${id}-disabled`}
            >
              {t("invoice.create.submit")}
            </Button>
            <Button onClick={reset} disabled={create.isPending}>
              {t("invoice.create.cancel")}
            </Button>
          </div>
          {ready ? null : (
            <p className="pf-hint" id={`${id}-disabled`}>
              {t("invoice.create.disabled")}
            </p>
          )}
        </form>
      </ActionToggle>
    </li>
  );
}
