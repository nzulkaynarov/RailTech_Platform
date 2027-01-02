import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import type {
  CardProvenance,
  ProvenanceEntry,
  ProvenanceField,
} from "../../../shared/api/generated/model";
import { canSee } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import {
  useGetCatalogItemProvenance,
  useGetEdsImport,
} from "../../../shared/api/generated/platform-bff";
import { useFormat } from "../../../shared/lib/useFormat";
import { FieldTable, type FieldColumn } from "../../../shared/ui/FieldTable";
import { DefinitionList } from "../../../shared/ui/DefinitionList";
import { QueryState } from "../../../shared/ui/FormParts";
import { IMPORTS_ACCESS } from "../../eds/imports/useImportCounter";
import { queryLabels } from "./labels";
import { valueText } from "./provenanceValue";

type Ref = { kind?: unknown; ref?: unknown };

const importIdOf = (origin: Ref): string | null => {
  const ref = origin.ref;
  if (origin.kind !== "import" || !ref || typeof ref !== "object") return null;
  const id = (ref as Record<string, unknown>)["import_id"];
  return typeof id === "string" ? id : null;
};

/** Начало записи: импорт с номером из реестра (если он читается); кому открыт «Импорт» — ссылка в окно «только просмотр» */
function ImportRef({ id }: { id: string }) {
  const { t } = useTranslation("catalog");
  const { me } = useAuth();
  const query = useGetEdsImport(id, { query: { retry: false, staleTime: 60_000 } });
  const text = t("provenance.import", { number: query.data?.number ?? "" }).trim();
  // Кому раздел «Импорт» закрыт, тому начало названо без ссылки в отказ (GATES-KNOWN-1)
  if (!canSee(me, IMPORTS_ACCESS)) return text;
  return (
    <Link className="pf-focusable" to={`/eds/imports?review=${encodeURIComponent(id)}`}>
      {text}
    </Link>
  );
}

function OriginText({ origin }: { origin: Ref }) {
  const { t } = useTranslation("catalog");
  const kind = typeof origin.kind === "string" ? origin.kind : "unknown";
  const importId = importIdOf(origin);
  return (
    <>
      {importId ? (
        <ImportRef key={importId} id={importId} />
      ) : (
        t(`provenance.origin.${kind}`, { defaultValue: kind })
      )}
    </>
  );
}

function authorText(
  t: (key: string, options?: Record<string, unknown>) => string,
  entry: ProvenanceEntry,
): string {
  if (entry.approved_by) return entry.approved_by;
  const name = entry.author["name"];
  if (typeof name === "string" && name) return name; // человек известен — его имя, не слово «Сотрудник»
  const kind = typeof entry.author["kind"] === "string" ? entry.author["kind"] : "";
  return kind ? t(`provenance.author.${kind}`, { defaultValue: "—" }) : "—";
}

/** Значение для человека: «Да/Нет» вместо true/false, источник цены словом; остальное — как есть */
function shownValue(
  t: (key: string, options?: Record<string, unknown>) => string,
  field: string,
  value: unknown,
): string {
  if (typeof value === "boolean") return t(value ? "provenance.yes" : "provenance.no");
  if (field === "source" && typeof value === "string")
    return t(`provenance.sources.${value}`, { defaultValue: value });
  return valueText(value);
}

function FieldsTable({ fields, caption }: { fields: readonly ProvenanceField[]; caption: string }) {
  const { t } = useTranslation("catalog");
  const { rowTime } = useFormat();
  const columns: FieldColumn<ProvenanceField>[] = [
    {
      id: "field",
      header: t("provenance.columns.field"),
      cell: (row) => t(`provenance.fields.${row.field}`, { defaultValue: row.field }),
    },
    {
      id: "value",
      header: t("provenance.columns.value"),
      cell: (row) => (
        <>
          {shownValue(t, row.field, row.current.value)}
          {row.current.previous_value !== null && row.current.previous_value !== undefined ? (
            <span className="pf-hint" style={{ display: "block" }}>
              {t("provenance.was", { value: shownValue(t, row.field, row.current.previous_value) })}
            </span>
          ) : null}
        </>
      ),
    },
    {
      id: "origin",
      header: t("provenance.columns.origin"),
      cell: (row) => (
        <>
          <OriginText origin={row.current.origin} />
          <span className="pf-hint" style={{ display: "block" }}>
            {t(`provenance.how.${row.current.how}`, { defaultValue: "" })}
          </span>
        </>
      ),
    },
    {
      id: "approved",
      header: t("provenance.columns.approved"),
      cell: (row) => authorText(t, row.current),
    },
    {
      id: "when",
      header: t("provenance.columns.when"),
      cell: (row) => rowTime(row.current.at),
    },
  ];
  return (
    <FieldTable
      testId="catalog-provenance-table"
      caption={caption}
      columns={columns}
      rows={fields}
      rowKey={(row) => row.field}
    />
  );
}

function Body({ data }: { data: CardProvenance }) {
  const { t } = useTranslation("catalog");
  const { rowTime } = useFormat();
  const beginning = data.beginning as Ref & {
    created_at?: unknown;
    author?: Ref & { name?: unknown };
  };
  const created = typeof beginning.created_at === "string" ? rowTime(beginning.created_at) : "—";
  const author = beginning.author?.kind;
  const authorName = beginning.author?.name;
  return (
    <div className="pf-cat pf-cat-prov">
      <DefinitionList
        items={[
          {
            label: t("provenance.beginning"),
            value: <OriginText origin={beginning} />,
          },
          {
            label: t("provenance.author.label"),
            value:
              typeof authorName === "string" && authorName
                ? authorName
                : typeof author === "string"
                  ? t(`provenance.author.${author}`, { defaultValue: "—" })
                  : "—",
          },
          { label: t("provenance.created"), value: created },
        ]}
      />
      {data.fields.length === 0 ? (
        <p className="pf-cat-note">{t("provenance.noFields")}</p>
      ) : (
        <FieldsTable fields={data.fields} caption={t("provenance.fieldsCaption")} />
      )}
      {data.prices && data.prices.length > 0 ? (
        <>
          <h3 className="pf-cat-section">{t("provenance.prices")}</h3>
          {data.prices.map((price) => (
            <div key={String(price.record["id"])}>
              <p className="pf-hint">
                <OriginText origin={price.beginning as Ref} />
              </p>
              {price.fields.length > 0 ? (
                <FieldsTable fields={price.fields} caption={t("provenance.prices")} />
              ) : null}
            </div>
          ))}
        </>
      ) : null}
      <p className="pf-cat-note">{t("provenance.note")}</p>
    </div>
  );
}

/**
 * Вкладка «Происхождение и история» у карточки каталога (ADR-0034 §5–6, доска 158): начало записи и по каждому значению —
 * откуда оно, кто утвердил, когда и что было раньше. Ссылка на начало ведёт к импорту в окне «только просмотр».
 */
export function ProvenanceTab({ itemId }: { itemId: string }) {
  const { t } = useTranslation("catalog");
  const query = useGetCatalogItemProvenance(itemId);
  return (
    <QueryState query={query} labels={queryLabels(t)} level={3} compact>
      {(data) => <Body data={data} />}
    </QueryState>
  );
}
