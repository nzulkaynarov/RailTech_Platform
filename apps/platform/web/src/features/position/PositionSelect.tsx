import { Select } from "antd";
import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { localName } from "../../modules/eds/dictionaries";
import { useListDictionaryItems } from "../../shared/api/generated/platform-bff";
import "../../shared/ui/ui.css";

/** Адрес списка должностей в «Настройки · Справочники»: куда вести, если справочник пуст. */
export const POSITIONS_DICTIONARY_PATH = "/admin/dictionaries?list=doc%3Astaff-positions";

/** Значение поля у человека, у которого есть только прежняя строка, без кода (до выбора из справочника). */
const LEGACY = "\u0000legacy";

export interface PositionSelectProps {
  /** Подставляет `Form.Item`, чтобы подпись поля указывала на выбор */
  id?: string;
  /** Код выбранной должности; пусто — не выбрана */
  value?: string | undefined;
  /** Прежняя строка человека без кода: показывается как текущее значение, пока не выбрана должность */
  legacyText?: string | null | undefined;
  /** Выбор или очистка (`undefined`) */
  onChange?: (code: string | undefined) => void;
  disabled?: boolean;
}

/**
 * Должность сотрудника из справочника ERP (DM-POSITIONS-1, PTY-15): выбор из действующих должностей с поиском вместо
 * свободного ввода. Выключенная должность, уже выбранная у человека, остаётся его значением, но новым не предлагается.
 * Прежняя строка без кода показана текущим значением, пока человек не выбран из справочника. Справочник пуст — поле
 * говорит, где его заполнить, и прежняя строка остаётся.
 */
export function PositionSelect({ id, value, legacyText, onChange, disabled }: PositionSelectProps) {
  const { t, i18n } = useTranslation("modules");
  const dictionary = useListDictionaryItems(
    "staff-positions",
    { include_hidden: true },
    { query: { staleTime: 60_000 } },
  );
  const legacy = (legacyText ?? "").trim();

  const options = useMemo(() => {
    const items = dictionary.data?.items ?? [];
    const chosen = items.filter((item) => item.active || item.code === value);
    const list = chosen.map((item) => ({
      value: item.code,
      label: localName(item.name, i18n.language),
    }));
    return !value && legacy ? [{ value: LEGACY, label: legacy }, ...list] : list;
  }, [dictionary.data, i18n.language, legacy, value]);

  const offered = (dictionary.data?.items ?? []).some((item) => item.active);
  if (dictionary.isError) {
    return (
      <span role="alert" className="pf-hint">
        {t("admin.org.position.loadError")}
      </span>
    );
  }
  if (dictionary.isSuccess && !offered && !value) {
    return (
      <div className="pf-position-empty" data-testid="position-empty">
        {legacy ? <span id={id}>{legacy}</span> : null}
        <span className="pf-hint">
          {t("admin.org.position.empty")}{" "}
          <Link to={POSITIONS_DICTIONARY_PATH}>{t("admin.org.position.fill")}</Link>
        </span>
      </div>
    );
  }
  return (
    <Select
      id={id}
      showSearch
      optionFilterProp="label"
      className="pf-position-select"
      loading={dictionary.isPending}
      disabled={disabled}
      allowClear={Boolean(value)}
      placeholder={t("admin.org.position.placeholder")}
      notFoundContent={t("admin.org.position.notFound")}
      value={value ?? (legacy ? LEGACY : undefined)}
      options={options}
      onChange={(next: string | undefined) => {
        onChange?.(next && next !== LEGACY ? next : undefined);
      }}
    />
  );
}
