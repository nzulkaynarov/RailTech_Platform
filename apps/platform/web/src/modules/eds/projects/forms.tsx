import { Button, Input, Upload } from "antd";
import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { formatFileSize } from "../../../shared/lib/fileSize";
import { ActionRow, ErrorNote, FormField } from "../../../shared/ui/FormParts";
import { scanProblem } from "./model";

const ACCEPT = ".pdf,.jpg,.jpeg,.png,.webp";

export interface ScanFormLabels {
  label: string;
  hint: string;
  submit: string;
  choose: string;
}

/**
 * Скан подписанного документа: файл выбирается, проверяется на месте (PDF или JPG, PNG, WEBP до 20 МБ) и уходит одной
 * кнопкой «Прикрепить скан → Подписан». Окончательно тип и сигнатуру проверяет ERP; ответ с ошибкой показывается словами.
 */
export function ScanForm({
  labels,
  busy,
  error,
  onSubmit,
  primary = true,
  onReady,
}: {
  labels: ScanFormLabels;
  busy: boolean;
  error: string | null;
  onSubmit: (file: File) => void;
  /** `false` — главное действие экрана сейчас другое */
  primary?: boolean;
  /** A file that can be attached is chosen — the submit button can be pressed */
  onReady?: (ready: boolean) => void;
}) {
  const { t, i18n } = useTranslation("projects");
  const id = useId();
  const [file, setFile] = useState<File | null>(null);
  const problem = file ? scanProblem(file) : null;
  const ready = file !== null && problem === null;
  useEffect(() => {
    onReady?.(ready);
  }, [ready, onReady]);

  return (
    <form
      className="pf-fp-form pf-fp-column"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        if (file && ready && !busy) onSubmit(file);
      }}
    >
      <FormField id={id} label={labels.label} hint={labels.hint}>
        <Upload
          id={id}
          accept={ACCEPT}
          maxCount={1}
          beforeUpload={(chosen) => {
            setFile(chosen);
            return false; // файл не уходит сам: его отправляет кнопка «Прикрепить скан → Подписан»
          }}
          onRemove={() => {
            setFile(null);
          }}
          fileList={file ? [{ uid: "scan", name: file.name, status: "done" }] : []}
          locale={{ removeFile: t("files.remove") }}
        >
          <Button>{t("files.choose")}</Button>
        </Upload>
      </FormField>
      {file ? (
        <p className="pf-hint" role="status">
          {t("files.selected", { name: file.name, size: formatFileSize(file.size, i18n.language) })}
        </p>
      ) : null}
      {problem === "tooLarge" ? <p className="pf-field-error">{t("files.tooLarge")}</p> : null}
      {problem === "wrongType" || problem === "empty" ? (
        <p className="pf-field-error">{t("files.wrongType")}</p>
      ) : null}
      <ErrorNote message={error} />
      <ActionRow>
        <Button
          type={primary ? "primary" : "default"}
          htmlType="submit"
          loading={busy}
          disabled={!ready || busy}
          aria-describedby={ready ? undefined : `${id}-choose`}
        >
          {labels.submit}
        </Button>
      </ActionRow>
      {ready ? null : (
        <p className="pf-hint" id={`${id}-choose`}>
          {labels.choose}
        </p>
      )}
    </form>
  );
}

export interface ReasonFormLabels {
  title: string;
  label: string;
  hint: string;
  submit: string;
  cancel: string;
  disabled: string;
}

/** Отказ или возврат со словами-причиной: причина обязательна, пока она пуста — кнопка неактивна с подписью почему. */
export function ReasonForm({
  labels,
  busy,
  error,
  onSubmit,
  onCancel,
}: {
  labels: ReasonFormLabels;
  busy: boolean;
  error: string | null;
  onSubmit: (reason: string) => void;
  onCancel: () => void;
}) {
  const id = useId();
  const [reason, setReason] = useState("");
  const text = reason.trim();
  return (
    <form
      className="pf-fp-form pf-fp-column"
      aria-label={labels.title}
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        if (text !== "" && !busy) onSubmit(text);
      }}
    >
      <FormField id={id} label={labels.label} hint={labels.hint}>
        <Input.TextArea
          id={id}
          value={reason}
          maxLength={1000}
          autoSize={{ minRows: 2, maxRows: 6 }}
          aria-describedby={`${id}-hint`}
          onChange={(event) => {
            setReason(event.target.value);
          }}
        />
      </FormField>
      <ErrorNote message={error} />
      <div className="pf-fp-row">
        <Button
          danger
          htmlType="submit"
          loading={busy}
          disabled={text === "" || busy}
          aria-describedby={text === "" ? `${id}-disabled` : undefined}
        >
          {labels.submit}
        </Button>
        <Button onClick={onCancel} disabled={busy}>
          {labels.cancel}
        </Button>
      </div>
      {text === "" ? (
        <p className="pf-hint" id={`${id}-disabled`}>
          {labels.disabled}
        </p>
      ) : null}
    </form>
  );
}

/** Необязательная заметка к действию («ЭДО, № 77»). */
export function NoteField({
  label,
  hint,
  placeholder,
  value,
  onChange,
}: {
  label: string;
  hint: string;
  placeholder: string;
  value: string;
  onChange: (value: string) => void;
}) {
  const id = useId();
  return (
    <FormField id={id} label={label} hint={hint}>
      <Input
        id={id}
        value={value}
        maxLength={500}
        placeholder={placeholder}
        aria-describedby={`${id}-hint`}
        onChange={(event) => {
          onChange(event.target.value);
        }}
      />
    </FormField>
  );
}
