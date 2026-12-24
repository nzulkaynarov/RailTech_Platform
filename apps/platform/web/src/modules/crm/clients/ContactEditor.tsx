import { Button, Input } from "antd";
import { useEffect, useId, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../../shared/api/errors";
import {
  useAddCrmClientContact,
  useEditCounterpartyContact,
  useRevealCounterpartyContacts,
} from "../../../shared/api/generated/platform-bff";
import { ErrorNote, FormField } from "../../../shared/ui/FormParts";
import { matchedContactOf } from "../common/errors";

import "./contact-editor.css";

export interface EditedContact {
  position: string | null;
  has_email: boolean;
  has_phone: boolean;
}

type Fields = { name: string; email: string; phone: string; position: string };

/** Причина отказа для подписи под формой: занятый адрес и неверный формат называются, остальное — общей строкой. */
function failureKey(
  error: unknown,
):
  | "contact_exists"
  | "invalid_email"
  | "invalid_phone"
  | "erp_unavailable"
  | "contact_other_company"
  | "contact_refused"
  | "contact_busy"
  | "other" {
  const reason = error instanceof ApiError ? error.details["reason"] : null;
  // CRM называет занятый адрес `email_taken`, ERP — `contact_exists`: для сотрудника это одно и то же
  if (reason === "email_taken") return "contact_exists";
  return reason === "contact_exists" ||
    reason === "invalid_email" ||
    reason === "invalid_phone" ||
    reason === "erp_unavailable" ||
    reason === "contact_other_company" ||
    reason === "contact_refused" ||
    reason === "contact_busy"
    ? reason
    : "other";
}

interface FormProps {
  label: string;
  fields: Fields;
  onChange: (key: keyof Fields) => (value: string) => void;
  failed: ReturnType<typeof failureKey> | null;
  /** Поле «ФИО» — только при добавлении человека */
  withName?: boolean;
  saveLabel: string;
  canSave: boolean;
  saving: boolean;
  onSubmit: () => void;
  onCancel: () => void;
  /** Текст под полями: отказ или «Похоже на …» */
  note?: ReactNode;
}

/** Поля и кнопки формы контакта — одни и те же для правки и для добавления человека. */
function ContactForm({
  label,
  fields,
  onChange,
  failed,
  withName,
  saveLabel,
  canSave,
  saving,
  onSubmit,
  onCancel,
  note,
}: FormProps) {
  const { t } = useTranslation("clients");
  const id = useId();
  return (
    <form
      className="pf-contact-editor"
      noValidate
      aria-label={label}
      onSubmit={(event) => {
        event.preventDefault();
        if (canSave) onSubmit();
      }}
    >
      {withName ? (
        <FormField id={`${id}-name`} label={t("counterparty.people.editor.name")}>
          <Input
            id={`${id}-name`}
            autoComplete="off"
            autoFocus
            maxLength={255}
            value={fields.name}
            onChange={(event) => {
              onChange("name")(event.target.value);
            }}
          />
        </FormField>
      ) : null}
      <FormField id={`${id}-email`} label={t("counterparty.people.editor.email")}>
        <Input
          id={`${id}-email`}
          type="email"
          autoComplete="off"
          autoFocus={!withName}
          maxLength={254}
          value={fields.email}
          status={failed === "contact_exists" || failed === "invalid_email" ? "error" : undefined}
          onChange={(event) => {
            onChange("email")(event.target.value);
          }}
        />
      </FormField>
      <FormField id={`${id}-phone`} label={t("counterparty.people.editor.phone")}>
        <Input
          id={`${id}-phone`}
          type="tel"
          autoComplete="off"
          maxLength={50}
          value={fields.phone}
          status={failed === "invalid_phone" ? "error" : undefined}
          onChange={(event) => {
            onChange("phone")(event.target.value);
          }}
        />
      </FormField>
      <FormField id={`${id}-position`} label={t("counterparty.people.editor.position")}>
        <Input
          id={`${id}-position`}
          maxLength={255}
          value={fields.position}
          onChange={(event) => {
            onChange("position")(event.target.value);
          }}
        />
      </FormField>
      {note}
      <div className="pf-contact-editor-actions">
        <Button type="primary" htmlType="submit" loading={saving} disabled={!canSave}>
          {saveLabel}
        </Button>
        <Button onClick={onCancel}>{t("counterparty.people.editor.cancel")}</Button>
      </div>
    </form>
  );
}

/**
 * Правка контакта клиента в его карточке (КОНТ-1): e-mail, телефон, должность. Значения подставляются по нажатию — тем же
 * показом контактов, что и в «Людях» (он пишется в журнал); не показались — поля пустые, правка всё равно возможна.
 * Отправляются только изменённые поля; отказ называет причину (адрес занят, формат).
 */
export function ContactEditor({
  personId,
  name,
  position,
  onSaved,
  onCancel,
}: {
  personId: string;
  name: string;
  position: string | null;
  onSaved: (done: EditedContact) => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation("clients");
  const [start, setStart] = useState<Fields | null>(null);
  const [fields, setFields] = useState<Fields>({
    name: "",
    email: "",
    phone: "",
    position: position ?? "",
  });
  const reveal = useRevealCounterpartyContacts();
  const save = useEditCounterpartyContact();
  const { mutate: showContacts } = reveal;

  // Подстановка текущих значений — один раз при открытии формы
  useEffect(() => {
    showContacts(
      { id: personId },
      {
        onSettled: (found) => {
          const shown = {
            name: "",
            email: found?.email ?? "",
            phone: found?.phone ?? "",
            position: position ?? "",
          };
          setStart(shown);
          setFields((current) => ({
            name: "",
            email: current.email || shown.email,
            phone: current.phone || shown.phone,
            position: current.position || shown.position,
          }));
        },
      },
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps -- показ один раз на открытие, не на каждую смену должности
  }, [personId, showContacts]);

  const base = start ?? { name: "", email: "", phone: "", position: position ?? "" };
  const changed = (["email", "phone", "position"] as const).filter(
    (key) => fields[key].trim() !== base[key].trim(),
  );
  const failed = save.isError ? failureKey(save.error) : null;
  return (
    <ContactForm
      label={t("counterparty.people.editNamed", { name })}
      fields={fields}
      onChange={(key) => (value) => {
        setFields((current) => ({ ...current, [key]: value }));
      }}
      failed={failed}
      saveLabel={t("counterparty.people.editor.save")}
      canSave={changed.length > 0}
      saving={save.isPending}
      onSubmit={() => {
        const data = Object.fromEntries(changed.map((key) => [key, fields[key].trim()]));
        save.mutate({ id: personId, data }, { onSuccess: onSaved });
      }}
      onCancel={onCancel}
      note={
        failed ? <ErrorNote message={t(`counterparty.people.editor.failed.${failed}`)} /> : null
      }
    />
  );
}

/**
 * Добавление человека клиенту (CP-ADD-PERSON): та же форма, что правка контакта, плюс ФИО. Контакты клиента ведёт CRM.
 * Совпал по почте или телефону с контактом компании — второго не создаём: «Похоже на …», выбор «Это он» (открыть
 * существующего) или, если совпал телефон или мессенджер, «Другой человек» (создать). Одна почта — один контакт:
 * при совпадении почты только «Это он». Сопоставляет сервер — тем же правилом, что в заявке.
 */
export function NewContactEditor({
  clientId,
  onCreated,
  onExisting,
  onCancel,
}: {
  clientId: number;
  onCreated: () => void;
  onExisting: (contactId: number) => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation("clients");
  const [fields, setFields] = useState<Fields>({ name: "", email: "", phone: "", position: "" });
  const add = useAddCrmClientContact();
  const match = add.isError ? matchedContactOf(add.error) : null;
  const failure = add.isError && !match ? failureKey(add.error) : null;
  const send = (newPerson: boolean) => {
    add.mutate(
      {
        id: clientId,
        data: {
          full_name: fields.name.trim(),
          email: fields.email.trim() || null,
          phone: fields.phone.trim() || null,
          position: fields.position.trim() || null,
          new_person: newPerson,
        },
      },
      { onSuccess: onCreated },
    );
  };
  return (
    <ContactForm
      label={t("card.newPerson")}
      withName
      fields={fields}
      onChange={(key) => (value) => {
        if (add.isError) add.reset();
        setFields((current) => ({ ...current, [key]: value }));
      }}
      failed={failure}
      saveLabel={t("counterparty.people.editor.create")}
      canSave={fields.name.trim().length > 0 && !match}
      saving={add.isPending}
      onSubmit={() => {
        send(false);
      }}
      onCancel={onCancel}
      note={
        match ? (
          <div className="pf-contact-editor-match" role="status">
            <strong>{t("card.similar", { name: match.name })}</strong>
            {match.channel === "email" ? (
              <span className="pf-hint">{t("card.similarEmailTaken", { name: match.name })}</span>
            ) : match.channel ? (
              <span className="pf-hint">
                {t(`card.similarBy.${match.channel}`, { defaultValue: "" })}
              </span>
            ) : null}
            <div className="pf-contact-editor-actions">
              <Button
                type="primary"
                onClick={() => {
                  onExisting(match.id);
                }}
              >
                {t("card.similarSame")}
              </Button>
              {match.channel === "email" ? null : (
                <Button
                  onClick={() => {
                    send(true);
                  }}
                >
                  {t("card.similarOther")}
                </Button>
              )}
            </div>
          </div>
        ) : failure ? (
          <ErrorNote
            message={t(
              failure === "other"
                ? "counterparty.people.editor.failed.other_create"
                : `counterparty.people.editor.failed.${failure}`,
            )}
          />
        ) : null
      }
    />
  );
}
