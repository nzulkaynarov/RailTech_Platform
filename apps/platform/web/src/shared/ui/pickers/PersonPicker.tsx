import { Select } from "antd";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import type { CounterpartyPersonPick } from "../../api/generated/model";
import { useListCounterpartyPickerPeople } from "../../api/generated/platform-bff";

import "./pickers.css";

export type PickedPerson = CounterpartyPersonPick;

/**
 * Поле выбора человека компании (ЕД-6): люди выбранной компании — имя, должность, почта; главный контакт первым.
 * Без компании поле выключено. Выбор заполняет зависимое (почту, «Кому») в форме через `onChange`.
 */
export function PersonPicker({
  id,
  companyId,
  value,
  onChange,
  describedBy,
  placeholder,
  ariaLabel,
  emptyHint,
}: {
  id: string;
  /** Id компании; пусто — поле выключено */
  companyId: string;
  value: string;
  onChange: (person: PickedPerson | null) => void;
  describedBy?: string;
  placeholder?: string;
  /** Имя поля, когда рядом нет `<label for>` (строка списка, окно) */
  ariaLabel?: string;
  /** Показывается под полем, когда у компании нет ни одного человека (например, «Добавить человека») */
  emptyHint?: ReactNode;
}) {
  const { t } = useTranslation("ui");
  const people = useListCounterpartyPickerPeople(companyId, {
    query: { enabled: companyId !== "", staleTime: 30_000, retry: false },
  });
  const items = companyId ? (people.data?.items ?? []) : [];
  const noPeople = companyId !== "" && people.isSuccess && items.length === 0;
  return (
    <>
      <Select<string>
        id={id}
        showSearch
        allowClear
        optionFilterProp="text"
        disabled={companyId === ""}
        loading={people.isFetching}
        value={value || undefined}
        placeholder={placeholder ?? t("picker.person.placeholder")}
        // «нет людей» и «никто не подошёл под поиск» — разные состояния
        notFoundContent={t(items.length === 0 ? "picker.person.empty" : "picker.person.noMatch")}
        aria-describedby={describedBy}
        aria-label={ariaLabel}
        optionLabelProp="text"
        options={items.map((person) => ({
          value: person.id,
          text: person.name,
          title: person.name,
          label: (
            <span className="pf-pick-row">
              <span className="pf-pick-row__name">{person.name}</span>
              <span className="pf-pick-row__sub">
                {[person.position, person.email].filter(Boolean).join(" · ")}
              </span>
            </span>
          ),
        }))}
        onChange={(next: string | undefined) => {
          onChange(items.find((person) => person.id === next) ?? null);
        }}
      />
      {noPeople && emptyHint ? <div className="pf-pick-empty-hint">{emptyHint}</div> : null}
    </>
  );
}
