import { Button, Input } from "antd";
import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../../shared/api/errors";
import {
  useEditCounterpartyContact,
  useRevealCounterpartyContacts,
} from "../../../shared/api/generated/platform-bff";
import { ErrorNote, FormField } from "../../../shared/ui/FormParts";

import "./contact-editor.css";

export interface EditedContact {
  position: string | null;
  has_email: boolean;
  has_phone: boolean;
}

type Fields = { email: string; phone: string; position: string };

/** Причина отказа для подписи под формой: занятый адрес и неверный формат называются, остальное — общей строкой. */
function failureKey(
  error: unknown,
): "contact_exists" | "invalid_email" | "invalid_phone" | "other" {
  const reason = error instanceof ApiError ? error.details["reason"] : null;
  return reason === "contact_exists" || reason === "invalid_email" || reason === "invalid_phone"
    ? reason
    : "other";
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
  const id = useId();
  const [start, setStart] = useState<Fields | null>(null);
  const [fields, setFields] = useState<Fields>({ email: "", phone: "", position: position ?? "" });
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
            email: found?.email ?? "",
            phone: found?.phone ?? "",
            position: position ?? "",
          };
          setStart(shown);
          setFields((current) => ({
            email: current.email || shown.email,
            phone: current.phone || shown.phone,
            position: current.position || shown.position,
          }));
        },
      },
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps -- показ один раз на открытие, не на каждую смену должности
  }, [personId, showContacts]);

  const base = start ?? { email: "", phone: "", position: position ?? "" };
  const changed = (Object.keys(fields) as (keyof Fields)[]).filter(
    (key) => fields[key].trim() !== base[key].trim(),
  );
  const submit = () => {
    const data = Object.fromEntries(changed.map((key) => [key, fields[key].trim()]));
    save.mutate({ id: personId, data }, { onSuccess: onSaved });
  };
  const set = (key: keyof Fields) => (value: string) => {
    setFields((current) => ({ ...current, [key]: value }));
  };
  const failed = save.isError ? failureKey(save.error) : null;
  return (
    <form
      className="pf-contact-editor"
      noValidate
      aria-label={t("counterparty.people.editNamed", { name })}
      onSubmit={(event) => {
        event.preventDefault();
        if (changed.length) submit();
      }}
    >
      <FormField id={`${id}-email`} label={t("counterparty.people.editor.email")}>
        <Input
          id={`${id}-email`}
          type="email"
          autoComplete="off"
          autoFocus
          maxLength={254}
          value={fields.email}
          status={failed === "contact_exists" || failed === "invalid_email" ? "error" : undefined}
          onChange={(event) => {
            set("email")(event.target.value);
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
            set("phone")(event.target.value);
          }}
        />
      </FormField>
      <FormField id={`${id}-position`} label={t("counterparty.people.editor.position")}>
        <Input
          id={`${id}-position`}
          maxLength={255}
          value={fields.position}
          onChange={(event) => {
            set("position")(event.target.value);
          }}
        />
      </FormField>
      {failed ? <ErrorNote message={t(`counterparty.people.editor.failed.${failed}`)} /> : null}
      <div className="pf-contact-editor-actions">
        <Button
          type="primary"
          htmlType="submit"
          loading={save.isPending}
          disabled={!changed.length}
        >
          {t("counterparty.people.editor.save")}
        </Button>
        <Button onClick={onCancel}>{t("counterparty.people.editor.cancel")}</Button>
      </div>
    </form>
  );
}
