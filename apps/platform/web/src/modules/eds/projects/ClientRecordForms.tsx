import { Button, Input } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import type { OnBehalfChannel, ProjectCard } from "../../../shared/api/generated/model";
import {
  useRecordEdsProjectContractRemarks,
  useUploadEdsProjectContractRemarksFile,
} from "../../../shared/api/generated/platform-bff";
import { companyToday } from "../../../shared/lib/dates";
import { DateField } from "../../../shared/ui/DateField";
import { FileField } from "../../../shared/ui/FileField";
import { ErrorNote, FormField } from "../../../shared/ui/FormParts";
import { OnBehalfFields } from "../../../shared/ui/OnBehalf";
import { projectRef } from "./api";
import { useFailedText } from "./errors";

// x-free-text: counterparty_person — клиент без Кабинета: записи контакта нет, кто сообщил, вписывает сотрудник (ЕД-6)

const REMARKS_ACCEPT = ".docx,.xlsx";
const REMARKS_MAX_BYTES = 20 * 1024 * 1024;

/** Откуда запись «со слов клиента» (КЛИЕНТ-ЗАМЕЧАНИЯ): как клиент сообщил, кто у клиента и когда (не позже сегодня). */
export interface Attribution {
  channel: OnBehalfChannel;
  counterparty_person: string;
  occurred_on: string;
}

function useAttribution() {
  const ids = { channel: useId(), person: useId(), date: useId() };
  const today = companyToday();
  const [channel, setChannel] = useState<OnBehalfChannel | null>(null);
  const [person, setPerson] = useState("");
  const [occurredOn, setOccurredOn] = useState(today);
  const [touched, setTouched] = useState(false);
  const touch = () => {
    setTouched(true);
  };
  const ready =
    channel !== null && person.trim() !== "" && occurredOn !== "" && occurredOn <= today;
  const value = (): Attribution | null =>
    channel !== null && ready
      ? { channel, counterparty_person: person.trim(), occurred_on: occurredOn }
      : null;
  const fields = (
    <>
      <OnBehalfFields
        ids={ids}
        channel={channel}
        person={person}
        touched={touched}
        onChannel={setChannel}
        onPerson={setPerson}
      />
      <DateFields id={ids.date} value={occurredOn} max={today} onChange={setOccurredOn} />
    </>
  );
  return { fields, ready, value, touch };
}

function DateFields({
  id,
  value,
  max,
  onChange,
}: {
  id: string;
  value: string;
  max: string;
  onChange: (value: string) => void;
}) {
  const { t } = useTranslation("projects");
  return (
    <FormField id={id} label={t("contract.record.date")}>
      <DateField id={id} value={value} max={max} onChange={onChange} />
    </FormField>
  );
}

/**
 * «Записать отказ клиента от продления» / «Записать: клиент вернул продление» (КЛИЕНТ-ЗАМЕЧАНИЯ): клиент без Кабинета
 * сообщил письмом, по телефону или на бумаге. Канал, лицо у клиента и дата обязательны; срок отказа и права проверяет ERP.
 */
export function RecordRenewalForm({
  action,
  busy,
  error,
  onSubmit,
  onCancel,
}: {
  action: "record_client_decline" | "record_client_restore";
  busy: boolean;
  error: string | null;
  onSubmit: (attribution: Attribution) => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation("projects");
  const attribution = useAttribution();
  return (
    <form
      className="pf-fp-form pf-fp-column"
      aria-label={t(`contract.record.${action}.title`)}
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        if (busy) return;
        attribution.touch();
        const value = attribution.value();
        if (value) onSubmit(value);
      }}
    >
      <p className="pf-hint">{t(`contract.record.${action}.hint`)}</p>
      {attribution.fields}
      <ErrorNote message={error} />
      <div className="pf-fp-row">
        <Button type="primary" htmlType="submit" loading={busy} disabled={busy}>
          {t(`contract.record.${action}.submit`)}
        </Button>
        <Button onClick={onCancel} disabled={busy}>
          {t("contract.record.cancel")}
        </Button>
      </div>
    </form>
  );
}

/**
 * «Записать замечания клиента» (КЛИЕНТ-ЗАМЕЧАНИЯ): клиент без Кабинета сообщил замечания к договору. Сотрудник называет,
 * как и кто у клиента сообщил и когда, пишет замечания и, если клиент прислал свою редакцию, прикладывает её (DOCX или
 * XLSX): она идёт на согласование ответственных, как из Кабинета. Дальше — тот же путь «Согласен» / «Не согласен».
 */
export function RecordRemarksForm({
  objectId,
  busy,
  onRecorded,
  onCancel,
}: {
  objectId: string;
  busy: boolean;
  onRecorded: (card: ProjectCard) => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation("projects");
  const failedText = useFailedText();
  const ids = { comment: useId(), file: useId() };
  const attribution = useAttribution();
  const [comment, setComment] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [touched, setTouched] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const options = {
    onSuccess: onRecorded,
    onError: (e: unknown) => {
      failedText(e, setError);
    },
  };
  const plain = useRecordEdsProjectContractRemarks({ mutation: options });
  const withFile = useUploadEdsProjectContractRemarksFile({ mutation: options });
  const working = plain.isPending || withFile.isPending || busy;
  const commentMissing = touched && comment.trim() === "";
  return (
    <form
      className="pf-fp-form pf-fp-column"
      aria-label={t("contract.record.remarks.title")}
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        if (working) return;
        setTouched(true);
        attribution.touch();
        const value = attribution.value();
        if (!value || comment.trim() === "") return;
        setError(null);
        const data = { ...value, comment: comment.trim() };
        const ref = projectRef(objectId);
        if (file) withFile.mutate({ ref, data: { ...data, file } });
        else plain.mutate({ ref, data });
      }}
    >
      <p className="pf-hint">{t("contract.record.remarks.hint")}</p>
      {attribution.fields}
      <FormField
        id={ids.comment}
        label={t("contract.record.remarks.comment")}
        hint={commentMissing ? t("contract.record.remarks.commentRequired") : undefined}
      >
        <Input.TextArea
          id={ids.comment}
          rows={4}
          maxLength={4000}
          status={commentMissing ? "error" : undefined}
          value={comment}
          onChange={(event) => {
            setComment(event.target.value);
          }}
        />
      </FormField>
      <FormField
        id={ids.file}
        label={t("contract.record.remarks.file")}
        hint={t("contract.record.remarks.fileHint")}
      >
        <FileField
          id={ids.file}
          value={file ? [file] : []}
          accept={REMARKS_ACCEPT}
          maxSize={REMARKS_MAX_BYTES}
          aria-describedby={`${ids.file}-hint`}
          onChange={(files) => {
            setFile(files[0] ?? null);
          }}
        />
      </FormField>
      <ErrorNote message={error} />
      <div className="pf-fp-row">
        <Button type="primary" htmlType="submit" loading={working} disabled={working}>
          {t("contract.record.remarks.submit")}
        </Button>
        <Button onClick={onCancel} disabled={working}>
          {t("contract.record.cancel")}
        </Button>
      </div>
    </form>
  );
}
