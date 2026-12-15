import { App } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import {
  useListCounterpartyPickerPeople,
  useSetCalcRequestContact,
} from "../../../shared/api/generated/platform-bff";
import { ErrorNote } from "../../../shared/ui/FormParts";
import { PersonPicker } from "../../../shared/ui/pickers";
import { APPROVAL_KEYS, useInvalidatePrefixes } from "../../eds/refreshKeys";
import { partnerPath } from "../../crm/common/params";
import { calcRef, useErrorText, useRefreshCalc } from "./api";

import "./calc.css";

/**
 * Выбор контакта заявки из активных людей её компании (REQ-CONTACT): выбор человека и есть смена, без ввода текста.
 * У компании нет активных людей — «Добавить человека» ведёт в её карточку. Право и правила решает ERP (403/409 — текстом ниже).
 */
export function RequestContactPicker({
  id,
  number,
  companyId,
  contactId,
  onChanged,
}: {
  id: string;
  /** Номер заявки */
  number: string;
  /** Компания заявки: люди для выбора — её */
  companyId: string;
  /** Текущий контакт; пусто — не задан или удалён */
  contactId: string;
  onChanged?: () => void;
}) {
  const { t } = useTranslation("calc");
  const { message } = App.useApp();
  const refreshCalc = useRefreshCalc();
  const refreshApprovals = useInvalidatePrefixes(APPROVAL_KEYS);
  const errorText = useErrorText();
  const [error, setError] = useState<string | null>(null);
  const people = useListCounterpartyPickerPeople(companyId, {
    query: { staleTime: 30_000, retry: false },
  });
  const change = useSetCalcRequestContact({
    mutation: {
      onSuccess: () => {
        setError(null);
        refreshCalc();
        void refreshApprovals();
        void message.success(t("contact.done"));
        onChanged?.();
      },
      onError: (e) => {
        setError(errorText(e));
      },
    },
  });
  if (people.isSuccess && people.data.items.length === 0) {
    return (
      <Link className="pf-focusable" to={partnerPath(companyId)} data-testid="request-contact-add">
        {t("contact.addPerson")}
      </Link>
    );
  }
  return (
    <div className="pf-calc-stack" data-testid="request-contact-picker">
      <PersonPicker
        id={id}
        companyId={companyId}
        value={contactId}
        placeholder={t("contact.placeholder")}
        ariaLabel={t("contact.label")}
        onChange={(person) => {
          if (!person || person.id === contactId || change.isPending) return;
          setError(null);
          change.mutate({ number: calcRef(number), data: { contact_id: person.id } });
        }}
      />
      <ErrorNote message={error} />
    </div>
  );
}
