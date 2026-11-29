import { Button, Input, Select } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../../shared/api/errors";
import type { QuoteApprovalCard, QuoteHandOverHow } from "../../../shared/api/generated/model";
import { useHandOverQuoteToClient } from "../../../shared/api/generated/platform-bff";
import { companyToday } from "../../../shared/lib/dates";
import { DateField } from "../../../shared/ui/DateField";
import { Dialog } from "../../../shared/ui/Dialog";
import { FileField } from "../../../shared/ui/FileField";
import { ErrorNote, FormField } from "../../../shared/ui/FormParts";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { useRefreshApprovals } from "../decision/errors";

const HOW: readonly QuoteHandOverHow[] = ["in_person", "paper", "messenger", "other"];
const FILE_ACCEPT = ".pdf,.jpg,.jpeg,.png,.webp,.gif,.doc,.docx,.xls,.xlsx,.csv,.txt";
const FILE_MAX = 20 * 1024 * 1024;

/** Текст отказа BFF: сообщение сервера словами, иначе — причина из справочника причин отправки. */
function failureText(error: unknown, fallback: string): string {
  return error instanceof ApiError && error.message ? error.message : fallback;
}

/**
 * «Передано клиенту» (КЛИЕНТ-ЗА-1): менеджер сам отдал КП клиенту — лично, на бумаге, в мессенджере. Способ отправки рядом с
 * почтой и Telegram, но без канала: клиенту без e-mail, Telegram и кабинета это единственный путь, и он идёт первым (`primary`).
 * Диалог: как, кому, когда, файл (по желанию). После записи КП «отправлено» и работает «Клиент принял / отклонил».
 */
export function HandOverButton({ quote, primary }: { quote: QuoteApprovalCard; primary: boolean }) {
  const { t } = useTranslation("quotes");
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button
        type={primary ? "primary" : "default"}
        onClick={() => {
          setOpen(true);
        }}
      >
        {t("card.delivery.handOver.action")}
      </Button>
      {open ? (
        <HandOverDialog
          quote={quote}
          onClose={() => {
            setOpen(false);
          }}
        />
      ) : null}
    </>
  );
}

function HandOverDialog({ quote, onClose }: { quote: QuoteApprovalCard; onClose: () => void }) {
  const { t } = useTranslation("quotes");
  const notify = useNotify();
  const refresh = useRefreshApprovals();
  const today = companyToday();
  const ids = { how: useId(), to: useId(), date: useId(), note: useId(), file: useId() };
  const [how, setHow] = useState<QuoteHandOverHow | null>(null);
  const [to, setTo] = useState(quote.channels?.contact_name ?? "");
  const [occurredOn, setOccurredOn] = useState(today);
  const [note, setNote] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [touched, setTouched] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const handOver = useHandOverQuoteToClient({
    mutation: {
      onSuccess: () => {
        void refresh();
        notify.success(t("card.delivery.handOver.done"));
        onClose();
      },
      onError: (error) => {
        void refresh();
        const reason = error instanceof ApiError ? error.details["reason"] : null;
        const known = typeof reason === "string" ? `card.delivery.reason.${reason}` : null;
        setFailure(
          t("card.delivery.handOver.failed", {
            reason: failureText(error, known ? t(known) : t("card.delivery.reason.send_failed")),
          }),
        );
      },
    },
  });
  const badDate = !occurredOn || occurredOn > today;
  const noTo = !to.trim();
  const submit = () => {
    setTouched(true);
    if (!how || noTo || badDate) return;
    setFailure(null);
    const file = files[0];
    handOver.mutate({
      id: quote.id,
      data: {
        how,
        to_name: to.trim(),
        occurred_on: occurredOn,
        ...(note.trim() ? { note: note.trim() } : {}),
        ...(file ? { file } : {}),
      },
    });
  };
  const title = t("card.delivery.handOver.title");
  return (
    <Dialog
      open
      title={title}
      onCancel={onClose}
      footer={[
        <Button key="cancel" onClick={onClose}>
          {t("card.delivery.handOver.cancel")}
        </Button>,
        <Button key="submit" type="primary" loading={handOver.isPending} onClick={submit}>
          {t("card.delivery.handOver.submit")}
        </Button>,
      ]}
    >
      <form
        className="pf-fp-form"
        aria-label={title}
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        <FormField
          id={ids.how}
          label={t("card.delivery.handOver.how")}
          hint={touched && !how ? t("card.delivery.handOver.howRequired") : undefined}
        >
          <Select
            id={ids.how}
            status={touched && !how ? "error" : undefined}
            placeholder={t("card.delivery.handOver.howPlaceholder")}
            value={how}
            onChange={setHow}
            options={HOW.map((value) => ({
              value,
              label: t(`card.delivery.handOver.options.${value}`),
            }))}
            style={{ width: "100%" }}
          />
        </FormField>
        <FormField
          id={ids.to}
          label={t("card.delivery.handOver.to")}
          hint={touched && noTo ? t("card.delivery.handOver.toRequired") : undefined}
        >
          <Input
            id={ids.to}
            aria-required
            status={touched && noTo ? "error" : undefined}
            maxLength={200}
            value={to}
            onChange={(event) => {
              setTo(event.target.value);
            }}
          />
        </FormField>
        <FormField
          id={ids.date}
          label={t("card.delivery.handOver.date")}
          hint={touched && badDate ? t("card.delivery.handOver.dateRequired") : undefined}
        >
          <DateField
            id={ids.date}
            aria-required
            allowClear={false}
            max={today}
            status={touched && badDate ? "error" : undefined}
            value={occurredOn}
            onChange={setOccurredOn}
          />
        </FormField>
        <FormField id={ids.note} label={t("card.delivery.handOver.note")}>
          <Input
            id={ids.note}
            maxLength={200}
            value={note}
            onChange={(event) => {
              setNote(event.target.value);
            }}
          />
        </FormField>
        <FormField
          id={ids.file}
          label={t("card.delivery.handOver.file")}
          hint={t("card.delivery.handOver.fileHint")}
        >
          <FileField
            id={ids.file}
            value={files}
            onChange={setFiles}
            accept={FILE_ACCEPT}
            maxSize={FILE_MAX}
            aria-describedby={`${ids.file}-hint`}
          />
        </FormField>
        <ErrorNote message={failure} />
      </form>
    </Dialog>
  );
}
