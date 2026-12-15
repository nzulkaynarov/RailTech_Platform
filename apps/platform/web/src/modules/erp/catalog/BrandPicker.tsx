import { useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Input, Select } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../../shared/api/errors";
import {
  getListManufacturersQueryKey,
  useCreateManufacturer,
  useGetCatalogLookups,
  useListManufacturers,
} from "../../../shared/api/generated/platform-bff";
import { FormField } from "../../../shared/ui/FormParts";
import { FormSheet } from "../../../shared/ui/FormSheet";
import { localName } from "../../eds/dictionaries";
import "../../../shared/ui/pickers/pickers.css";

/** Значения служебных строк списка — это не id бренда */
const CREATE = "__create__";
const EMPTY = "__empty__";
/** Минимум знаков, после которых «Добавить» предлагается по введённому тексту */
const MIN_CREATE = 2;

/** Название для сравнения: регистр и пробелы не различаются (как на ERP) */
const key = (text: string) => text.toLowerCase().split(/\s+/).join("");

interface Brand {
  id: string;
  name: string;
}

/**
 * Поле «Изготовитель (бренд)»: выбор из справочника брендов и «Добавить «…»» последней строкой — та же запись, что в
 * «Каталог · Справочники · Бренды», без ухода из карточки. Только название и страна; такое название уже есть (без учёта
 * регистра и пробелов) — предлагается существующий бренд, второй не заводится. `allowCreate` — право на справочник.
 */
export function BrandPicker({
  id,
  value,
  onChange,
  allowCreate,
  invalid = false,
}: {
  id?: string;
  value: string | null;
  onChange: (brand: string | null) => void;
  allowCreate: boolean;
  invalid?: boolean;
}) {
  const { t } = useTranslation("catalog");
  const brands = useListManufacturers({ page: 1, page_size: 200 });
  const [search, setSearch] = useState("");
  const [open, setOpen] = useState(false);
  const [creating, setCreating] = useState<string | null>(null);
  // только что заведённый или выбранный как двойник бренд: список ещё не перечитан
  const [extra, setExtra] = useState<Brand[]>([]);

  const known: Brand[] = [...(brands.data?.items ?? [])];
  for (const brand of extra) if (!known.some((row) => row.id === brand.id)) known.push(brand);

  const query = search.trim();
  const shown = known.filter((row) => key(row.name).includes(key(query)));
  const offerCreate =
    allowCreate && query.length >= MIN_CREATE && !known.some((row) => key(row.name) === key(query));
  const rows = [
    // выбранный бренд остаётся в списке, пока поиск его не показал, — иначе поле теряет название
    ...(value && !shown.some((row) => row.id === value)
      ? known.filter((row) => row.id === value)
      : []),
    ...shown,
  ].map((row) => ({
    value: row.id,
    label: row.name,
    text: row.name,
    title: row.name,
    // видимая строка — только для указателя; для чтения с экрана antd держит скрытый `listbox`
    "aria-hidden": true,
  }));
  const withCreate = offerCreate
    ? [
        ...rows,
        {
          value: CREATE,
          label: <span className="pf-pick-create">{t("brandPicker.option", { name: query })}</span>,
          text: query,
          title: query,
          "aria-hidden": true,
        },
      ]
    : rows;
  // Пустой список antd рисует `listbox` без строк (axe aria-required-children): вместо него одна строка
  const options =
    open && withCreate.length === 0
      ? [
          {
            value: EMPTY,
            label: brands.isFetching ? t("brandPicker.searching") : t("brandPicker.empty"),
            text: "",
            title: "",
            "aria-hidden": true,
          },
        ]
      : withCreate;

  const take = (brand: Brand) => {
    setExtra((list) => [...list.filter((row) => row.id !== brand.id), brand]);
    onChange(brand.id);
  };

  return (
    <>
      <Select<string>
        id={id}
        showSearch
        allowClear
        filterOption={false}
        status={invalid ? "error" : undefined}
        aria-invalid={invalid || undefined}
        value={value ?? undefined}
        open={open}
        loading={brands.isFetching}
        searchValue={search}
        optionLabelProp="text"
        notFoundContent={null}
        onOpenChange={(next) => {
          setOpen(next);
          setSearch("");
        }}
        onSearch={setSearch}
        onClear={() => {
          onChange(null);
        }}
        onSelect={(picked) => {
          if (picked === EMPTY) return;
          if (picked === CREATE) {
            setCreating(query);
            setOpen(false);
            return;
          }
          onChange(picked);
        }}
        options={options}
      />
      {creating !== null ? (
        <NewBrand
          name={creating}
          onDone={(brand) => {
            setCreating(null);
            setSearch("");
            take(brand);
          }}
          onCancel={() => {
            setCreating(null);
          }}
        />
      ) : null}
    </>
  );
}

/** Короткая форма «Добавить бренд»: название и страна (необязательно); двойник — предлагается вместо второго. */
function NewBrand({
  name: initial,
  onDone,
  onCancel,
}: {
  name: string;
  onDone: (brand: Brand) => void;
  onCancel: () => void;
}) {
  const { t, i18n } = useTranslation("catalog");
  const queryClient = useQueryClient();
  const [name, setName] = useState(initial);
  const [country, setCountry] = useState<string | null>(null);
  const [twin, setTwin] = useState<Brand | null>(null);
  const lookups = useGetCatalogLookups({ query: { staleTime: 300_000, retry: false } });
  const create = useCreateManufacturer({
    mutation: {
      onSuccess: (row) => {
        void queryClient.invalidateQueries({ queryKey: getListManufacturersQueryKey() });
        onDone({ id: row.id, name: row.name });
      },
      onError: (error) => {
        const found = error instanceof ApiError ? error.details["existing"] : null;
        if (found && typeof found === "object") {
          const row = found as { id?: unknown; name?: unknown };
          if (
            (typeof row.id === "string" || typeof row.id === "number") &&
            typeof row.name === "string"
          ) {
            setTwin({ id: String(row.id), name: row.name });
          }
        }
      },
    },
  });
  // двойник назван, но нет его строки (ответ без `existing`): обычная ошибка «уже есть»
  const duplicate = create.error instanceof ApiError && create.error.status === 409;

  return (
    <FormSheet
      title={t("brandPicker.title")}
      submitLabel={t("brandPicker.submit")}
      saving={create.isPending}
      submitDisabled={name.trim() === "" || twin !== null}
      layer="drawer"
      dirty
      error={
        twin ? (
          <Alert
            type="info"
            showIcon
            role="alert"
            message={t("brandPicker.exists", { name: twin.name })}
            action={
              <Button
                size="small"
                onClick={() => {
                  onDone(twin);
                }}
              >
                {t("brandPicker.useExisting")}
              </Button>
            }
          />
        ) : duplicate ? (
          <Alert
            type="error"
            showIcon
            role="alert"
            message={t("errors.reason.manufacturer_exists")}
          />
        ) : create.error ? (
          <Alert type="error" showIcon role="alert" message={t("brandPicker.failed")} />
        ) : null
      }
      onSubmit={() => {
        setTwin(null);
        create.mutate({
          data: { name: name.trim(), ...(country ? { country_id: country } : {}) },
        });
      }}
      onCancel={onCancel}
    >
      <FormField id="brand-new-name" label={t("brandPicker.name")}>
        <Input
          id="brand-new-name"
          value={name}
          maxLength={255}
          onChange={(event) => {
            setName(event.target.value);
            setTwin(null);
          }}
        />
      </FormField>
      <FormField id="brand-new-country" label={t("brandPicker.country")}>
        <Select<string>
          id="brand-new-country"
          showSearch
          allowClear
          optionFilterProp="label"
          value={country ?? undefined}
          loading={lookups.isFetching}
          options={(lookups.data?.countries ?? []).map((c) => ({
            value: c.id,
            label: localName(c.names, i18n.language),
          }))}
          onChange={(next: string | undefined) => {
            setCountry(next ?? null);
          }}
        />
      </FormField>
    </FormSheet>
  );
}
